"""Idempotent, reproducible fictional demonstration history."""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from dealscout.alerts import evaluate_target_alert
from dealscout.database import create_product, inr_to_paise
from dealscout.models import PriceObservation, Product

DEMO_MARKETPLACE = "DealScout Demo"
DEMO_SPECS = (
    ("AstraSound Nova Headphones", "Audio", 8999, 75, "stable", 8200),
    ("PixelPeak 4K Monitor", "Displays", 31999, 80, "drop", 29000),
    ("VoltEdge Power Bank", "Accessories", 2499, 70, "rising", 2200),
    ("Nimbus Mechanical Keyboard", "Peripherals", 6499, 65, "target", 5600),
    ("OrionFit Smartwatch", "Wearables", 12999, 72, "stable", 10500),
    ("Quanta Mini Projector", "Projectors", 21999, 3, "short", 19000),
)


def load_demo_data(session: Session, *, now: datetime | None = None) -> dict[str, int]:
    today = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(hour=4, minute=30, second=0, microsecond=0)
    rng = random.Random(731_204)
    products_created = observations_created = alerts_created = 0
    for name, category, base, days, scenario, target in DEMO_SPECS:
        product = session.scalar(select(Product).where(Product.name == name, Product.marketplace == DEMO_MARKETPLACE))
        if product is None:
            product = create_product(
                session,
                name=name,
                category=category,
                marketplace=DEMO_MARKETPLACE,
                target_price_inr=target,
                collection_type="synthetic",
                is_synthetic=True,
                monitoring_enabled=False,
            )
            products_created += 1
        elif not product.is_synthetic:
            continue
        existing_keys = {
            (observed_at.replace(tzinfo=None), price_paise)
            for observed_at, price_paise in session.execute(
                select(PriceObservation.observed_at, PriceObservation.price_paise).where(
                    PriceObservation.product_id == product.id
                )
            )
        }
        pending: list[PriceObservation] = []
        for index in range(days):
            day = today - timedelta(days=days - 1 - index)
            noise = rng.uniform(-0.018, 0.018)
            factor = 1.0 + noise
            if scenario == "rising":
                factor += index / max(days - 1, 1) * 0.18
            elif scenario == "drop" and index >= days - 5:
                factor -= 0.16
            elif scenario == "target" and index == days - 1:
                factor = 0.84
            elif scenario == "stable":
                factor += math.sin(index / 7) * 0.012
            price = round(base * factor, 2)
            price_paise = inr_to_paise(price)
            key = (day.replace(tzinfo=None), price_paise)
            if key in existing_keys:
                continue
            pending.append(
                PriceObservation(
                    product_id=product.id,
                    price_paise=price_paise,
                    observed_at=day,
                    data_source="synthetic_demo",
                    is_synthetic=True,
                )
            )
            existing_keys.add(key)
            observations_created += 1
        if pending:
            session.add_all(pending)
            session.flush()
        latest = session.scalar(
            select(PriceObservation)
            .where(PriceObservation.product_id == product.id)
            .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc())
            .limit(1)
        )
        if latest and evaluate_target_alert(session, product, latest):
            alerts_created += 1
    return {
        "products_created": products_created,
        "observations_created": observations_created,
        "alerts_created": alerts_created,
    }


def remove_demo_data(session: Session) -> int:
    products = list(
        session.scalars(select(Product).where(Product.is_synthetic.is_(True), Product.marketplace == DEMO_MARKETPLACE))
    )
    count = len(products)
    for product in products:
        session.delete(product)
    session.flush()
    return count
