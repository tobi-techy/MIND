"""Health: unauthenticated liveness for the console and load balancers."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.responses import JSONResponse

from prior.core.time import format_utc

from prior.api.routes.common import Context


def get_health(ctx: Context) -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "version": "0.1.0",
            "as_of": format_utc(datetime.now(timezone.utc)),
        }
    )


ROUTES = [
    ("/health", "GET", "public", get_health),
]
