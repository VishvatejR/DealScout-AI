from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import func, select

from config import Settings
from dealscout.database import create_product
from dealscout.models import MonitoringRun, PriceObservation
from dealscout.monitor import run_monitoring


def test_monitor_disabled(engine):
    assert run_monitoring(Settings(monitoring_enabled=False), engine=engine) is None


def test_monitor_success_and_collector_failure(engine):
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        create_product(
            session,
            name="Synthetic success",
            collection_type="synthetic",
            is_synthetic=True,
            monitoring_enabled=True,
        )
        create_product(
            session,
            name="Synthetic failure",
            collection_type="synthetic",
            is_synthetic=True,
            monitoring_enabled=True,
        )
        session.commit()

    def collector(product, _current):
        if "failure" in product.name:
            raise RuntimeError("collector unavailable")
        return SimpleNamespace(
            price_inr=100,
            observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            source="test_collector",
            is_synthetic=True,
        )

    result = run_monitoring(Settings(monitoring_enabled=True), engine=engine, collector_override=collector)
    assert result.successful_checks == 1
    assert result.failed_checks == 1
    assert result.observations_added == 1
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PriceObservation)) == 1
        assert session.scalar(select(func.count()).select_from(MonitoringRun)) == 1

