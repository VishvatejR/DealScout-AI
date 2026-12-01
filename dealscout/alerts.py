"""Persistent target-crossing alert generation and acknowledgement."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from dealscout.models import Alert, PriceObservation, Product


def evaluate_target_alert(session: Session, product: Product, observation: PriceObservation) -> Alert | None:
    target = product.target_price_paise
    if target is None or observation.price_paise > target:
        return None
    duplicate = session.scalar(
        select(Alert).where(
            Alert.product_id == product.id,
            Alert.observation_id == observation.id,
            Alert.target_price_paise == target,
        )
    )
    if duplicate:
        return None
    prior = session.scalar(
        select(PriceObservation)
        .where(
            PriceObservation.product_id == product.id,
            PriceObservation.observed_at < observation.observed_at,
        )
        .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc())
        .limit(1)
    )
    prior_alert_for_target = session.scalar(
        select(Alert)
        .where(Alert.product_id == product.id, Alert.target_price_paise == target)
        .order_by(Alert.triggered_at.desc())
        .limit(1)
    )
    # A changed target can alert once even when both latest and prior observations are below it.
    if prior is not None and prior.price_paise <= target and prior_alert_for_target is not None:
        return None
    try:
        with session.begin_nested():
            alert = Alert(
                product_id=product.id,
                observation_id=observation.id,
                observed_price_paise=observation.price_paise,
                target_price_paise=target,
                is_synthetic=product.is_synthetic or observation.is_synthetic,
                notification_status="not_configured",
            )
            session.add(alert)
            session.flush()
    except IntegrityError:
        return None
    return alert


def acknowledge_alert(session: Session, alert_id: int) -> bool:
    alert = session.get(Alert, alert_id)
    if not alert:
        return False
    alert.acknowledged = True
    session.flush()
    return True
