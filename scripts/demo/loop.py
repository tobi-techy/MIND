"""One live tick: the same feed, two arms, Prior on and off.

Each tick opens a `case_without_*` / `case_with_*` pair per subject from the live
Jupiter prediction feed, records the pair into the store, and then runs the
check-backs that are due. The baseline arm is the same policy with an empty
memory set. No price, fill, or outcome is invented: a feed that cannot be read
is reported, and a market that is not resolved stays pending.

Data by Coingecko API.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from prior.adapters.jupiter_predict import (
    CATEGORIES,
    COINGECKO_ATTRIBUTION,
    CoinGeckoSpot,
    JupiterClient,
    Market,
    UrlTransport,
    decide as prediction_decide,
    facts_for,
    markets_from_events,
    parse_market,
    select_markets,
    spot_from_env,
    window_end,
)
from prior.adapters.prices.coingecko import CoinGeckoOnchainPrice
from prior.checklist.decision import decide as checklist_decide
from prior.checklist.models import Context, Fact
from prior.core.errors import PriorError
from prior.core.models import Case, Instrument, RecallResult, Recalled, RetrievedItem, Size, Snapshot
from prior.core.time import as_utc
from prior.recall import recall as prior_recall
from prior.services.runner import RunResult, SpotPriceSource, run_due
from prior.store.sqlite import Store

PREDICTION_AGENT = "ag_prediction"
MEMECOIN_AGENT = "ag_memecoin"
PRIOR_ARM = "prior"
BASELINE_ARM = "no_memory"
ARM_PREFIX = {PRIOR_ARM: "case_with", BASELINE_ARM: "case_without"}
PAPER_QUOTE_CCY = "SOL"
PAPER_QUOTE_AMOUNT = 0.01
DEFAULT_MEMECOIN_MINT = "BB843oCDKgqZyQXiGfF5RAHF1ZYsEBQx8oxGq5dPZqHq"
DEFAULT_MEMECOIN_SYMBOL = "BB84"
MEMECOIN_MINT_ENV = "PRIOR_DEMO_MINT"
DB_ENV = "PRIOR_DEMO_DB"
DEFAULT_DB = Path.home() / ".capy/work/demo-loop/prior.db"
AGENT_FOR = {"prediction": PREDICTION_AGENT, "spot": MEMECOIN_AGENT}


@dataclass(frozen=True)
class TickResult:
    tick_at: datetime
    window_end: datetime
    window_closed: bool
    sol_price_usd: float | None
    markets_seen: int
    markets_selected: tuple[str, ...]
    recorded: tuple[str, ...]
    already_recorded: tuple[str, ...]
    spot_subject: str
    spot_status: str
    spot_cases: tuple[str, ...]
    run: RunResult
    errors: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "tick_at": _stamp(self.tick_at),
            "window_end": _stamp(self.window_end),
            "window_closed": self.window_closed,
            "sol_price_usd": self.sol_price_usd,
            "sol_price_attribution": COINGECKO_ATTRIBUTION if self.sol_price_usd is not None else None,
            "markets_seen": self.markets_seen,
            "markets_selected": list(self.markets_selected),
            "recorded": list(self.recorded),
            "already_recorded": list(self.already_recorded),
            "spot_subject": self.spot_subject,
            "spot_status": self.spot_status,
            "spot_cases": list(self.spot_cases),
            "ran": self.run.ran,
            "settled": self.run.settled,
            "failed": self.run.failed,
            "skipped": self.run.skipped,
            "errors": list(self.errors),
            "attribution": COINGECKO_ATTRIBUTION,
        }

    def line(self) -> str:
        data = self.as_dict()
        parts = ["tick", _stamp(self.tick_at)]
        for key in (
            "markets_seen",
            "markets_selected",
            "recorded",
            "already_recorded",
            "spot_status",
            "spot_cases",
            "ran",
            "settled",
            "failed",
            "skipped",
            "sol_price_usd",
            "window_closed",
        ):
            value = data[key]
            parts.extend([key, ",".join(value) if isinstance(value, list) else _text(value)])
        for error in self.errors:
            parts.extend(["error", error])
        parts.extend(["attribution", COINGECKO_ATTRIBUTION])
        return "\t".join(parts)


@dataclass(frozen=True)
class Resolution:
    resolved: bool
    outcome: str | None
    source: str


class JupiterResolution:
    """A resolution source over the Jupiter market endpoint, live only."""

    def __init__(self, jupiter: JupiterClient) -> None:
        self._jupiter = jupiter

    def fetch_resolution(self, *, market_id: str) -> Resolution:
        payload, _ = self._jupiter.market(market_id)
        market = parse_market(payload)
        if market is None or market.market_id != market_id:
            return Resolution(False, None, "jupiter_predict")
        outcome = market.result if market.result in {"yes", "no"} else None
        return Resolution(outcome is not None, outcome, "jupiter_predict")


class SpotMemecoin:
    """The memecoin subject's spot quote from the CoinGecko onchain endpoint."""

    def __init__(self, source: SpotPriceSource, *, chain: str, mint: str, symbol: str) -> None:
        self.source = source
        self.chain = chain
        self.mint = mint
        self.symbol = symbol

    def quote(self) -> Any:
        return self.source.fetch_spot_price(chain=self.chain, mint=self.mint)


def case_id(arm: str, subject: str) -> str:
    if arm not in ARM_PREFIX:
        raise PriorError("invalid_request", f"unknown arm {arm!r}; the demo has {tuple(ARM_PREFIX)}", field="arm")
    digest = hashlib.sha256(f"{arm}:{subject}".encode()).hexdigest()[:12]
    return f"{ARM_PREFIX[arm]}_{digest}"


def open_memecoin_source() -> CoinGeckoOnchainPrice | None:
    api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if not api_key:
        return None
    tier = os.environ.get("COINGECKO_TIER", "demo")
    return CoinGeckoOnchainPrice(api_key, tier=tier)


def tick(
    store: Store,
    jupiter: JupiterClient,
    *,
    now: datetime,
    sol: CoinGeckoSpot | None = None,
    spot: SpotMemecoin | None = None,
    recall_at: Callable[..., Any],
) -> TickResult:
    started = as_utc(now)
    end = window_end()
    errors: list[str] = []
    fetched: list[datetime] = []
    seen: list[Market] = []
    for category in CATEGORIES:
        try:
            payload, at = jupiter.list_events(provider="polymarket", category=category)
        except RuntimeError as exc:
            errors.append(str(exc))
            continue
        fetched.append(as_utc(at))
        for market in markets_from_events(payload, category=category):
            if market.market_id not in {found.market_id for found in seen}:
                seen.append(market)
    sol_price: float | None = None
    if sol is not None:
        try:
            sol_price, at = sol.sol_usd()
        except RuntimeError as exc:
            errors.append(str(exc))
        else:
            fetched.append(as_utc(at))
    seen_at = min(fetched) if fetched else started
    decided_at = max(started, seen_at)
    window_closed = started > end
    if window_closed:
        errors.append(f"window_closed: the recording window ended at {_stamp(end)}")
    selected = () if window_closed else select_markets(tuple(seen), started, window_end_at=end)
    recorded: list[str] = []
    already: list[str] = []
    recall = recall_at
    for market in selected:
        pair, existing = _prediction_pair(store, market, seen_at=seen_at, decided_at=decided_at, sol_price=sol_price, recall=recall)
        if pair is None:
            already.extend(existing)
            continue
        for case in pair:
            try:
                store.record_case(case)
            except PriorError as exc:
                if exc.type == "conflict":
                    already.append(case.id)
                    continue
                raise
            recorded.append(case.id)
    spot_ids: list[str] = []
    spot_status = "no_price_source" if spot is None else "no_price"
    if spot is not None:
        spot_status, spot_ids = _record_spot(
            store,
            spot,
            seen_at=seen_at,
            decided_at=decided_at,
            sol_price=sol_price,
            recall=recall,
        )
    run = run_due(
        store,
        now=started,
        spot=spot.source if spot is not None else None,
        resolution=JupiterResolution(jupiter),
        clock=lambda: started,
    )
    return TickResult(
        tick_at=started,
        window_end=end,
        window_closed=window_closed,
        sol_price_usd=sol_price,
        markets_seen=len(seen),
        markets_selected=tuple(market.market_id for market in selected),
        recorded=tuple(recorded),
        already_recorded=tuple(already),
        spot_subject=spot.mint if spot is not None else DEFAULT_MEMECOIN_MINT,
        spot_status=spot_status,
        spot_cases=tuple(spot_ids),
        run=run,
        errors=tuple(errors),
    )


def recall_via(store: Store) -> Callable[..., Any]:
    """Recall through the core path the store's replay recomputes, so a live case replays."""

    def recall(snapshot: Snapshot, as_of: datetime, *, agent_id: str, subject_id: str | None = None) -> RecallResult:
        cutoff = as_utc(as_of)
        return prior_recall(store.visible_at(cutoff), snapshot, cutoff, agent_id=agent_id, subject_id=subject_id)

    return recall


def _prediction_pair(
    store: Store,
    market: Market,
    *,
    seen_at: datetime,
    decided_at: datetime,
    sol_price: float | None,
    recall: Callable[..., Any],
) -> tuple[tuple[Case, Case] | None, tuple[str, ...]]:
    ids = (case_id(PRIOR_ARM, market.market_id), case_id(BASELINE_ARM, market.market_id))
    existing = tuple(item for item in ids if _has_case(store, item))
    if existing:
        return None, existing
    facts = facts_for(market, sol_price)
    facts["attribution"] = COINGECKO_ATTRIBUTION
    agent = AGENT_FOR["prediction"]
    hint = recall(Snapshot(seen_at=seen_at, facts=facts), decided_at, agent_id=agent)
    recalled = Recalled(
        trace_id=hint.trace_id,
        cutoff=hint.as_of,
        retrieved=hint.retrieved,
        max_known_at=hint.max_known_at,
    )
    instrument = Instrument(
        chain="solana",
        mint=market.market_id,
        symbol=market.title,
        market_id=market.market_id,
        venue="jupiter_predict",
    )
    snapshot = Snapshot(seen_at=seen_at, facts=facts)
    prior_action, prior_why = prediction_decide(facts["yes_price_usd"], hint.decision_hint)
    base_action, base_why = prediction_decide(facts["yes_price_usd"], None)
    prior_case = _case(
        ids[0],
        agent,
        PRIOR_ARM,
        prior_action,
        instrument,
        decided_at,
        snapshot,
        prior_why,
        recalled,
    )
    base_case = _case(
        ids[1],
        agent,
        BASELINE_ARM,
        base_action,
        instrument,
        decided_at,
        snapshot,
        base_why + " No Prior recall.",
        None,
    )
    return (prior_case, base_case), ()


def _record_spot(
    store: Store,
    spot: SpotMemecoin,
    *,
    seen_at: datetime,
    decided_at: datetime,
    sol_price: float | None,
    recall: Callable[..., Any],
) -> tuple[str, list[str]]:
    ids = (case_id(PRIOR_ARM, spot.mint), case_id(BASELINE_ARM, spot.mint))
    existing = tuple(item for item in ids if _has_case(store, item))
    if existing:
        return "already_recorded", []
    try:
        quote = spot.quote()
    except Exception as exc:
        return f"no_price: {exc}" if str(exc) else f"no_price: {type(exc).__name__}", []
    if quote.price_usd is None:
        return "no_price", []
    facts = _spot_facts(quote, sol_price)
    agent = AGENT_FOR["spot"]
    hint = recall(Snapshot(seen_at=seen_at, facts=facts), decided_at, agent_id=agent)
    recalled = Recalled(
        trace_id=hint.trace_id,
        cutoff=hint.as_of,
        retrieved=hint.retrieved,
        max_known_at=hint.max_known_at,
    )
    context = _context(spot.mint, facts, decided_at)
    prior_decision = checklist_decide(context, hint.rules)
    base_decision = checklist_decide(context, [])
    instrument = Instrument(chain=spot.chain, mint=spot.mint, symbol=spot.symbol)
    snapshot = Snapshot(seen_at=seen_at, facts=facts)
    prior_case = _case(
        ids[0],
        agent,
        PRIOR_ARM,
        "buy" if prior_decision.action == "accept" else "skip",
        instrument,
        decided_at,
        snapshot,
        prior_decision.reason or "Checklist accepted with Prior memory.",
        recalled,
    )
    base_case = _case(
        ids[1],
        agent,
        BASELINE_ARM,
        "buy" if base_decision.action == "accept" else "skip",
        instrument,
        decided_at,
        snapshot,
        (base_decision.reason or "Checklist accepted.") + " No Prior recall.",
        None,
    )
    written: list[str] = []
    for case in (prior_case, base_case):
        try:
            store.record_case(case)
        except PriorError as exc:
            if exc.type == "conflict":
                continue
            raise
        written.append(case.id)
    return "recorded", written


def _spot_facts(quote: Any, sol_price: float | None) -> dict[str, Any]:
    price = quote.price_usd
    liquidity = quote.liquidity_usd
    return {
        "price_usd": price,
        "price_usd_status": "present" if price is not None else "missing",
        "liquidity_usd": liquidity,
        "liquidity_usd_status": "present" if liquidity is not None else "missing",
        "dead": bool(quote.dead),
        "price_usd_meaning": "coingecko_onchain_spot_usd",
        "price_usd_source": quote.source,
        "sol_price_usd": sol_price,
        "sol_price_usd_status": "present" if sol_price is not None else "missing",
        "execution": "paper",
        "attribution": COINGECKO_ATTRIBUTION,
    }


def _context(mint: str, facts: dict[str, Any], decided_at: datetime) -> Context:
    return Context(
        mint=mint,
        synthetic=False,
        decision_time=decided_at,
        facts={
            key: Fact(value=value, as_of=decided_at)
            for key, value in facts.items()
            if not isinstance(value, (dict, list))
        },
    )


def _case(
    case_id: str,
    agent_id: str,
    arm: str,
    action: str,
    instrument: Instrument,
    decided_at: datetime,
    snapshot: Snapshot,
    reasoning: str,
    recalled: Recalled | None,
) -> Case:
    return Case(
        id=case_id,
        agent_id=agent_id,
        env="live",
        kind="prediction" if instrument.venue == "jupiter_predict" else "spot",
        action=action,
        arm=arm,
        instrument=instrument,
        decided_at=decided_at,
        snapshot=snapshot,
        reasoning=reasoning + " Paper decision, not a fill.",
        recalled=recalled,
        recorded_at=decided_at,
        known_at=decided_at,
        size=Size(quote_ccy=PAPER_QUOTE_CCY, quote_amount=PAPER_QUOTE_AMOUNT),
        synthetic=False,
    )


def _has_case(store: Store, item: str) -> bool:
    try:
        store.decision_record(item)
    except PriorError as exc:
        if exc.type == "not_found":
            return False
        raise
    return True


def _stamp(at: datetime) -> str:
    return as_utc(at).isoformat().replace("+00:00", "Z")


def _text(value: Any) -> str:
    if value is None:
        return "missing"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def run_tick(db_path: Path | None = None) -> TickResult:
    path = db_path or Path(os.environ.get(DB_ENV) or DEFAULT_DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(path)
    clock = lambda: datetime.now(timezone.utc)
    try:
        jupiter = JupiterClient(UrlTransport(), clock)
        spot_source = open_memecoin_source()
        spot = (
            SpotMemecoin(spot_source, chain="solana", mint=DEFAULT_MEMECOIN_MINT, symbol=DEFAULT_MEMECOIN_SYMBOL)
            if spot_source is not None
            else None
        )
        return tick(
            store,
            jupiter,
            now=clock(),
            sol=spot_from_env(UrlTransport(), clock),
            spot=spot,
            recall_at=recall_via(store),
        )
    finally:
        store.close()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    result = run_tick(args.db)
    print(json.dumps(result.as_dict(), sort_keys=True) if args.json else result.line())
    return 2 if result.window_closed else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.demo.loop",
        description="Run one live tick of the two-arm demo loop: record the pair, then run due check-backs.",
    )
    parser.add_argument(
        "--db",
        default=None,
        help=f"SQLite store to extend (default: {DEFAULT_DB})",
    )
    parser.add_argument("--json", action="store_true", help="print the tick as JSON")
    return parser


if __name__ == "__main__":
    sys.exit(main())
