"""Schedule check-backs when a case is recorded. A skip gets the same set."""

from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256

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
MAX_ATTEMPTS = 3
RETRY_BACKOFF = (
    timedelta(seconds=60),
    timedelta(seconds=300),
    timedelta(seconds=900),
)


def checkback_id(case_id: str, horizon: str) -> str:
    digest = sha256(f"{case_id}:{horizon}".encode()).hexdigest()[:20]
    return f"cb_{digest}"


def schedule_checkbacks(case: Case) -> tuple[CheckBack, ...]:
    decided = as_utc(case.decided_at)
    horizons = DEFAULT_HORIZONS[case.kind]
    created: list[CheckBack] = []
    for horizon in horizons:
        if horizon in TIMED_HORIZONS:
            due = decided + TIMED_HORIZONS[horizon]
        elif horizon == "resolution":
            due = decided
        else:
            due = decided
        created.append(
            CheckBack(
                id=checkback_id(case.id, horizon),
                case_id=case.id,
                horizon=horizon,
                due_at=due,
                status="pending",
                known_at=as_utc(case.recorded_at),
                synthetic=case.synthetic,
            )
        )
    if case.kind == "prediction":
        created[-1] = created[-1].model_copy(
            update={"event_at": decided + RESOLUTION_MAX}
        )
    return tuple(created)
