"""Point-in-time retrieval filter.

An item whose outcome_known_time is missing, or after decision_time, is excluded.
Equal times stay. This is the hard filter, not a convention.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Sequence

from tracemind.time import as_utc, parse_utc


def point_in_time_filter(items: Sequence[Any], decision_time: datetime | str) -> list[Any]:
    decision_at = parse_utc(decision_time) if isinstance(decision_time, str) else as_utc(decision_time)
    kept: list[Any] = []
    for item in items:
        known = _outcome_known_time(item)
        if known is not None and known <= decision_at:
            kept.append(item)
    return kept


def _outcome_known_time(item: Any) -> datetime | None:
    if isinstance(item, dict):
        if "outcome_known_time" not in item:
            return None
        raw = item["outcome_known_time"]
    elif hasattr(item, "outcome_known_time"):
        raw = item.outcome_known_time
    else:
        return None
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return as_utc(raw)
    if isinstance(raw, str):
        return parse_utc(raw)
    raise TypeError("outcome_known_time must be a datetime, an ISO-8601 string, or null")
