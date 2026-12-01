"""Transparent deterministic recommendation rules (not machine learning)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from dealscout.analytics import PriceStats, calculate_statistics


@dataclass(frozen=True)
class Recommendation:
    decision: str
    triggered_rule: str
    explanation: str
    statistics: PriceStats
    limitations: str = (
        "This is a transparent heuristic based only on recorded history, not a trained ML model, "
        "live-market check, or guaranteed future-price prediction."
    )


def recommend(
    observations: Iterable[object],
    target_price_paise: int | None = None,
    threshold_pct: float = 10.0,
) -> Recommendation:
    stats = calculate_statistics(observations, target_price_paise)
    current = stats.current_paise
    if current is None:
        return Recommendation("INSUFFICIENT DATA", "Rule 1: no valid price", "Record at least one valid price.", stats)
    if target_price_paise is not None and current <= target_price_paise:
        return Recommendation(
            "BUY", "Rule 2: target reached", "The latest recorded price is at or below your target price.", stats
        )
    if stats.previous_daily_count < 7:
        return Recommendation(
            "INSUFFICIENT DATA",
            "Rule 3: fewer than 7 previous daily observations",
            f"Only {stats.previous_daily_count} earlier daily observations are available; at least 7 are required.",
            stats,
        )
    if stats.below_historical_median_pct is not None and stats.below_historical_median_pct >= threshold_pct:
        return Recommendation(
            "BUY",
            f"Rule 4: at least {threshold_pct:g}% below prior median",
            f"The latest recorded price is {stats.below_historical_median_pct:.1f}% below the median of earlier daily prices.",
            stats,
        )
    return Recommendation(
        "WAIT",
        "Rule 5: buy conditions not met",
        "The latest recorded price has not reached the target and is not far enough below the prior median.",
        stats,
    )

