"""Check-backs: every visible check-back across this agent's cases."""

from __future__ import annotations

from fastapi.responses import JSONResponse

from prior.api.routes.common import Context, as_of, limit, page


def list_checkbacks(ctx: Context) -> JSONResponse:
    cutoff = as_of(ctx.query)
    wanted = ctx.query.get("status")
    rows = [
        item.model_dump(mode="json")
        for case in ctx.store.cases(cutoff)
        if case.agent_id == ctx.agent_id
        for item in case.check_backs
        if wanted is None or item.status == wanted
    ]
    return page(rows, limit(ctx.query), ctx.query.get("cursor"))


ROUTES = [
    ("/checkbacks", "GET", "read", list_checkbacks),
]
