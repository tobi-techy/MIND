"""Evals: the latest report visible at as_of."""

from __future__ import annotations

from fastapi.responses import JSONResponse

from prior.core.errors import PriorError

from prior.api.routes.common import Context, as_of


def latest_eval(ctx: Context) -> JSONResponse:
    report = ctx.store.latest_eval(as_of(ctx.query), ctx.agent_id)
    if report is None:
        raise PriorError("not_found", "no eval is visible at as_of")
    return JSONResponse(report.model_dump(mode="json"))


ROUTES = [
    ("/evals/latest", "GET", "read", latest_eval),
]
