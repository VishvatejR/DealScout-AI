"""Strict CSV parser for historical INR observations."""
from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO, StringIO

import pandas as pd

from dealscout.collectors.manual import ValidatedObservation, validate_manual_observation


@dataclass
class CSVImportResult:
    valid: list[ValidatedObservation] = field(default_factory=list)
    rejected: list[dict[str, object]] = field(default_factory=list)
    duplicate_rows: int = 0


def parse_price_csv(content: bytes | str) -> CSVImportResult:
    result = CSVImportResult()
    try:
        source = BytesIO(content) if isinstance(content, bytes) else StringIO(content)
        frame = pd.read_csv(source, dtype=str)
    except Exception as exc:
        raise ValueError("The uploaded file is not a readable CSV") from exc
    required = {"observed_at", "price_inr"}
    if not required.issubset(frame.columns):
        raise ValueError("CSV must contain observed_at and price_inr columns")

    seen: set[tuple[object, object]] = set()
    for row_number, row in frame.iterrows():
        raw_time, raw_price = row.get("observed_at"), row.get("price_inr")
        if pd.isna(raw_time) or pd.isna(raw_price):
            result.rejected.append({"row": row_number + 2, "reason": "Missing timestamp or price"})
            continue
        try:
            item = validate_manual_observation(raw_price, raw_time, "csv_import")
        except ValueError as exc:
            result.rejected.append({"row": row_number + 2, "reason": str(exc)})
            continue
        key = (item.observed_at, item.price_paise)
        if key in seen:
            result.duplicate_rows += 1
            continue
        seen.add(key)
        result.valid.append(item)
    result.valid.sort(key=lambda item: item.observed_at)
    return result


EXAMPLE_CSV = """observed_at,price_inr
2026-11-01T10:00:00+05:30,29999
2026-11-02T10:00:00+05:30,28999
2026-11-03T10:00:00+05:30,27999
"""

