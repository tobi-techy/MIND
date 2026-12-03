"""Spec types for check-backs and settlement.

These match PRIOR-TECHNICAL-SPEC sections 2.3, 2.4, and 5.1. They live here
because prior.core is not on main yet. Import them from prior.services.models.
Do not copy them into prior.core, and do not import prior.core from here.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["spot", "prediction", "perp"]
Action = Literal[
    "buy",
    "sell",
    "skip",
    "bet_yes",
    "bet_no",
    "open_long",
    "open_short",
    "close",
]
CheckBackStatus = Literal["pending", "settled", "failed"]
OutcomeStatus = Literal["open", "partially_settled", "settled", "superseded"]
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
LuckFlag = Literal[
    "good_decision_bad_outcome",
    "bad_decision_good_outcome",
    "consistent",
    "unclear",
]
CloseReason = Literal["close", "liquidation"]


def require_utc(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, str, float)):
        raise TypeError(f"not a decimal: {type(value).__name__}")
    return Decimal(str(value))


class Instrument(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    chain: str
    mint: str | None = None
    symbol: str | None = None
    market_id: str | None = None
    venue: str | None = None


class Size(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    quote_ccy: str = "USDC"
    quote_amount: Decimal | None = None
    leverage: Decimal | None = None
    probability: Decimal | None = None


class Fill(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    qty: Decimal
    price: Decimal
    at: datetime


class Execution(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["filled", "failed", "partial", "not_sent"]
    fills: tuple[Fill, ...] = ()
    filled_pct: Decimal | None = None
    fill_price: Decimal | None = None
    quote_price: Decimal | None = None
    fees_usd: Decimal | None = None


class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    seen_at: datetime
    facts: dict[str, Decimal | str | bool] = Field(default_factory=dict)


class Intent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    thesis: str | None = None
    horizon: str | None = None
    target_pct: Decimal | None = None
    stop_pct: Decimal | None = None
    confidence: Decimal | None = None


class CaseRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    agent_id: str
    kind: Kind
    action: Action
    instrument: Instrument
    decided_at: datetime
    snapshot: Snapshot | None = None
    size: Size | None = None
    intent: Intent | None = None
    execution: Execution | None = None
    recorded_at: datetime | None = None


class CheckBack(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    case_id: str
    horizon: str
    due_at: datetime
    status: CheckBackStatus
    known_at: datetime | None = None
    price_usd: Decimal | None = None
    liquidity_usd: Decimal | None = None
    resolution: Literal["yes", "no"] | None = None
    close_reason: CloseReason | None = None
    funding_paid_usd: Decimal | None = None
    event_at: datetime | None = None
    attempts: int = 0
    retries: int = 0
    next_retry_at: datetime | None = None
    max_due_at: datetime | None = None
    error: str | None = None
    source: str | None = None
    inputs: tuple[str, ...] = ()


class Attribution(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    benchmark: str | None = None
    benchmark_return_pct: Decimal | None = None
    excess_return_pct: Decimal | None = None
    execution_cost_pct: Decimal | None = None
    decision_return_pct: Decimal | None = None
    intent_met: bool | None = None
    luck_flag: LuckFlag = "unclear"
    decision_quality: Decimal | None = None


class Outcome(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str
    version: int
    settled_at: datetime | None
    settled_by: str
    label: OutcomeLabel | None
    pnl_usd: Decimal | None
    pnl_pct: Decimal | None
    price_path: dict[str, Decimal]
    brier: Decimal | None = None
    funding_paid_usd: Decimal | None = None
    counterfactual_pnl_usd: Decimal | None = None
    known_at: datetime
    status: OutcomeStatus
    attribution: Attribution
    disputed: bool = False
    inputs: tuple[str, ...] = ()


class SkipThresholds(BaseModel):
    """Skip labels. Defaults are spec section 2.4: 50% drop, 2x rise, over 24h."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    dump_drop: Decimal = Decimal("0.50")
    runner_multiple: Decimal = Decimal("2")
