"""Standalone scheduled monitoring worker: ``python -m dealscout.monitor``."""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import Engine, select

from config import Settings, get_settings
from dealscout.alerts import evaluate_target_alert
from dealscout.collectors.authorized_feed import AuthorizedFeedCollector, FeedDefinition
from dealscout.collectors.synthetic import collect_synthetic
from dealscout.database import add_observation, get_engine, init_db, session_scope
from dealscout.models import MonitoringRun, PriceObservation, Product


def _safe_error(product_id: int, exc: Exception) -> str:
    message = re.sub(r"https?://\S+", "[url hidden]", str(exc))
    message = re.sub(r"(?i)(token|key|password|secret)\s*[=:]\s*\S+", r"\1=[hidden]", message)
    return f"product {product_id}: {type(exc).__name__}: {message[:180]}"


def _feed_collector(settings: Settings) -> AuthorizedFeedCollector:
    definitions: dict[str, FeedDefinition] = {}
    raw = os.getenv("AUTHORIZED_FEEDS_JSON", "")
    if raw:
        for item in json.loads(raw):
            definition = FeedDefinition(**item)
            definitions[definition.name] = definition
    return AuthorizedFeedCollector(
        definitions, settings.authorized_feed_names, max_bytes=settings.authorized_feed_max_bytes
    )


def run_monitoring(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    collector_override: Callable[[Product, int | None], object] | None = None,
) -> MonitoringRun | None:
    settings = settings or get_settings()
    if not settings.monitoring_enabled:
        return None
    selected_engine = engine or get_engine(settings.database_url, settings.database_schema)
    if settings.database_auto_init:
        init_db(selected_engine, settings.database_schema)
    with session_scope(selected_engine) as session:
        run = MonitoringRun(status="running")
        session.add(run)
        session.flush()
        products = list(session.scalars(select(Product).where(Product.monitoring_enabled.is_(True))))
        errors: list[str] = []
        feed_collector = None
        for product in products:
            run.products_processed += 1
            try:
                latest = session.scalar(
                    select(PriceObservation)
                    .where(PriceObservation.product_id == product.id)
                    .order_by(PriceObservation.observed_at.desc())
                    .limit(1)
                )
                current = latest.price_paise if latest else None
                if collector_override:
                    collected = collector_override(product, current)
                elif product.collection_type == "synthetic":
                    collected = collect_synthetic(product, current)
                elif product.collection_type == "authorized_feed":
                    feed_collector = feed_collector or _feed_collector(settings)
                    feed_name = (product.product_url or "").strip()
                    collected = feed_collector.collect(feed_name)
                else:
                    raise PermissionError("No authorized automated collector for this product")
                observation, inserted = add_observation(
                    session,
                    product_id=product.id,
                    price_inr=collected.price_inr,
                    observed_at=collected.observed_at,
                    data_source=collected.source,
                    is_synthetic=bool(getattr(collected, "is_synthetic", False)),
                )
                product.last_monitored_at = datetime.now(timezone.utc)
                run.successful_checks += 1
                if inserted:
                    run.observations_added += 1
                    if evaluate_target_alert(session, product, observation):
                        run.alerts_generated += 1
            except Exception as exc:
                run.failed_checks += 1
                errors.append(_safe_error(product.id, exc))
        run.completed_at = datetime.now(timezone.utc)
        run.error_details = "\n".join(errors) or None
        run.status = "completed_with_errors" if errors else "completed"
        session.flush()
        return run


def main() -> int:
    try:
        result = run_monitoring()
    except Exception as exc:
        print(f"Monitoring failed safely: {type(exc).__name__}")
        return 1
    if result is None:
        print("Monitoring is disabled. Set MONITORING_ENABLED=true after configuring persistent storage.")
        return 0
    print(
        f"Monitoring {result.status}: processed={result.products_processed}, "
        f"successful={result.successful_checks}, failed={result.failed_checks}, added={result.observations_added}"
    )
    return 0 if result.status == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
