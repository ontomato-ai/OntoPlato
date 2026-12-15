"""Helpers for normalizing values before JSON persistence."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from math import isfinite, isnan
from typing import Any


def to_json_safe(value: Any) -> Any:
    """Convert pandas/numpy scalar values into JSON-safe Python values."""
    if value is None:
        return None

    try:
        import pandas as pd

        if pd.isna(value):
            return None
    except Exception:
        pass

    if isinstance(value, bool):
        return value

    if isinstance(value, float):
        if isnan(value) or not isfinite(value):
            return None
        return value

    if isinstance(value, (str, int)):
        return value

    if isinstance(value, Decimal):
        numeric = float(value)
        return numeric if isfinite(numeric) else None

    if isinstance(value, (datetime, date)):
        return value.isoformat()

    if isinstance(value, dict):
        return {str(key): to_json_safe(item) for key, item in value.items()}

    if isinstance(value, (list, tuple, set)):
        return [to_json_safe(item) for item in value]

    item = getattr(value, "item", None)
    if callable(item):
        try:
            return to_json_safe(item())
        except Exception:
            pass

    return str(value)


def row_to_json_safe(row: Any) -> dict[str, Any]:
    """Normalize a row-like object into a JSON-safe dictionary."""
    if not isinstance(row, dict):
        row = dict(row or {})
    return {str(key): to_json_safe(value) for key, value in row.items()}
