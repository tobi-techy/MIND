"""Health: unauthenticated liveness for the console and load balancers.

The worker's heartbeat rides here so a deploy says whether the loop is alive and
what its last pass measured. Before any heartbeat every one of those fields is null.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.responses import JSONResponse

from prior.api.routes.common import Context
from prior.core.models import Heartbeat
from prior.core.time import format_utc


def get_health(ctx: Context) -> JSONResponse:
    beat = ctx.store.heartbeat() or Heartbeat()
    return JSONResponse(
        {
            "status": "ok",
            "version": "0.1.0",
            "as_of": format_utc(datetime.now(timezone.utc)),
            "last_checkback_at": _stamp(beat.last_checkback_at),
            "last_distill_at": _stamp(beat.last_distill_at),
            "due": beat.due,
            "deferred": beat.deferred,
            "failed": beat.failed,
        }
    )


def _stamp(value: datetime | None) -> str | None:
    return None if value is None else format_utc(value)


ROUTES = [
    ("/health", "GET", "public", get_health),
]
