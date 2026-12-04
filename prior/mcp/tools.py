"""Five tools. Each one calls the store. None of them keeps a copy of it."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import ValidationError

from prior import Prior
from prior.core.errors import PriorError
from prior.core.models import (
    Action,
    Case,
    Instrument,
    Page,
    PriorModel,
    RecallResult,
    RuleEffect,
    RuleVersion,
    Size,
    Snapshot,
    UtcDateTime,
)
from prior.core.time import as_utc
from prior.sdk.time import parse_cutoff
from prior.services.consolidate import promotable
from prior.store import Store

_LIMIT = 50
_LIMIT_MAX = 200


class RuleLookup(PriorModel):
    versions: tuple[RuleVersion, ...]
    current_id: str | None


class _Record(PriorModel):
    agent_id: str
    action: Action
    instrument: Instrument
    decided_at: UtcDateTime
    snapshot: Snapshot
    recorded_at: UtcDateTime
    synthetic: bool
    id: str | None = None
    subject_id: str | None = None
    env: Literal["test", "live"] = "test"
    kind: Literal["spot", "prediction", "perp"] = "spot"
    reasoning: str | None = None
    known_at: UtcDateTime | None = None
    inputs: tuple[str, ...] = ()
    size: Size | None = None


class _Propose(PriorModel):
    agent_id: str
    handle: str
    condition: dict[str, Any]
    effect: RuleEffect
    text: str
    evidence: tuple[str, ...]
    known_at: UtcDateTime
    valid_from: UtcDateTime
    synthetic: bool
    subject_id: str | None = None
    kind: Literal["rule", "playbook"] = "rule"
    version: int = 1
    id: str | None = None
    rule_id: str | None = None


def prior_recall(
    store: Store,
    *,
    agent_id: str,
    snapshot: Snapshot | dict[str, Any],
    as_of: datetime | str | None = None,
    subject_id: str | None = None,
) -> RecallResult:
    seen = snapshot if isinstance(snapshot, Snapshot) else Snapshot.model_validate(snapshot)
    return Prior(store).recall(
        seen,
        _cutoff(as_of),
        agent_id=agent_id,
        subject_id=subject_id,
    )


def prior_record_case(store: Store, body: dict[str, Any]) -> Case:
    refused = next((name for name in ("recalled", "outcome", "execution", "check_backs") if name in body), None)
    if refused is not None:
        raise PriorError(
            "invalid_request",
            "record writes a case; recall and outcomes come from the store",
            field=refused,
        )
    try:
        args = _Record.model_validate(body)
    except ValidationError as exc:
        raise _invalid(exc) from exc
    case = Case(
        id=args.id or f"case_{uuid4().hex}",
        agent_id=args.agent_id,
        subject_id=args.subject_id,
        env=args.env,
        kind=args.kind,
        action=args.action,
        instrument=args.instrument,
        decided_at=args.decided_at,
        snapshot=args.snapshot,
        reasoning=args.reasoning,
        recorded_at=args.recorded_at,
        known_at=args.known_at or args.decided_at,
        inputs=args.inputs,
        synthetic=args.synthetic,
        size=args.size,
    )
    return Prior(store).record(case)


def prior_list_cases(
    store: Store,
    *,
    agent_id: str,
    as_of: datetime | str | None = None,
    kind: str | None = None,
    action: str | None = None,
    symbol: str | None = None,
    mint: str | None = None,
    subject_id: str | None = None,
    from_time: datetime | str | None = None,
    to_time: datetime | str | None = None,
    limit: int = _LIMIT,
    cursor: str | None = None,
) -> Page[Case]:
    if not agent_id:
        raise PriorError("invalid_request", "agent_id is required", field="agent_id")
    window = _bound(limit)
    cutoff = _cutoff(as_of)
    start_at = parse_cutoff(from_time) if from_time is not None else None
    end_at = parse_cutoff(to_time) if to_time is not None else None
    rows = [
        case
        for case in store.cases(cutoff)
        if case.agent_id == agent_id
        and (kind is None or case.kind == kind)
        and (action is None or case.action == action)
        and (symbol is None or case.instrument.symbol == symbol)
        and (mint is None or case.instrument.mint == mint)
        and (subject_id is None or case.subject_id == subject_id)
        and (start_at is None or case.decided_at >= start_at)
        and (end_at is None or case.decided_at <= end_at)
    ]
    start = 0
    if cursor:
        ids = [case.id for case in rows]
        if cursor not in ids:
            raise PriorError("invalid_request", "cursor is not in this list", field="cursor")
        start = ids.index(cursor) + 1
    page = rows[start : start + window]
    next_cursor = page[-1].id if len(rows) > start + window else None
    return Page(items=list(page), next_cursor=next_cursor)


def prior_get_rule(
    store: Store,
    *,
    agent_id: str,
    rule_id: str,
    as_of: datetime | str | None = None,
) -> RuleLookup:
    if not agent_id or not rule_id:
        raise PriorError("invalid_request", "agent_id and rule_id are required", field="rule_id")
    matched = [
        version
        for version in store.memory_versions(_cutoff(as_of))
        if version.agent_id == agent_id and (version.id == rule_id or version.handle == rule_id)
    ]
    if not matched:
        raise PriorError("not_found", f"no rule {rule_id}", field="rule_id")
    ordered = tuple(sorted(matched, key=lambda version: (version.version, version.id)))
    current = [version for version in ordered if version.status == "current"]
    return RuleLookup(
        versions=ordered,
        current_id=max(current, key=lambda version: version.version).id if current else None,
    )


def prior_propose_rule(store: Store, body: dict[str, Any]) -> RuleVersion:
    if body.get("status", "proposed") != "proposed":
        raise PriorError("invalid_request", "a proposal is not a current rule", field="status")
    try:
        args = _Propose.model_validate(body)
    except ValidationError as exc:
        raise _invalid(exc) from exc
    if not promotable(args.condition, args.known_at):
        raise PriorError(
            "invalid_request",
            "this condition matches every priced token",
            field="condition",
        )
    version = RuleVersion(
        id=args.id or f"rv_{uuid4().hex}",
        rule_id=args.rule_id or f"rule_{uuid4().hex}",
        handle=args.handle,
        agent_id=args.agent_id,
        subject_id=args.subject_id,
        kind=args.kind,
        version=args.version,
        condition=args.condition,
        effect=args.effect,
        text=args.text,
        evidence=args.evidence,
        valid_from=args.valid_from,
        known_at=args.known_at,
        inputs=args.evidence,
        status="proposed",
        synthetic=args.synthetic,
    )
    return store.record_rule(version)


def call_tool(store: Store, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise PriorError("invalid_request", "arguments must be an object", field="arguments")
    if name not in TOOLS:
        raise PriorError("not_found", f"unknown tool {name}", field="name")
    if name == "prior_recall":
        result = prior_recall(
            store,
            agent_id=arguments["agent_id"],
            snapshot=arguments["snapshot"],
            as_of=arguments.get("as_of"),
            subject_id=arguments.get("subject_id"),
        )
    elif name == "prior_record_case":
        result = prior_record_case(store, arguments)
    elif name == "prior_list_cases":
        result = prior_list_cases(
            store,
            agent_id=arguments["agent_id"],
            as_of=arguments.get("as_of"),
            kind=arguments.get("kind"),
            action=arguments.get("action"),
            symbol=arguments.get("symbol"),
            mint=arguments.get("mint"),
            subject_id=arguments.get("subject_id"),
            from_time=arguments.get("from"),
            to_time=arguments.get("to"),
            limit=arguments.get("limit", _LIMIT),
            cursor=arguments.get("cursor"),
        )
    elif name == "prior_get_rule":
        result = prior_get_rule(
            store,
            agent_id=arguments["agent_id"],
            rule_id=arguments.get("rule_id") or arguments.get("handle") or "",
            as_of=arguments.get("as_of"),
        )
    else:
        result = prior_propose_rule(store, arguments)
    return result.model_dump(mode="json")


def _cutoff(value: datetime | str | None) -> datetime:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise PriorError("invalid_request", "as_of is required", field="as_of")
    return as_utc(parse_cutoff(value))


def _bound(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PriorError("invalid_request", "limit must be a positive integer", field="limit")
    return min(value, _LIMIT_MAX)


def _invalid(exc: ValidationError) -> PriorError:
    first = exc.errors()[0]
    loc = first.get("loc") or ()
    field = ".".join(str(part) for part in loc) or None
    return PriorError("invalid_request", str(first.get("msg") or "invalid tool arguments"), field=field)


def _schema(
    name: str,
    title: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    *,
    read_only: bool,
) -> dict[str, Any]:
    return {
        "name": name,
        "title": title,
        "description": description,
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": required,
        },
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": False,
            "idempotentHint": read_only,
            "openWorldHint": False,
        },
    }


_STRING = {"type": "string"}
_OBJECT = {"type": "object"}

TOOLS: dict[str, dict[str, Any]] = {
    "prior_recall": _schema(
        "prior_recall",
        "Recall",
        "Read rules visible at as_of from the store. Advises skip or proceed. Does not decide and does not write. as_of is required.",
        {
            "agent_id": _STRING,
            "snapshot": {
                "type": "object",
                "properties": {"seen_at": _STRING, "facts": _OBJECT},
                "required": ["seen_at"],
            },
            "as_of": _STRING,
            "subject_id": _STRING,
        },
        ["agent_id", "snapshot", "as_of"],
        read_only=True,
    ),
    "prior_record_case": _schema(
        "prior_record_case",
        "Record case",
        "Append a case to the store. The attached recall is computed by the store. An outcome is not accepted.",
        {
            "agent_id": _STRING,
            "action": _STRING,
            "instrument": _OBJECT,
            "decided_at": _STRING,
            "snapshot": _OBJECT,
            "recorded_at": _STRING,
            "synthetic": {"type": "boolean"},
            "id": _STRING,
            "subject_id": _STRING,
            "env": {"type": "string", "enum": ["test", "live"]},
            "kind": {"type": "string", "enum": ["spot", "prediction", "perp"]},
            "reasoning": _STRING,
            "known_at": _STRING,
            "inputs": {"type": "array", "items": _STRING},
            "size": _OBJECT,
        },
        ["agent_id", "action", "instrument", "decided_at", "snapshot", "recorded_at", "synthetic"],
        read_only=False,
    ),
    "prior_list_cases": _schema(
        "prior_list_cases",
        "List cases",
        "List cases the store can see at as_of for one agent. A missing as_of is an error.",
        {
            "agent_id": _STRING,
            "as_of": _STRING,
            "kind": _STRING,
            "action": _STRING,
            "symbol": _STRING,
            "mint": _STRING,
            "subject_id": _STRING,
            "from": _STRING,
            "to": _STRING,
            "limit": {"type": "integer", "minimum": 1},
            "cursor": _STRING,
        },
        ["agent_id", "as_of"],
        read_only=True,
    ),
    "prior_get_rule": _schema(
        "prior_get_rule",
        "Get rule",
        "Read rule versions knowable at as_of. A missing as_of is an error. current_id is null when every visible version is still a proposal.",
        {
            "agent_id": _STRING,
            "rule_id": _STRING,
            "handle": _STRING,
            "as_of": _STRING,
        },
        ["agent_id", "as_of"],
        read_only=True,
    ),
    "prior_propose_rule": _schema(
        "prior_propose_rule",
        "Propose rule",
        "Append a proposed rule version. Does not promote. A proposal is never a current rule, and recall ignores it.",
        {
            "agent_id": _STRING,
            "handle": _STRING,
            "condition": _OBJECT,
            "effect": _OBJECT,
            "text": _STRING,
            "evidence": {"type": "array", "items": _STRING},
            "known_at": _STRING,
            "valid_from": _STRING,
            "synthetic": {"type": "boolean"},
            "subject_id": _STRING,
            "kind": {"type": "string", "enum": ["rule", "playbook"]},
            "version": {"type": "integer"},
            "id": _STRING,
            "rule_id": _STRING,
        },
        ["agent_id", "handle", "condition", "effect", "text", "evidence", "known_at", "valid_from", "synthetic"],
        read_only=False,
    ),
}
