"""prior-mcp. Reads take as_of. A proposal is not a promotion."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Annotated, Any, Protocol
from uuid import uuid4

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

from prior import Prior
from prior.core.errors import PriorError
from prior.core.models import Case, Instrument, RuleEffect, RuleVersion, Snapshot
from prior.core.time import format_utc
from prior.sdk.errors import PriorValidationError
from prior.sdk.time import parse_cutoff
from prior.store.sqlite import Store

TOOL_NAMES = (
    "prior_recall",
    "prior_record_case",
    "prior_list_cases",
    "prior_get_rule",
    "prior_propose_rule",
)

_SECRET = re.compile(r"pr_(?:live|test)_[A-Za-z0-9_\-]{8,}")
_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)

AsOf = Annotated[str, Field(description="Knowledge cutoff. Required. Never defaults to now.")]


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


def build_server(store: Store, clock: Clock) -> MCPServer:
    prior = Prior(store)
    logging.getLogger("mcp").setLevel(logging.ERROR)
    mcp = MCPServer(
        "prior-mcp",
        instructions=(
            "Local Prior over SQLite. Every read requires as_of. "
            "A missing as_of is an error. prior_propose_rule stores a proposal and does not promote it."
        ),
        log_level="ERROR",
    )

    @mcp.tool(name="prior_recall", annotations=_READ)
    def prior_recall(
        agent_id: Annotated[str, Field(min_length=1)],
        as_of: AsOf,
        seen_at: Annotated[str, Field(description="When the snapshot was seen. Must be at or before as_of.")],
        facts: dict[str, Any],
        subject_id: str | None = None,
    ) -> dict[str, Any]:
        """Recall rules visible at as_of. A missing fact does not match. Does not decide."""
        cutoff = _cutoff(as_of)
        seen = _time(seen_at, "seen_at")
        _reject_secrets(facts)
        try:
            result = prior.recall(
                Snapshot(seen_at=seen, facts=facts),
                cutoff,
                agent_id=agent_id,
                subject_id=subject_id,
            )
        except PriorError as exc:
            _raise(exc)
        return _public(result.model_dump(mode="json"))

    @mcp.tool(name="prior_record_case", annotations=_WRITE)
    def prior_record_case(
        agent_id: Annotated[str, Field(min_length=1)],
        action: Annotated[str, Field(min_length=1)],
        mint: Annotated[str, Field(min_length=1)],
        symbol: Annotated[str, Field(min_length=1)],
        decided_at: str,
        seen_at: str,
        known_at: str,
        synthetic: bool,
        facts: dict[str, Any] | None = None,
        subject_id: str | None = None,
        kind: str = "spot",
        reasoning: str | None = None,
        case_id: str | None = None,
        venue: str | None = None,
        recorded_at: str | None = None,
    ) -> dict[str, Any]:
        """Record a case through the same store the API uses. Does not invent facts."""
        _reject_secrets({"facts": facts, "reasoning": reasoning, "symbol": symbol, "mint": mint})
        recorded = _time(recorded_at, "recorded_at") if recorded_at else clock.now()
        try:
            case = Case(
                id=case_id or f"case_{uuid4().hex}",
                agent_id=agent_id,
                subject_id=subject_id,
                kind=kind,  # type: ignore[arg-type]
                action=action,  # type: ignore[arg-type]
                instrument=Instrument(mint=mint, symbol=symbol, venue=venue),
                decided_at=_time(decided_at, "decided_at"),
                snapshot=Snapshot(seen_at=_time(seen_at, "seen_at"), facts=facts or {}),
                reasoning=reasoning,
                recorded_at=recorded,
                known_at=_time(known_at, "known_at"),
                synthetic=synthetic,
            )
            stored = prior.record(case)
        except PriorError as exc:
            _raise(exc)
        except (ValidationError, ValueError) as exc:
            raise ToolError(f"invalid_request: {_short(exc)}") from None
        return _public(stored.model_dump(mode="json"))

    @mcp.tool(name="prior_list_cases", annotations=_READ)
    def prior_list_cases(
        agent_id: Annotated[str, Field(min_length=1)],
        as_of: AsOf,
    ) -> dict[str, Any]:
        """List cases visible at as_of. Uses the store's visible_at slice."""
        cutoff = _cutoff(as_of)
        rows = [case.model_dump(mode="json") for case in store.cases(cutoff) if case.agent_id == agent_id]
        return _public({"as_of": format_utc(cutoff), "cases": rows})

    @mcp.tool(name="prior_get_rule", annotations=_READ)
    def prior_get_rule(
        agent_id: Annotated[str, Field(min_length=1)],
        handle: Annotated[str, Field(min_length=1, description="Rule id or handle.")],
        as_of: AsOf,
    ) -> dict[str, Any]:
        """Return rule versions knowable at as_of. A future known_at is not returned."""
        cutoff = _cutoff(as_of)
        versions = [
            rule.model_dump(mode="json")
            for rule in store.memory_versions(cutoff)
            if rule.agent_id == agent_id and (rule.id == handle or rule.handle == handle)
        ]
        if not versions:
            raise ToolError("not_found: no rule visible at as_of")
        return _public({"as_of": format_utc(cutoff), "versions": versions})

    @mcp.tool(name="prior_propose_rule", annotations=_WRITE)
    def prior_propose_rule(
        agent_id: Annotated[str, Field(min_length=1)],
        handle: Annotated[str, Field(min_length=1)],
        text: Annotated[str, Field(min_length=1)],
        condition: dict[str, Any],
        effect: dict[str, Any],
        evidence: list[str],
        known_at: str,
        valid_from: str,
        synthetic: bool,
        subject_id: str | None = None,
        kind: str = "rule",
    ) -> dict[str, Any]:
        """Store a proposed rule version. Does not promote it."""
        _reject_secrets({"text": text, "condition": condition, "handle": handle})
        if not evidence:
            raise ToolError("invalid_request: evidence is required")
        try:
            version = RuleVersion(
                id=f"rv_{uuid4().hex}",
                rule_id=handle,
                handle=handle,
                agent_id=agent_id,
                subject_id=subject_id,
                kind=kind,  # type: ignore[arg-type]
                version=1,
                condition=condition,
                effect=RuleEffect.model_validate(effect),
                text=text,
                evidence=tuple(evidence),
                valid_from=_time(valid_from, "valid_from"),
                known_at=_time(known_at, "known_at"),
                inputs=tuple(evidence),
                status="proposed",
                synthetic=synthetic,
            )
            stored = store.record_rule(version)
        except PriorError as exc:
            _raise(exc)
        except (ValidationError, ValueError) as exc:
            raise ToolError(f"invalid_request: {_short(exc)}") from None
        if stored.status != "proposed":
            raise ToolError("invalid_request: a proposal must stay proposed")
        return _public(stored.model_dump(mode="json"))

    return mcp


def _cutoff(as_of: str) -> datetime:
    if not isinstance(as_of, str) or not as_of.strip():
        raise ToolError("invalid_request: as_of is required")
    return _time(as_of, "as_of")


def _time(value: str, field: str) -> datetime:
    try:
        return parse_cutoff(value)
    except PriorValidationError as exc:
        raise ToolError(f"invalid_request: {field}: {exc}") from None


def _raise(exc: PriorError) -> None:
    field = f" ({exc.field})" if exc.field else ""
    raise ToolError(f"{exc.type}: {exc}{field}") from None


def _short(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(error["msg"] for error in exc.errors())
    return str(exc).splitlines()[0]


def _reject_secrets(value: object) -> None:
    if _SECRET.search(json.dumps(value, default=str)):
        raise ToolError("invalid_request: refusing a value that looks like an API key")


def _public(payload: dict[str, Any]) -> dict[str, Any]:
    if _SECRET.search(json.dumps(payload)):
        raise ToolError("invalid_request: refusing to return a result that contains a key")
    return payload
