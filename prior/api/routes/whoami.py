"""Whoami: the key that called, the agent it is scoped to, and the server's clock.

The console's sidebar, account button and settings header read their name and agent
from here instead of hard-coding them. The token and its hash are never returned.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.responses import JSONResponse

from prior.api.routes.common import Context
from prior.core.time import format_utc

VERSION = "0.1.0"
PLAN = {"id": "dev", "name": "Developer"}
CACHE_SECONDS = 60


def get_whoami(ctx: Context) -> JSONResponse:
    key = ctx.key
    agent = ctx.store.agent(key.agent_id)
    cases, first_case_at, last_case_at = ctx.store.agent_case_stats(key.agent_id)
    return JSONResponse(
        {
            "key": {
                "id": key.id,
                "name": key.name,
                "prefix": key.prefix,
                "env": key.env,
                "scopes": list(key.scopes),
            },
            "agent": {
                "id": key.agent_id,
                "name": key.agent_id if agent is None else agent.name,
                "created_at": None if agent is None else format_utc(agent.created_at),
                "cases": cases,
                "first_case_at": _stamp(first_case_at),
                "last_case_at": _stamp(last_case_at),
            },
            "owner": {
                "name": None if agent is None else agent.owner_name,
                "email": None if agent is None else agent.owner_email,
            },
            "plan": PLAN,
            "server": {"version": VERSION, "as_of": format_utc(datetime.now(timezone.utc))},
        },
        headers={"Cache-Control": f"private, max-age={CACHE_SECONDS}"},
    )


def _stamp(when: datetime | None) -> str | None:
    return None if when is None else format_utc(when)


ROUTES = [
    ("/whoami", "GET", "read", get_whoami),
]
