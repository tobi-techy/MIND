"""Turn check-back readings into a new outcome version.

This never mutates an existing outcome. The caller appends the returned
version. known_at is the latest read time among the inputs, never a due_at.

Skip labels use the 24h price. dump_avoided is a drop of more than
SkipThresholds.dump_drop (default 50%). runner_missed is a rise of more than
SkipThresholds.runner_multiple (default 2x). Other horizons only fill
price_path.
"""

from datetime import datetime
from decimal import Decimal

from prior.services.checkback import PRIMARY_HORIZON
from prior.services.models import (
    Attribution,
    CaseRecord,
    CheckBack,
    Outcome,
    OutcomeLabel,
    SkipThresholds,
    as_decimal,
    require_utc,
)

PATH_ORDER = ("1h", "6h", "24h", "7d", "close", "liquidation")
SHORT_ACTIONS = frozenset({"sell", "open_short", "close"})


class NotSettleable(Exception):
    def __init__(self, case_id: str) -> None:
        self.case_id = case_id
        super().__init__(f"{case_id} has no check-back reading to settle")


class MissingReferencePrice(Exception):
    def __init__(self, case_id: str) -> None:
        self.case_id = case_id
        super().__init__(f"{case_id} has no reference price")


def settle(
    case: CaseRecord,
    check_backs: list[CheckBack],
    *,
    previous: Outcome | None = None,
    thresholds: SkipThresholds | None = None,
    benchmark: str | None = None,
    benchmark_return_pct: Decimal | None = None,
) -> Outcome:
    """Append an outcome version. previous is not modified."""

    if previous is not None and previous.case_id != case.id:
        raise ValueError("previous outcome is for a different case")
    readings = [cb for cb in check_backs if cb.case_id == case.id and _usable(cb)]
    if not readings:
        raise NotSettleable(case.id)
    thresholds = thresholds or SkipThresholds()
    path = _price_path(readings)
    label_horizon = _label_horizon(case)
    primary = _reading(readings, label_horizon)
    version = 1 if previous is None else previous.version + 1
    disputed = False if previous is None else previous.disputed
    inputs = tuple(cb.id for cb in readings)
    known_at = max(require_utc(cb.known_at, "known_at") for cb in readings if cb.known_at)

    if primary is None:
        return Outcome(
            case_id=case.id,
            version=version,
            settled_at=None,
            settled_by=f"checkback:{readings[-1].horizon}",
            label=None,
            pnl_usd=None,
            pnl_pct=None,
            price_path=path,
            known_at=known_at,
            status="partially_settled",
            attribution=_attribution(None, None, None, None, benchmark, benchmark_return_pct),
            disputed=disputed,
            inputs=inputs,
        )

    known_at = require_utc(primary.known_at, "known_at")
    settled_at = _event_time(primary)
    if label_horizon == "resolution" and primary.resolution is None:
        raise NotSettleable(case.id)
    label = _label(case, primary, path, thresholds)
    entry = _entry_price(case) if case.kind != "prediction" else None
    exit_price = primary.price_usd
    pnl_pct, pnl_usd, counterfactual = _pnl(case, entry, exit_price)
    decision_return = _decision_return(case, exit_price)
    execution_cost = _execution_cost(case)
    intent = _intent_met(case, path, entry)
    funding = primary.funding_paid_usd
    brier = _brier(case, primary)
    settled_by = _settled_by(primary)
    return Outcome(
        case_id=case.id,
        version=version,
        settled_at=settled_at,
        settled_by=settled_by,
        label=label,
        pnl_usd=pnl_usd,
        pnl_pct=pnl_pct,
        price_path=path,
        brier=brier,
        funding_paid_usd=funding,
        counterfactual_pnl_usd=counterfactual,
        known_at=known_at,
        status="settled",
        attribution=_attribution(
            pnl_pct if case.action != "skip" else None,
            decision_return,
            execution_cost,
            intent,
            benchmark,
            benchmark_return_pct,
        ),
        disputed=disputed,
        inputs=inputs,
    )


def _usable(checkback: CheckBack) -> bool:
    if checkback.status != "settled" or checkback.known_at is None:
        return False
    if checkback.horizon == "resolution":
        return checkback.resolution in {"yes", "no"}
    return checkback.price_usd is not None


def _price_path(readings: list[CheckBack]) -> dict[str, Decimal]:
    path: dict[str, Decimal] = {}
    for horizon in PATH_ORDER:
        reading = _reading(readings, horizon)
        if reading is not None and reading.price_usd is not None and horizon in {"1h", "6h", "24h", "7d"}:
            path[horizon] = reading.price_usd
    return path


def _reading(readings: list[CheckBack], horizon: str) -> CheckBack | None:
    found = [cb for cb in readings if cb.horizon == horizon]
    return found[-1] if found else None


def _label_horizon(case: CaseRecord) -> str:
    if case.action == "skip" and case.kind != "prediction":
        return "24h"
    return PRIMARY_HORIZON[case.kind]


def _label(
    case: CaseRecord,
    primary: CheckBack,
    path: dict[str, Decimal],
    thresholds: SkipThresholds,
) -> OutcomeLabel:
    if case.kind == "prediction":
        if primary.resolution == "yes":
            return "resolved_yes"
        return "resolved_no"
    if case.action == "skip":
        entry = _entry_price(case)
        exit_price = path.get("24h", primary.price_usd)
        if exit_price is None:
            raise NotSettleable(case.id)
        return _skip_label(entry, exit_price, thresholds)
    entry = _entry_price(case)
    exit_price = primary.price_usd
    if exit_price is None:
        raise NotSettleable(case.id)
    pct = _signed_return(case.action, entry, exit_price)
    if pct > 0:
        return "win"
    if pct < 0:
        return "loss"
    return "flat"


def _skip_label(entry: Decimal, exit_price: Decimal, thresholds: SkipThresholds) -> OutcomeLabel:
    if entry <= 0:
        raise MissingReferencePrice("entry")
    ratio = exit_price / entry
    if ratio < (1 - thresholds.dump_drop):
        return "dump_avoided"
    if ratio > thresholds.runner_multiple:
        return "runner_missed"
    return "flat"


def _entry_price(case: CaseRecord) -> Decimal:
    if case.action == "skip" or case.execution is None:
        facts = case.snapshot.facts if case.snapshot else {}
        raw = facts.get("price_usd")
        if raw is None or isinstance(raw, bool):
            raise MissingReferencePrice(case.id)
        price = as_decimal(raw)
        if price <= 0:
            raise MissingReferencePrice(case.id)
        return price
    execution = case.execution
    if execution.fill_price is not None:
        return execution.fill_price
    if execution.fills:
        return execution.fills[0].price
    if execution.quote_price is not None:
        return execution.quote_price
    raise MissingReferencePrice(case.id)


def _signed_return(action: str, entry: Decimal, exit_price: Decimal) -> Decimal:
    if entry == 0:
        raise MissingReferencePrice("entry")
    raw = (exit_price - entry) / entry * Decimal(100)
    if action in SHORT_ACTIONS:
        return -raw
    return raw


def _pnl(
    case: CaseRecord,
    entry: Decimal | None,
    exit_price: Decimal | None,
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    if case.kind == "prediction" or entry is None or exit_price is None:
        return None, None, None
    if case.action == "skip":
        move = (exit_price - entry) / entry
        amount = case.size.quote_amount if case.size else None
        counterfactual = None if amount is None else amount * move
        return Decimal(0), Decimal(0), counterfactual
    pct = _signed_return(case.action, entry, exit_price)
    amount = case.size.quote_amount if case.size else None
    if amount is None:
        return pct, None, None
    filled = Decimal(1)
    if case.execution is not None and case.execution.filled_pct is not None:
        filled = case.execution.filled_pct / Decimal(100)
    fees = Decimal(0)
    if case.execution is not None and case.execution.fees_usd is not None:
        fees = case.execution.fees_usd
    return pct, amount * filled * pct / Decimal(100) - fees, None


def _decision_return(case: CaseRecord, exit_price: Decimal | None) -> Decimal | None:
    if case.action == "skip" or exit_price is None or case.execution is None:
        return None
    quote = case.execution.quote_price
    if quote is None or quote == 0:
        return None
    return _signed_return(case.action, quote, exit_price)


def _execution_cost(case: CaseRecord) -> Decimal | None:
    if case.action == "skip" or case.execution is None:
        return None
    execution = case.execution
    quote = execution.quote_price
    fill = execution.fill_price
    if quote is None or quote == 0 or fill is None:
        return None
    if case.action in SHORT_ACTIONS:
        slip = (quote - fill) / quote * Decimal(100)
    else:
        slip = (fill - quote) / quote * Decimal(100)
    fees = execution.fees_usd or Decimal(0)
    amount = case.size.quote_amount if case.size and case.size.quote_amount else None
    fee_pct = Decimal(0) if amount is None else fees / amount * Decimal(100)
    return slip + fee_pct


def _intent_met(
    case: CaseRecord,
    path: dict[str, Decimal],
    entry: Decimal | None,
) -> bool | None:
    if case.intent is None or case.intent.target_pct is None or entry is None or entry == 0:
        return None
    if case.action == "skip":
        return None
    limit = case.intent.horizon or "24h"
    ordered = [h for h in ("1h", "6h", "24h", "7d") if h in path and _within(h, limit)]
    if not ordered:
        return None
    target = entry * (1 + case.intent.target_pct / Decimal(100))
    stop = None
    if case.intent.stop_pct is not None:
        stop = entry * (1 + case.intent.stop_pct / Decimal(100))
    for horizon in ordered:
        price = path[horizon]
        if stop is not None and price <= stop:
            return False
        if price >= target:
            return True
    return False


def _within(horizon: str, limit: str) -> bool:
    order = ("1h", "6h", "24h", "7d")
    if limit not in order or horizon not in order:
        return horizon == limit
    return order.index(horizon) <= order.index(limit)


def _brier(case: CaseRecord, primary: CheckBack) -> Decimal | None:
    if case.kind != "prediction" or case.size is None or case.size.probability is None:
        return None
    if primary.resolution not in {"yes", "no"}:
        return None
    outcome = Decimal(1) if primary.resolution == "yes" else Decimal(0)
    return (case.size.probability - outcome) ** 2


def _event_time(primary: CheckBack) -> datetime | None:
    if primary.horizon in {"resolution", "close", "liquidation"}:
        return primary.event_at
    return require_utc(primary.due_at, "due_at")


def _settled_by(primary: CheckBack) -> str:
    if primary.horizon == "resolution":
        return "resolution"
    if primary.close_reason == "liquidation":
        return "liquidation"
    if primary.horizon == "close":
        return "close"
    return f"checkback:{primary.horizon}"


def _attribution(
    pnl_pct: Decimal | None,
    decision_return: Decimal | None,
    execution_cost: Decimal | None,
    intent_met: bool | None,
    benchmark: str | None,
    benchmark_return_pct: Decimal | None,
) -> Attribution:
    excess = None
    if pnl_pct is not None and benchmark_return_pct is not None:
        excess = pnl_pct - benchmark_return_pct
    return Attribution(
        benchmark=benchmark,
        benchmark_return_pct=benchmark_return_pct,
        excess_return_pct=excess,
        execution_cost_pct=execution_cost,
        decision_return_pct=decision_return,
        intent_met=intent_met,
        luck_flag="unclear",
        decision_quality=None,
    )
