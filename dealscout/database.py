"""Shared SQLAlchemy engine, session, and CRUD helpers."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import re
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from config import BASE_DIR, get_settings
from dealscout.models import Base, PriceObservation, Product

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None
_engine_url: str | None = None
_engine_schema: str | None = None

SUPPORTED_DATABASES = frozenset({"sqlite", "postgresql"})
APP_TABLES = ("products", "price_history", "alerts", "monitoring_runs", "llm_cache", "llm_usage")


@dataclass(frozen=True)
class DatabaseVerification:
    backend: str
    driver: str
    select_one: bool
    tls_active: bool | None
    current_schema: str | None
    pool_class: str


def _validated_schema(schema: str) -> str:
    clean = schema.strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", clean):
        raise ValueError("DATABASE_SCHEMA must be a simple PostgreSQL identifier")
    return clean


def normalize_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must include a timezone")
    return value.astimezone(timezone.utc)


def inr_to_paise(value: object) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Price must be a valid number") from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Price must be greater than zero")
    paise = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if paise > 2_147_483_647:
        raise ValueError("Price is too large")
    return paise


def paise_to_inr(value: int | None) -> float | None:
    return None if value is None else value / 100.0


def _normalized_url(url: str) -> str:
    return "postgresql+psycopg://" + url.removeprefix("postgresql://") if url.startswith("postgresql://") else url


def _canonical_url(url: str) -> str:
    normalized = _normalized_url(url.strip())
    parsed = make_url(normalized)
    if parsed.get_backend_name() not in SUPPORTED_DATABASES:
        raise ValueError("DATABASE_URL must use SQLite or PostgreSQL")
    if parsed.get_backend_name() == "sqlite" and parsed.database not in (None, "", ":memory:"):
        path = Path(parsed.database)
        if not path.is_absolute():
            path = BASE_DIR / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{path.as_posix()}"
    return normalized


def get_engine(database_url: str | None = None, database_schema: str | None = None) -> Engine:
    global _engine, _factory, _engine_url, _engine_schema
    settings = get_settings()
    url = _canonical_url(database_url or settings.database_url)
    backend = make_url(url).get_backend_name()
    schema = _validated_schema(database_schema or settings.database_schema) if backend == "postgresql" else None
    if _engine is not None and _engine_url == url and _engine_schema == schema:
        return _engine
    if _engine is not None:
        _engine.dispose()
    if backend == "sqlite":
        engine = create_engine(url, connect_args={"check_same_thread": False}, pool_pre_ping=True)

        @event.listens_for(engine, "connect")
        def enable_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    else:
        connect_args = {
            "sslmode": "require",
            "connect_timeout": max(1, settings.database_connect_timeout_seconds),
        }
        engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_recycle=max(30, settings.database_pool_recycle_seconds),
            pool_size=max(1, settings.database_pool_size),
            max_overflow=max(0, settings.database_max_overflow),
            pool_timeout=max(1, settings.database_connect_timeout_seconds),
            connect_args=connect_args,
        )

        @event.listens_for(engine, "connect")
        def set_postgres_search_path(dbapi_connection, _connection_record) -> None:
            # Supabase's session pooler may ignore PostgreSQL startup `options`.
            # Apply the validated private schema outside a transaction so a
            # Session rollback cannot undo it before the connection is reused.
            previous_autocommit = dbapi_connection.autocommit
            dbapi_connection.autocommit = True
            try:
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute(f'SET SESSION search_path TO "{schema}"')
                finally:
                    cursor.close()
            finally:
                dbapi_connection.autocommit = previous_autocommit
    _engine, _engine_url, _engine_schema = engine, url, schema
    _factory = sessionmaker(bind=engine, expire_on_commit=False)
    return engine


def init_db(engine: Engine | None = None, database_schema: str | None = None) -> None:
    selected = engine or get_engine()
    if selected.dialect.name != "postgresql":
        Base.metadata.create_all(selected)
        return
    schema = _validated_schema(database_schema or get_settings().database_schema)
    quoted_schema = selected.dialect.identifier_preparer.quote(schema)
    with selected.begin() as connection:
        connection.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {quoted_schema}")
        connection.exec_driver_sql(f"SET LOCAL search_path TO {quoted_schema}")
        connection.exec_driver_sql(f"REVOKE ALL ON SCHEMA {quoted_schema} FROM PUBLIC")
        Base.metadata.create_all(connection)
        connection.exec_driver_sql(f"REVOKE ALL ON ALL TABLES IN SCHEMA {quoted_schema} FROM PUBLIC")
        connection.exec_driver_sql(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA {quoted_schema} FROM PUBLIC")
        connection.exec_driver_sql(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {quoted_schema} REVOKE ALL ON TABLES FROM PUBLIC")
        connection.exec_driver_sql(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {quoted_schema} REVOKE ALL ON SEQUENCES FROM PUBLIC")
        roles = set(connection.scalars(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")))
        for role in sorted(roles):
            connection.exec_driver_sql(f"REVOKE ALL ON SCHEMA {quoted_schema} FROM {role}")
            connection.exec_driver_sql(f"REVOKE ALL ON ALL TABLES IN SCHEMA {quoted_schema} FROM {role}")
            connection.exec_driver_sql(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA {quoted_schema} FROM {role}")


def verify_database(engine: Engine, expected_schema: str | None = None) -> DatabaseVerification:
    """Perform a read-only connection, TLS, schema, and pool health check."""
    backend = engine.dialect.name
    with engine.connect() as connection:
        select_one = connection.scalar(text("SELECT 1")) == 1
        current_schema = connection.scalar(text("SELECT current_schema()"))
        tls_active: bool | None = None
        if backend == "postgresql":
            tls_active = bool(
                connection.scalar(text("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()"))
            )
            if expected_schema and current_schema != _validated_schema(expected_schema):
                raise RuntimeError("PostgreSQL search path does not select the configured application schema")
    with engine.connect() as connection:
        if connection.scalar(text("SELECT 1")) != 1:
            raise RuntimeError("Database pool health check failed")
    return DatabaseVerification(
        backend=backend,
        driver=engine.dialect.driver,
        select_one=select_one,
        tls_active=tls_active,
        current_schema=current_schema,
        pool_class=type(engine.pool).__name__,
    )


def database_status(engine: Engine, database_schema: str) -> dict[str, object]:
    """Return app-only counts and SQL privilege checks without exposing connection data."""
    schema = _validated_schema(database_schema)
    with engine.connect() as connection:
        tables = set(
            connection.scalars(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = :schema AND table_name = ANY(:tables)"
                ),
                {"schema": schema, "tables": list(APP_TABLES)},
            )
        )
        public_tables = set(
            connection.scalars(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = ANY(:tables)"
                ),
                {"tables": list(APP_TABLES)},
            )
        )
        roles = set(connection.scalars(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")))
        exposed_roles = [
            role
            for role in sorted(roles)
            if connection.scalar(
                text("SELECT has_schema_privilege(:role, :schema, 'USAGE')"),
                {"role": role, "schema": schema},
            )
        ]
        counts: dict[str, int] = {}
        quoted_schema = engine.dialect.identifier_preparer.quote(schema)
        for table_name in APP_TABLES:
            if table_name in tables:
                quoted_table = engine.dialect.identifier_preparer.quote(table_name)
                counts[table_name] = int(connection.scalar(text(f"SELECT count(*) FROM {quoted_schema}.{quoted_table}")) or 0)
    return {
        "tables": sorted(tables),
        "counts": counts,
        "app_tables_in_public": sorted(public_tables),
        "unauthorized_schema_roles": exposed_roles,
    }


def database_error_message(exc: Exception) -> str:
    """Return a credential-safe database error suitable for logs and the UI."""
    message = str(getattr(exc, "orig", exc)).lower()
    if "password authentication failed" in message or "authentication failed" in message:
        return "PostgreSQL authentication failed; verify the pooler username and URL-encoded password."
    if "could not translate host" in message or "name or service not known" in message:
        return "The PostgreSQL host could not be resolved."
    if "timeout" in message or "timed out" in message:
        return "The PostgreSQL connection timed out."
    if "connection refused" in message or "network is unreachable" in message:
        return "The PostgreSQL pooler is unreachable."
    if isinstance(exc, (ValueError, TypeError)):
        return "The database configuration is invalid. Check the URL encoding and schema name."
    return f"Database connection failed safely ({type(exc).__name__})."


@contextmanager
def session_scope(engine: Engine | None = None) -> Iterator[Session]:
    global _factory
    selected = engine or get_engine()
    factory = sessionmaker(bind=selected, expire_on_commit=False) if engine is not None else _factory
    assert factory is not None
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def create_product(
    session: Session,
    *,
    name: str,
    category: str = "Other",
    marketplace: str = "Manual",
    product_url: str | None = None,
    target_price_inr: object | None = None,
    collection_type: str = "manual",
    is_synthetic: bool = False,
    monitoring_enabled: bool = False,
) -> Product:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Product name is required")
    if monitoring_enabled and collection_type not in {"synthetic", "authorized_feed"}:
        raise ValueError("Monitoring is supported only for synthetic or authorized-feed products")
    product = Product(
        name=clean_name,
        category=category.strip() or "Other",
        marketplace=marketplace.strip() or "Manual",
        product_url=product_url.strip() if product_url else None,
        target_price_paise=inr_to_paise(target_price_inr) if target_price_inr not in (None, "") else None,
        collection_type=collection_type,
        is_synthetic=is_synthetic,
        monitoring_enabled=monitoring_enabled,
    )
    session.add(product)
    session.flush()
    return product


def update_product(
    session: Session,
    product: Product,
    *,
    name: str,
    category: str,
    marketplace: str,
    product_url: str | None,
    target_price_inr: object | None,
) -> Product:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Product name is required")
    product.name = clean_name
    product.category = category.strip() or "Other"
    product.marketplace = marketplace.strip() or "Manual"
    product.product_url = product_url.strip() if product_url and product_url.strip() else None
    product.target_price_paise = inr_to_paise(target_price_inr) if target_price_inr not in (None, "", 0, 0.0) else None
    session.flush()
    return product


def add_observation(
    session: Session,
    *,
    product_id: int,
    price_inr: object,
    observed_at: datetime,
    data_source: str,
    is_synthetic: bool = False,
) -> tuple[PriceObservation, bool]:
    price_paise = inr_to_paise(price_inr)
    timestamp = normalize_utc(observed_at)
    existing = session.scalar(
        select(PriceObservation).where(
            PriceObservation.product_id == product_id,
            PriceObservation.observed_at == timestamp,
            PriceObservation.price_paise == price_paise,
        )
    )
    if existing:
        return existing, False
    try:
        with session.begin_nested():
            observation = PriceObservation(
                product_id=product_id,
                price_paise=price_paise,
                observed_at=timestamp,
                data_source=data_source.strip() or "unknown",
                is_synthetic=is_synthetic,
            )
            session.add(observation)
            session.flush()
    except IntegrityError:
        existing = session.scalar(
            select(PriceObservation).where(
                PriceObservation.product_id == product_id,
                PriceObservation.observed_at == timestamp,
                PriceObservation.price_paise == price_paise,
            )
        )
        if existing:
            return existing, False
        raise
    return observation, True


def list_products(session: Session) -> list[Product]:
    return list(session.scalars(select(Product).order_by(Product.name)))


def get_product(session: Session, product_id: int) -> Product | None:
    return session.get(Product, product_id)


def delete_product(session: Session, product_id: int) -> bool:
    product = session.get(Product, product_id)
    if not product:
        return False
    session.delete(product)
    session.flush()
    return True


def get_observations(session: Session, product_id: int) -> list[PriceObservation]:
    return list(
        session.scalars(
            select(PriceObservation)
            .where(PriceObservation.product_id == product_id)
            .order_by(PriceObservation.observed_at, PriceObservation.id)
        )
    )


def reset_engine() -> None:
    """Dispose cached engine (primarily useful in isolated tests)."""
    global _engine, _factory, _engine_url, _engine_schema
    if _engine is not None:
        _engine.dispose()
    _engine = _factory = _engine_url = _engine_schema = None
