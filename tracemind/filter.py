"""Point-in-time retrieval filter.

An item whose outcome_known_time is missing, or after decision_time, is excluded.
Equal times stay. This is the hard filter, not a convention.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Sequence

from tracemind.time import as_utc, parse_utc


def exclusion_reason(item: Any, decision_time: datetime | str) -> str | None:
    """Why this item cannot be used at decision_time, or None if it can.

    Missing outcome_known_time is excluded. A time after decision_time is excluded.
    An equal time stays. That matches the hard filter: exclude after, not a stricter before.
    """
    known = _outcome_known_time(item)
    if known is None:
        return "missing outcome_known_time"
    decision_at = parse_utc(decision_time) if isinstance(decision_time, str) else as_utc(decision_time)
    if known > decision_at:
        return "outcome_known_time after decision_time"
    return None


def point_in_time_filter(items: Sequence[Any], decision_time: datetime | str) -> list[Any]:
    return [item for item in items if exclusion_reason(item, decision_time) is None]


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
