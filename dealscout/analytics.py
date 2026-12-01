"""Pure statistical helpers for chronologically ordered price histories."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from statistics import fmean, median, pstdev
from typing import Iterable


@dataclass(frozen=True)
class PricePoint:
    price_paise: int
    observed_at: datetime


@dataclass(frozen=True)
class PriceStats:
    current_paise: int | None
    previous_paise: int | None
    mean_paise: float | None
    median_paise: float | None
    minimum_paise: int | None
    maximum_paise: int | None
    population_stddev_paise: float | None
    observation_count: int
    distinct_date_count: int
    latest_reduction_pct: float | None
    below_historical_median_pct: float | None
    target_distance_pct: float | None
    historical_median_paise: float | None
    previous_daily_count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _point(item: object) -> PricePoint | None:
    try:
        if hasattr(item, "price_paise"):
            price = int(getattr(item, "price_paise"))
            timestamp = getattr(item, "observed_at")
        else:
            price = int(item["price_paise"])  # type: ignore[index]
            timestamp = item["observed_at"]  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return None
    if price <= 0 or not isinstance(timestamp, datetime):
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return PricePoint(price, timestamp.astimezone(timezone.utc))


def valid_points(observations: Iterable[object]) -> list[PricePoint]:
    points = [point for item in observations if (point := _point(item)) is not None]
    return sorted(points, key=lambda item: item.observed_at)


def previous_daily_baseline(points: Iterable[PricePoint]) -> list[PricePoint]:
    """Last observation from each UTC date earlier than the current observation date."""
    ordered = sorted(points, key=lambda item: item.observed_at)
    if not ordered:
        return []
    current_date = ordered[-1].observed_at.date()
    by_date: dict[date, PricePoint] = {}
    for point in ordered:
        if point.observed_at.date() < current_date:
            by_date[point.observed_at.date()] = point
    return [by_date[key] for key in sorted(by_date)]


def calculate_statistics(observations: Iterable[object], target_price_paise: int | None = None) -> PriceStats:
    points = valid_points(observations)
    if not points:
        return PriceStats(None, None, None, None, None, None, None, 0, 0, None, None, None, None, 0)
    prices = [point.price_paise for point in points]
    current = prices[-1]
    previous = prices[-2] if len(prices) > 1 else None
    latest_drop = ((previous - current) / previous * 100) if previous else None
    baseline = previous_daily_baseline(points)
    baseline_median = float(median([point.price_paise for point in baseline])) if baseline else None
    below_median = ((baseline_median - current) / baseline_median * 100) if baseline_median else None
    target_distance = (
        ((current - target_price_paise) / target_price_paise * 100)
        if target_price_paise is not None and target_price_paise > 0
        else None
    )
    return PriceStats(
        current_paise=current,
        previous_paise=previous,
        mean_paise=fmean(prices),
        median_paise=float(median(prices)),
        minimum_paise=min(prices),
        maximum_paise=max(prices),
        population_stddev_paise=pstdev(prices),
        observation_count=len(prices),
        distinct_date_count=len({point.observed_at.date() for point in points}),
        latest_reduction_pct=latest_drop,
        below_historical_median_pct=below_median,
        target_distance_pct=target_distance,
        historical_median_paise=baseline_median,
        previous_daily_count=len(baseline),
    )


def price_trend(observations: Iterable[object]) -> str:
    points = valid_points(observations)
    if len(points) < 2:
        return "insufficient"
    first, last = points[0].price_paise, points[-1].price_paise
    change = (last - first) / first * 100
    if change > 2:
        return "increasing"
    if change < -2:
        return "decreasing"
    return "stable"
