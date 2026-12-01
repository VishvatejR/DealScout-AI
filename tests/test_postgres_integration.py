"""Opt-in PostgreSQL integration coverage.

These tests deliberately ignore DATABASE_URL. They run only when both
DEALSCOUT_ALLOW_POSTGRES_TESTS=true and DEALSCOUT_TEST_POSTGRES_URL point to a
database where creating and dropping an isolated dealscout_test_* schema is safe.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import Session

from dealscout.alerts import evaluate_target_alert
from dealscout.database import add_observation, create_product, init_db, update_product, verify_database
from dealscout.models import Alert, LLMCache, LLMUsage, MonitoringRun, PriceObservation, Product


TEST_URL = os.getenv("DEALSCOUT_TEST_POSTGRES_URL", "")
ENABLED = os.getenv("DEALSCOUT_ALLOW_POSTGRES_TESTS", "").lower() == "true"
pytestmark = pytest.mark.skipif(not (TEST_URL and ENABLED), reason="isolated PostgreSQL test database not enabled")


def test_postgres_crud_constraints_transactions_and_persistence():
    schema = "dealscout_test_" + uuid4().hex[:12]
    url = TEST_URL.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(
        url,
        connect_args={"sslmode": "require", "connect_timeout": 10},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def set_search_path(connection, _record):
        previous_autocommit = connection.autocommit
        connection.autocommit = True
        try:
            with connection.cursor() as cursor:
                cursor.execute(f'SET SESSION search_path TO "{schema}"')
        finally:
            connection.autocommit = previous_autocommit
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        init_db(engine, schema)
        verification = verify_database(engine, schema)
        assert verification.backend == "postgresql"
        assert verification.driver == "psycopg"
        assert verification.select_one is True
        assert verification.tls_active is True

        # A read-only checkout ends with a rollback. The private search path
        # must still survive when that same pooled connection is reused.
        engine.dispose()
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_schema()")) == schema
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_schema()")) == schema

        when = datetime(2026, 12, 1, 8, 30, tzinfo=timezone.utc)
        with Session(engine) as session:
            product = create_product(session, name="Phase 3 temporary record", target_price_inr="100.01")
            observation, inserted = add_observation(
                session,
                product_id=product.id,
                price_inr="100.01",
                observed_at=when,
                data_source="postgres_integration_test",
            )
            duplicate, inserted_again = add_observation(
                session,
                product_id=product.id,
                price_inr="100.01",
                observed_at=when,
                data_source="postgres_integration_test",
            )
            assert inserted is True and inserted_again is False and duplicate.id == observation.id
            assert evaluate_target_alert(session, product, observation) is not None
            assert evaluate_target_alert(session, product, observation) is None
            update_product(
                session,
                product,
                name="Phase 3 temporary record updated",
                category="Test",
                marketplace="Integration",
                product_url=None,
                target_price_inr="99.99",
            )
            session.add(MonitoringRun(status="controlled_test", products_processed=1))
            session.add(LLMUsage(provider="gemini", model="test", status="controlled_test"))
            session.add(LLMCache(input_hash="a" * 64, provider="gemini", model="test", explanation="x" * 100))
            session.commit()

        with Session(engine) as session:
            product = session.scalar(select(Product).where(Product.name.endswith("updated")))
            assert product is not None and product.target_price_paise == 9_999
            persisted = session.scalar(select(PriceObservation).where(PriceObservation.product_id == product.id))
            assert persisted is not None and persisted.observed_at.utcoffset() is not None
            assert session.scalar(select(func.count()).select_from(Alert)) == 1
            assert session.scalar(select(func.count()).select_from(MonitoringRun)) == 1
            assert session.scalar(select(func.count()).select_from(LLMUsage)) == 1
            assert session.scalar(select(func.count()).select_from(LLMCache)) == 1
            roles = set(session.scalars(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")))
            for role in roles:
                assert not session.scalar(text("SELECT has_schema_privilege(:role, :schema, 'USAGE')"), {"role": role, "schema": schema})

        with Session(engine) as session:
            session.add(Product(name="rolled back", marketplace="Integration"))
            session.rollback()
        with Session(engine) as session:
            assert session.scalar(select(Product).where(Product.name == "rolled back")) is None
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        engine.dispose()
