"""Schedule check-backs when a case is recorded. A skip gets the same set."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import timedelta
from hashlib import sha256

from prior.core.errors import PriorError
from prior.core.models import Case, CheckBack
from prior.core.time import as_utc

TIMED_HORIZONS = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}
DEFAULT_HORIZONS = {
    "spot": ("1h", "6h", "24h", "7d"),
    "perp": ("1h", "6h", "24h", "close"),
    "prediction": ("resolution",),
}
PRIMARY_HORIZON = {
    "spot": "24h",
    "perp": "close",
    "prediction": "resolution",
}
RESOLUTION_MAX = timedelta(days=30)
HORIZON_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}
EVENT_HORIZONS = {"perp": "close", "prediction": "resolution"}
_HORIZON_SPEC = re.compile(r"([1-9]\d*)([smhd])")
MAX_ATTEMPTS = 3
RETRY_BACKOFF = (
    timedelta(seconds=60),
    timedelta(seconds=300),
    timedelta(seconds=900),
)


def checkback_id(case_id: str, horizon: str) -> str:
    digest = sha256(f"{case_id}:{horizon}".encode()).hexdigest()[:20]
    return f"cb_{digest}"


def horizon_delta(horizon: str) -> timedelta | None:
    """How long after the decision a timed horizon falls. None for an event horizon."""
    known = TIMED_HORIZONS.get(horizon)
    if known is not None:
        return known
    match = _HORIZON_SPEC.fullmatch(horizon) if isinstance(horizon, str) else None
    if match is None:
        return None
    count, unit = match.groups()
    try:
        return timedelta(**{HORIZON_UNITS[unit]: int(count)})
    except OverflowError:
        return None


def stated_horizons(case: Case, horizons: Sequence[str] | None) -> tuple[str, ...]:
    """The caller's cadence for one case, or the kind's defaults when it states none."""
    if horizons is None:
        return DEFAULT_HORIZONS[case.kind]
    if isinstance(horizons, str):
        raise PriorError("invalid_request", "horizons takes a sequence of names, not one string", "horizons")
    names = tuple(horizons)
    if not names:
        raise PriorError("invalid_request", "horizons cannot be empty", "horizons")
    if len(set(names)) != len(names):
        raise PriorError("invalid_request", "horizon names have to be unique", "horizons")
    event = EVENT_HORIZONS.get(case.kind)
    for name in names:
        if horizon_delta(name) is None and name != event:
            raise PriorError(
                "invalid_request",
                f"{name!r} is not a horizon on a {case.kind} case; timed names read like 90m, 72h, 7d",
                "horizons",
            )
    primary = PRIMARY_HORIZON[case.kind]
    if primary not in names:
        raise PriorError(
            "invalid_request",
            f"a {case.kind} cadence keeps its primary horizon {primary}, the one its outcome settles at",
            "horizons",
        )
    return names


def schedule_checkbacks(case: Case, horizons: Sequence[str] | None = None) -> tuple[CheckBack, ...]:
    decided = as_utc(case.decided_at)
    created: list[CheckBack] = []
    for horizon in stated_horizons(case, horizons):
        timed = horizon_delta(horizon)
        if timed is not None:
            due_at, event_at = decided + timed, None
        elif horizon == "resolution":
            due_at, event_at = decided, decided + RESOLUTION_MAX
        else:
            due_at, event_at = decided, None
        created.append(
            CheckBack(
                id=checkback_id(case.id, horizon),
                case_id=case.id,
                horizon=horizon,
                due_at=due_at,
                event_at=event_at,
                status="pending",
                known_at=as_utc(case.recorded_at),
                synthetic=case.synthetic,
            )
        )
    return tuple(created)
