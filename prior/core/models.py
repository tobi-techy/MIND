"""Case, Outcome, Rule version, and Subject. Every stored object has known_at."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from pydantic.functional_validators import BeforeValidator

from prior.core.time import as_utc, format_utc, parse_utc

OutcomeLabel = Literal[
    "win",
    "loss",
    "flat",
    "dump_avoided",
    "runner_missed",
    "rug",
    "resolved_yes",
    "resolved_no",
]
Action = Literal["buy", "sell", "skip", "bet_yes", "bet_no", "open_long", "open_short", "close"]


def _ensure_utc(value: Any) -> datetime:
    if isinstance(value, str):
        return parse_utc(value)
    if isinstance(value, datetime):
        return as_utc(value)
    raise ValueError("timestamp must be a datetime or ISO-8601 string")


UtcDateTime = Annotated[
    datetime,
    BeforeValidator(_ensure_utc),
    PlainSerializer(format_utc, when_used="json"),
]


class PriorModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Instrument(PriorModel):
    chain: str = "solana"
    mint: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    market_id: str | None = None
    venue: str | None = None


class Snapshot(PriorModel):
    seen_at: UtcDateTime
    facts: dict[str, Any] = Field(default_factory=dict)


class RetrievedItem(PriorModel):
    type: Literal["rule", "playbook", "case"]
    id: str = Field(min_length=1)
    known_at: UtcDateTime
    matched: bool | None = None
    score: float | None = None


class Recalled(PriorModel):
    trace_id: str = Field(min_length=1)
    cutoff: UtcDateTime
    retrieved: tuple[RetrievedItem, ...] = ()
    max_known_at: UtcDateTime | None = None


class OutcomePending(PriorModel):
    case_id: str
    status: Literal["pending"] = "pending"


class Outcome(PriorModel):
    case_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    settled_at: UtcDateTime
    settled_by: str = "manual"
    label: OutcomeLabel
    pnl_usd: float | None = None
    pnl_pct: float | None = None
    known_at: UtcDateTime
    status: Literal["open", "partially_settled", "settled", "superseded"] = "settled"
    inputs: tuple[str, ...] = ()
    synthetic: bool


class RuleEffect(PriorModel):
    type: Literal["skip", "size_multiplier", "max_leverage", "exit_at", "prefer"]
    value: float | None = None


class RuleVersion(PriorModel):
    id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    handle: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    subject_id: str | None = None
    kind: Literal["rule", "playbook"] = "rule"
    version: int = Field(default=1, ge=1)
    condition: dict[str, Any]
    effect: RuleEffect
    text: str
    evidence: tuple[str, ...]
    valid_from: UtcDateTime
    valid_to: UtcDateTime | None = None
    known_at: UtcDateTime
    inputs: tuple[str, ...] = ()
    status: Literal["proposed", "current", "replaced", "revoked", "paused"] = "current"
    synthetic: bool


class Subject(PriorModel):
    id: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    known_at: UtcDateTime
    created_at: UtcDateTime
    synthetic: bool


class Case(PriorModel):
    id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    subject_id: str | None = None
    env: Literal["test", "live"] = "test"
    kind: Literal["spot", "prediction", "perp"] = "spot"
    action: Action
    instrument: Instrument
    decided_at: UtcDateTime
    snapshot: Snapshot
    reasoning: str | None = None
    recalled: Recalled | None = None
    recorded_at: UtcDateTime
    known_at: UtcDateTime
    inputs: tuple[str, ...] = ()
    synthetic: bool
    outcome: Outcome | OutcomePending | None = None


class RecallResult(PriorModel):
    trace_id: str
    as_of: UtcDateTime
    decision_hint: Literal["skip", "proceed"]
    rules: tuple[dict[str, Any], ...]
    playbooks: tuple[dict[str, Any], ...] = ()
    similar_cases: tuple[dict[str, Any], ...] = ()
    retrieved: tuple[RetrievedItem, ...] = ()
    max_known_at: UtcDateTime | None = None


class TouchedObject(PriorModel):
    type: str
    id: str
    known_at: UtcDateTime


class LookaheadAudit(PriorModel):
    case_id: str
    cutoff: UtcDateTime
    replay_match: bool
    objects_touched: int
    objects: tuple[TouchedObject, ...]
    max_known_at: UtcDateTime | None
    violations: tuple[str, ...]
    excluded_as_future: dict[str, int]
    passed: bool
