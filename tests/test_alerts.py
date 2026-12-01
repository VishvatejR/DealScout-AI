from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from dealscout.alerts import acknowledge_alert, evaluate_target_alert
from dealscout.database import add_observation, create_product
from dealscout.models import Alert


def add(session, product, day, price):
    observation, _ = add_observation(
        session,
        product_id=product.id,
        price_inr=price,
        observed_at=datetime(2026, 1, day, tzinfo=timezone.utc),
        data_source="test",
    )
    return observation


def test_alert_dedup_and_retrigger_after_recovery(session):
    product = create_product(session, name="Alert item", target_price_inr=100)
    high = add(session, product, 1, 110)
    assert evaluate_target_alert(session, product, high) is None
    low = add(session, product, 2, 100)
    first = evaluate_target_alert(session, product, low)
    assert first is not None
    assert evaluate_target_alert(session, product, low) is None
    still_low = add(session, product, 3, 90)
    assert evaluate_target_alert(session, product, still_low) is None
    recovery = add(session, product, 4, 120)
    assert evaluate_target_alert(session, product, recovery) is None
    second_low = add(session, product, 5, 95)
    assert evaluate_target_alert(session, product, second_low) is not None
    assert session.scalar(select(func.count()).select_from(Alert)) == 2
    assert acknowledge_alert(session, first.id)
    assert first.acknowledged is True


def test_target_change_can_trigger_on_latest_observation(session):
    product = create_product(session, name="Target change", target_price_inr=90)
    obs = add(session, product, 1, 100)
    assert evaluate_target_alert(session, product, obs) is None
    product.target_price_paise = 11000
    assert evaluate_target_alert(session, product, obs) is not None

