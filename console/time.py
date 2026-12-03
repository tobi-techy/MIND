"""UTC timestamps for the as-of contract. No dependency on prior or tracemind."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any

from pydantic import BeforeValidator


def parse_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("timestamp is required")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        elif len(text) == 10 and text[4] == "-" and text[7] == "-":
            text = text + "T00:00:00+00:00"
        parsed = datetime.fromisoformat(text)
    else:
        raise ValueError("timestamp must be a datetime or ISO-8601 string")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def format_utc(value: datetime) -> str:
    utc = parse_utc(value)
    fraction = f".{utc.microsecond:06d}".rstrip("0") if utc.microsecond else ""
    return utc.strftime("%Y-%m-%dT%H:%M:%S") + fraction + "Z"


def format_as_of(value: datetime | str) -> str:
    if value is None or value == "":
        raise ValueError("as_of is required")
    return format_utc(parse_utc(value))


UtcDateTime = Annotated[datetime, BeforeValidator(parse_utc)]
