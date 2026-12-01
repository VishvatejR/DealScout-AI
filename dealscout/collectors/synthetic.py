"""Reproducible synthetic collector used only for explicitly synthetic products."""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from datetime import datetime, timezone

from dealscout.database import paise_to_inr
from dealscout.models import Product


@dataclass(frozen=True)
class SyntheticObservation:
    price_inr: float
    observed_at: datetime
    source: str = "synthetic_monitor"
    is_synthetic: bool = True


def collect_synthetic(product: Product, current_price_paise: int | None, now: datetime | None = None) -> SyntheticObservation:
    if not product.is_synthetic or product.collection_type != "synthetic":
        raise PermissionError("Synthetic prices can only be generated for synthetic products")
    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    seed_text = f"{product.id}:{timestamp.date().isoformat()}"
    rng = random.Random(int(hashlib.sha256(seed_text.encode()).hexdigest()[:16], 16))
    base = paise_to_inr(current_price_paise) if current_price_paise else 10_000.0
    return SyntheticObservation(round(max(1, base * (1 + rng.uniform(-0.025, 0.025))), 2), timestamp)

