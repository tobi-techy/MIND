"""Memory: list, get, promote and revoke rule versions."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.responses import JSONResponse

from prior.core.errors import PriorError
from prior.core.models import RuleChange, RuleVersion
from prior.sdk.models import new_id

from prior.api.routes.common import (
    Context,
    as_of,
    limit,
    memory_item,
    memory_matches,
    page,
)


def list_memory(ctx: Context) -> JSONResponse:
    cutoff = as_of(ctx.query)
    rows = [
        memory_item(rule)
        for rule in ctx.store.memory_versions(cutoff)
        if rule.agent_id == ctx.agent_id and memory_matches(rule, ctx.query)
    ]
    return page(rows, limit(ctx.query), ctx.query.get("cursor"))


def get_memory(ctx: Context, rule_id: str) -> JSONResponse:
    cutoff = as_of(ctx.query)
    for rule in ctx.store.memory_versions(cutoff):
        if rule.agent_id == ctx.agent_id and (rule.id == rule_id or rule.handle == rule_id):
            return JSONResponse(memory_item(rule))
    raise PriorError("not_found", f"no memory {rule_id}")


def promote_memory(ctx: Context, rule_id: str) -> JSONResponse:
    return _promote(ctx, rule_id)


def revoke_memory(ctx: Context, rule_id: str) -> JSONResponse:
    current = ctx.store.get_rule(rule_id)
    if current.agent_id != ctx.agent_id:
        raise PriorError("not_found", f"no rule {rule_id}")
    now = datetime.now(timezone.utc)
    change = ctx.store.record_rule_change(
        RuleChange(
            id=new_id("rch"),
            rule_version_id=current.id,
            change="revoked",
            at=now,
            known_at=now,
            synthetic=current.synthetic,
        )
    )
    return JSONResponse(change.model_dump(mode="json"))


def _promote(ctx: Context, rule_id: str) -> JSONResponse:
    from prior.services.consolidate import promotable

    current = ctx.store.get_rule(rule_id)
    if current.agent_id != ctx.agent_id:
        raise PriorError("not_found", f"no rule {rule_id}")
    if current.status in {"replaced", "revoked"}:
        raise PriorError("conflict", "a replaced or revoked version is not promoted")
    now = datetime.now(timezone.utc)
    if not promotable(current.condition, now):
        raise PriorError("invalid_request", "this condition matches every priced token", "condition")
    promoted = RuleVersion(
        id=f"{current.id}_promoted_{now.strftime('%Y%m%dT%H%M%S%f')}",
        rule_id=current.rule_id,
        handle=current.handle,
        agent_id=current.agent_id,
        subject_id=current.subject_id,
        kind=current.kind,
        version=current.version + 1,
        condition=current.condition,
        effect=current.effect,
        text=current.text,
        evidence=current.evidence,
        valid_from=now,
        known_at=now,
        inputs=current.inputs or current.evidence,
        status="current",
        synthetic=current.synthetic,
    )
    ctx.store.record_rule(promoted)
    ctx.store.record_rule_change(
        RuleChange(
            id=new_id("rch"),
            rule_version_id=current.id,
            change="replaced",
            at=now,
            known_at=now,
            synthetic=current.synthetic,
        )
    )
    return JSONResponse(promoted.model_dump(mode="json"))


ROUTES = [
    ("/memory", "GET", "read", list_memory),
    ("/memory/{rule_id}", "GET", "read", get_memory),
    ("/memory/{rule_id}/promote", "POST", "admin", promote_memory),
    ("/memory/{rule_id}/revoke", "POST", "admin", revoke_memory),
]
