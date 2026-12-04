"""Usage: authenticated API calls by day and key, sliced at as_of."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi.responses import JSONResponse

from prior.core.time import as_utc, format_utc

from prior.api.routes.common import Context, as_of, limit, page


def get_usage(ctx: Context) -> JSONResponse:
    cutoff = as_of(ctx.query)
    keys = {item.id: item for item in ctx.store.list_keys(cutoff) if item.agent_id == ctx.agent_id}
    rows: dict[tuple[date, str], dict[str, Any]] = {}
    for call in ctx.store.api_calls(cutoff, agent_id=ctx.agent_id):
        day = as_utc(call.known_at).date()
        key = (day, call.key_id)
        row = rows.setdefault(
            key,
            {
                "id": f"{day.isoformat()}:{call.key_id}",
                "day": day.isoformat(),
                "key_id": call.key_id,
                "key_name": keys[call.key_id].name if call.key_id in keys else None,
                "prefix": keys[call.key_id].prefix if call.key_id in keys else None,
                "calls": 0,
                "errors": 0,
            },
        )
        row["calls"] += 1
        if call.status >= 400:
            row["errors"] += 1
    found = [rows[key] for key in sorted(rows)]
    return page(found, limit(ctx.query), ctx.query.get("cursor"))


ROUTES = [
    ("/usage", "GET", "read", get_usage),
]
