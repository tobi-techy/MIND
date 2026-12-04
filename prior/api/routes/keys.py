"""API keys: list, issue and revoke."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.responses import JSONResponse

from prior.core.errors import PriorError

from prior.api.routes.common import Context, as_of, error, limit, page


def list_keys(ctx: Context) -> JSONResponse:
    cutoff = as_of(ctx.query)
    rows = [
        item.model_dump(mode="json")
        for item in ctx.store.list_keys(cutoff)
        if item.agent_id == ctx.agent_id
    ]
    return page(rows, limit(ctx.query), ctx.query.get("cursor"))


def create_key(ctx: Context) -> JSONResponse:
    body = ctx.body
    scopes = body.get("scopes") or ["read"]
    if isinstance(scopes, str):
        scopes = [scopes]
    created, secret = ctx.store.issue_key(
        name=str(body.get("name") or "key"),
        env=str(body.get("env") or ctx.key.env),
        scopes=tuple(scopes),
        agent_id=ctx.agent_id,
        synthetic=bool(body.get("synthetic", True)),
        now=datetime.now(timezone.utc),
    )
    payload = created.model_dump(mode="json")
    payload["token"] = secret
    return JSONResponse(payload, status_code=201)


def revoke_key(ctx: Context, key_id: str) -> JSONResponse:
    found = [item for item in ctx.store.list_keys(datetime.now(timezone.utc)) if item.id == key_id]
    if not found or found[0].agent_id != ctx.agent_id:
        raise PriorError("not_found", f"no key {key_id}")
    revoked = ctx.store.revoke_key(key_id, datetime.now(timezone.utc))
    return JSONResponse(revoked.model_dump(mode="json"))


ROUTES = [
    ("/keys", "GET", "read", list_keys),
    ("/keys", "POST", "admin", create_key),
    ("/keys/{key_id}/revoke", "POST", "admin", revoke_key),
]
