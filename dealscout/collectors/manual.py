"""Validation for user-supplied price observations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from dealscout.database import inr_to_paise, normalize_utc


@dataclass(frozen=True)
class ValidatedObservation:
    price_paise: int
    observed_at: datetime
    data_source: str


def parse_timestamp(value: datetime | str) -> datetime:
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            value = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("Timestamp must be valid ISO 8601") from exc
    timestamp = normalize_utc(value)
    if timestamp > datetime.now(timezone.utc).replace(microsecond=0):
        raise ValueError("Timestamp cannot be in the future")
    return timestamp


def validate_manual_observation(
    price_inr: object, observed_at: datetime | str, data_source: str = "manual"
) -> ValidatedObservation:
    source = data_source.strip()
    if not source:
        raise ValueError("Data source is required")
    return ValidatedObservation(
        price_paise=inr_to_paise(price_inr),
        observed_at=parse_timestamp(observed_at),
        data_source=source,
    )

