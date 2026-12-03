"""UTC cutoffs. A date-only as_of is midnight UTC. A naive timestamp is rejected."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from pydantic import PlainSerializer
from pydantic.functional_validators import BeforeValidator

from prior.sdk.errors import PriorValidationError

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SINCE = re.compile(r"^(\d+)([dhm])$")


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise PriorValidationError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


def format_utc(value: datetime) -> str:
    return as_utc(value).isoformat().replace("+00:00", "Z")


def parse_cutoff(value: datetime | str) -> datetime:
    """Parse an as_of cutoff. Date-only means 00:00:00Z, which hides later knowledge that day."""
    if isinstance(value, datetime):
        return as_utc(value)
    if not isinstance(value, str) or not value.strip():
        raise PriorValidationError("as_of must be a datetime or an ISO-8601 string")
    text = value.strip()
    if _DATE.fullmatch(text):
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise PriorValidationError(f"as_of is not a date: {text}") from exc
        return parsed.replace(tzinfo=timezone.utc)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise PriorValidationError(f"as_of is not a timestamp: {value.strip()}") from exc
    return as_utc(parsed)


def parse_since(value: str, *, now: datetime) -> datetime:
    match = _SINCE.fullmatch(value.strip())
    if match is None:
        return parse_cutoff(value)
    count = int(match.group(1))
    unit = match.group(2)
    if unit == "d":
        delta = timedelta(days=count)
    elif unit == "h":
        delta = timedelta(hours=count)
    else:
        delta = timedelta(minutes=count)
    return as_utc(now) - delta


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(value: Any) -> datetime:
    if isinstance(value, str) or isinstance(value, datetime):
        return parse_cutoff(value)
    raise PriorValidationError("timestamp must be a datetime or ISO-8601 string")


UtcDateTime = Annotated[
    datetime,
    BeforeValidator(_ensure_utc),
    PlainSerializer(format_utc, when_used="json"),
]
