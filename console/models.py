"""Wire shapes for the public reads the console uses.

These mirror spec sections 2 and 6. They are not imported from `prior`.
Unknown response fields are ignored so a later spine field does not break
a read. Filter models forbid unknown fields so a typo fails before the request.
"""

from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from console.time import UtcDateTime

T = TypeVar("T")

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
CaseAction = Literal[
    "buy",
    "sell",
    "skip",
    "bet_yes",
    "bet_no",
    "open_long",
    "open_short",
    "close",
]
CaseKind = Literal["spot", "prediction", "perp"]
KeyScope = Literal["record", "recall", "read", "admin"]


class Wire(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ApiErrorBody(Wire):
    type: str = Field(min_length=1)
    message: str
    field: str | None = None


class Instrument(Wire):
    chain: str = Field(min_length=1)
    venue: str = Field(min_length=1)
    mint: str | None = None
    symbol: str | None = None
    market_id: str | None = None


class Size(Wire):
    quote_ccy: str | None = None
    quote_amount: float | None = None
    leverage: float | None = None
    probability: float | None = None


class SnapshotSource(Wire):
    name: str = Field(min_length=1)
    fetched_at: UtcDateTime


class Snapshot(Wire):
    seen_at: UtcDateTime
    facts: dict[str, Any] = Field(default_factory=dict)
    sources: list[SnapshotSource] = Field(default_factory=list)


class Intent(Wire):
    thesis: str | None = None
    horizon: str | None = None
    target_pct: float | None = None
    stop_pct: float | None = None
    confidence: float | None = None


class Risk(Wire):
    max_position_usd: float | None = None
    constraints_applied: list[str] = Field(default_factory=list)


class ModelInfo(Wire):
    provider: str = Field(min_length=1)
    id: str = Field(min_length=1)
    version: str | None = None
    temperature: float | None = None
    seed: int | None = None


class PromptInfo(Wire):
    template_id: str | None = None
    hash: str | None = None
    context_hash: str | None = None


class DataVintage(Wire):
    source: str
    dataset: str
    vintage: UtcDateTime
    revision: int | None = None


class RetrievedItem(Wire):
    type: Literal["rule", "playbook", "case"]
    id: str = Field(min_length=1)
    known_at: UtcDateTime
    matched: bool | None = None
    score: float | None = None
    embedding_id: str | None = None


class IgnoredItem(Wire):
    type: str = Field(min_length=1)
    id: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    score: float | None = None


class Recalled(Wire):
    trace_id: str = Field(min_length=1)
    cutoff: UtcDateTime
    retrieved: list[RetrievedItem] = Field(default_factory=list)
    ignored: list[IgnoredItem] = Field(default_factory=list)
    max_known_at: UtcDateTime | None = None


class Fill(Wire):
    qty: float
    price: float
    at: UtcDateTime


class Execution(Wire):
    status: Literal["filled", "failed", "partial", "not_sent"]
    fills: list[Fill] = Field(default_factory=list)
    filled_pct: float | None = None
    tx_sig: str | None = None
    quote_price: float | None = None
    fill_price: float | None = None
    slippage_pct: float | None = None
    fees_usd: float | None = None
    recorded_by: str | None = None


class CheckBack(Wire):
    id: str = Field(min_length=1)
    horizon: str = Field(min_length=1)
    due_at: UtcDateTime
    status: Literal["pending", "failed", "settled"]


class Attribution(Wire):
    benchmark: str | None = None
    benchmark_return_pct: float | None = None
    excess_return_pct: float | None = None
    execution_cost_pct: float | None = None
    decision_return_pct: float | None = None
    intent_met: bool | None = None
    luck_flag: Literal[
        "good_decision_bad_outcome",
        "bad_decision_good_outcome",
        "consistent",
        "unclear",
    ] | None = None
    decision_quality: float | None = None


class Outcome(Wire):
    case_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    settled_at: UtcDateTime
    settled_by: str = Field(min_length=1)
    label: OutcomeLabel
    known_at: UtcDateTime
    status: Literal["open", "partially_settled", "settled", "superseded"]
    pnl_usd: float | None = None
    pnl_pct: float | None = None
    price_path: dict[str, float] | None = None
    brier: float | None = None
    funding_paid_usd: float | None = None
    counterfactual_pnl_usd: float | None = None
    attribution: Attribution | None = None
    disputed: bool = False


class Regime(Wire):
    tags: list[str] = Field(default_factory=list)
    known_at: UtcDateTime | None = None


class Case(Wire):
    id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    env: Literal["test", "live"]
    kind: CaseKind
    action: CaseAction
    instrument: Instrument
    decided_at: UtcDateTime
    snapshot: Snapshot
    recorded_at: UtcDateTime
    subject_id: str | None = None
    size: Size | None = None
    reasoning: str | None = None
    intent: Intent | None = None
    risk: Risk | None = None
    model: ModelInfo | None = None
    prompt: PromptInfo | None = None
    data_vintages: list[DataVintage] = Field(default_factory=list)
    recalled: Recalled | None = None
    execution: Execution | None = None
    check_backs: list[CheckBack] = Field(default_factory=list)
    outcome: Outcome | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    cluster_id: str | None = None
    regime: Regime | None = None
    trace_id: str | None = None

    @model_validator(mode="after")
    def _time_order(self) -> Case:
        if not self.snapshot.seen_at <= self.decided_at <= self.recorded_at:
            raise ValueError("snapshot.seen_at <= decided_at <= recorded_at")
        return self


class Condition(Wire):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    all: list[Condition] | None = None
    any: list[Condition] | None = None
    not_: Condition | None = Field(default=None, alias="not")
    fact: str | None = None
    op: Literal[">", ">=", "<", "<=", "==", "!=", "in"] | None = None
    value: Any = None

    @model_validator(mode="after")
    def _atom_or_group(self) -> Condition:
        grouped = [self.all, self.any, self.not_]
        group_count = sum(item is not None for item in grouped)
        has_atom = self.fact is not None or self.op is not None
        if group_count > 1 or (has_atom and group_count):
            raise ValueError("condition is an atom or one group, not both")
        if group_count == 0:
            if not self.fact or self.op is None:
                raise ValueError("condition atom requires fact and op")
        return self


class Effect(Wire):
    type: Literal["skip", "size_multiplier", "max_leverage", "exit_at", "prefer"]
    value: Any = None


class VersionStats(Wire):
    fired: int | None = None
    saved_usd: float | None = None
    missed_usd: float | None = None
    hit_rate: float | None = None


class EvidenceStats(Wire):
    n: int | None = None
    n_effective: float | None = None
    edge_mean: float | None = None
    ci95: list[float] | None = None
    holdout_n: int | None = None
    holdout_edge: float | None = None
    fdr_q: float | None = None

    @model_validator(mode="after")
    def _ci_pair(self) -> EvidenceStats:
        if self.ci95 is not None and len(self.ci95) != 2:
            raise ValueError("ci95 must be a pair")
        return self


class KillSwitch(Wire):
    enabled: bool
    pause_if: str | None = None


class MemoryScope(Wire):
    level: Literal["subject", "agent", "org_library"]
    subject_id: str | None = None

    @model_validator(mode="after")
    def _subject_only_on_subject(self) -> MemoryScope:
        if self.level == "subject" and not self.subject_id:
            raise ValueError("subject scope requires subject_id")
        if self.level != "subject" and self.subject_id is not None:
            raise ValueError("subject_id is only set on subject scope")
        return self


class MemoryVersion(Wire):
    id: str = Field(min_length=1)
    version: int = Field(ge=1)
    status: Literal["proposed", "current", "replaced", "revoked", "paused"]
    condition: Condition
    effect: Effect
    text: str
    author: str = Field(min_length=1)
    known_at: UtcDateTime
    valid_from: UtcDateTime
    evidence: list[str] = Field(default_factory=list)
    valid_to: UtcDateTime | None = None
    created_at: UtcDateTime | None = None
    stats: VersionStats | None = None
    evidence_stats: EvidenceStats | None = None
    regime_tags: list[str] = Field(default_factory=list)
    review_at: UtcDateTime | None = None
    expires_at: UtcDateTime | None = None
    kill_switch: KillSwitch | None = None


class MemoryItem(Wire):
    id: str = Field(min_length=1)
    handle: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    scope: MemoryScope
    kind: Literal["rule", "playbook"]
    title: str
    versions: list[MemoryVersion]
    trace_id: str | None = None


class ArmSummary(Wire):
    name: str = Field(min_length=1)
    metrics: dict[str, float | int | None] = Field(default_factory=dict)


class WeekPoint(Wire):
    week: str = Field(min_length=1)
    arm: str | None = None
    metrics: dict[str, float | int | None] = Field(default_factory=dict)


class Disagreement(Wire):
    case_id: str = Field(min_length=1)
    label: str | None = None
    arms: dict[str, str] = Field(default_factory=dict)


class EvalSummary(Wire):
    id: str = Field(min_length=1)
    dataset: str | None = None
    mode: str | None = None
    arms: list[ArmSummary] = Field(default_factory=list)
    curve: list[WeekPoint] = Field(default_factory=list)
    disagreements: list[Disagreement] = Field(default_factory=list)
    trace_id: str | None = None


class ApiKey(Wire):
    id: str = Field(min_length=1)
    name: str
    prefix: str = Field(min_length=1)
    env: Literal["test", "live"]
    scopes: list[KeyScope]
    last_used_at: UtcDateTime | None = None
    revoked_at: UtcDateTime | None = None
    trace_id: str | None = None


class Page(Wire, Generic[T]):
    items: list[T]
    next_cursor: str | None
    trace_id: str | None = None


class ReadQuery(BaseModel):
    """The shell's as-of picker and subject filter, as data."""

    model_config = ConfigDict(extra="forbid")

    as_of: UtcDateTime
    subject: str | None = Field(default=None, min_length=1)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseFilters(_Strict):
    kind: CaseKind | None = None
    action: CaseAction | None = None
    symbol: str | None = Field(default=None, min_length=1)
    mint: str | None = Field(default=None, min_length=1)
    subject: str | None = Field(default=None, min_length=1)
    outcome: OutcomeLabel | None = None
    label: str | None = Field(default=None, min_length=1)
    from_time: UtcDateTime | None = None
    to_time: UtcDateTime | None = None
    needs_review: bool | None = None
    limit: int | None = Field(default=None, ge=1)
    cursor: str | None = Field(default=None, min_length=1)

    def to_query(self) -> dict[str, str]:
        from console.time import format_as_of

        pairs: dict[str, str] = {}
        for name in ("kind", "action", "symbol", "mint", "subject", "outcome", "label", "cursor"):
            value = getattr(self, name)
            if value is not None:
                pairs[name] = value
        if self.from_time is not None:
            pairs["from"] = format_as_of(self.from_time)
        if self.to_time is not None:
            pairs["to"] = format_as_of(self.to_time)
        if self.needs_review is not None:
            pairs["needs_review"] = "true" if self.needs_review else "false"
        if self.limit is not None:
            pairs["limit"] = str(self.limit)
        return pairs


Condition.model_rebuild()


class MemoryFilters(_Strict):
    kind: Literal["rule", "playbook"] | None = None
    scope: Literal["agent", "subject"] | None = None
    subject: str | None = Field(default=None, min_length=1)
    status: Literal["current", "proposed"] | None = None
    limit: int | None = Field(default=None, ge=1)
    cursor: str | None = Field(default=None, min_length=1)

    def to_query(self) -> dict[str, str]:
        pairs: dict[str, str] = {}
        for name in ("kind", "scope", "subject", "status", "cursor"):
            value = getattr(self, name)
            if value is not None:
                pairs[name] = value
        if self.limit is not None:
            pairs["limit"] = str(self.limit)
        return pairs
