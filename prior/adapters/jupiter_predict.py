"""Jupiter Predict reader. Records paper Cases. Never signs, never invents a market."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from prior.core.errors import PriorError
from prior.core.models import Attribution, Case, Instrument, Outcome, OutcomePending, Recalled, Snapshot
from prior.core.time import as_utc, parse_utc
from prior.store.sqlite import Store

JUPITER_BASE = "https://api.jup.ag/prediction/v1"
COINGECKO_SPOT = "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd"
MICRO_USD = 1_000_000
USER_AGENT = "prior-jupiter-predict/0.1"
# End of Tuesday 8 Dec 2026 in Africa/Lagos (UTC+1).
WINDOW_END = datetime(2026, 12, 8, 23, 0, tzinfo=timezone.utc)
YES_BET_AT = 0.65
NO_BET_AT = 0.35
MAX_NEW_MARKETS = 8
RECALL_AGENT = "ag_jupiter_predict_recall"
BASELINE_AGENT = "ag_jupiter_predict_baseline"
DEFAULT_DB = Path.home() / ".capy/work/jupiter-predict/prior.db"
COINGECKO_ATTRIBUTION = "Data by Coingecko API"

Transport = Callable[[str], Any]
Clock = Callable[[], datetime]


@dataclass(frozen=True)
class Market:
    market_id: str
    event_id: str | None
    title: str
    event_title: str | None
    status: str | None
    result: str | None
    close_time: datetime | None
    resolve_at: datetime | None
    resolve_at_raw: Any
    buy_yes_micro: int | float | None
    buy_no_micro: int | float | None
    provider: str | None
    rules_primary: str | None
    raw_status_present: bool
    raw_result_present: bool


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    return None


def _micro_usd(value: int | float | None) -> float | None:
    if value is None:
        return None
    return value / MICRO_USD


def _close_time(value: Any) -> datetime | None:
    number = _number(value)
    if number is None:
        return None
    return datetime.fromtimestamp(number, timezone.utc)


def _resolve_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return parse_utc(value)
    except ValueError:
        return None


def parse_market(payload: Any, *, event_id: str | None = None, event_title: str | None = None) -> Market | None:
    if not isinstance(payload, dict):
        return None
    market_id = payload.get("marketId")
    title = payload.get("title")
    if not isinstance(market_id, str) or not market_id:
        return None
    if not isinstance(title, str) or not title:
        title = market_id
    pricing = payload.get("pricing")
    buy_yes = None
    buy_no = None
    if isinstance(pricing, dict):
        buy_yes = _number(pricing.get("buyYesPriceUsd"))
        buy_no = _number(pricing.get("buyNoPriceUsd"))
    parent = payload.get("eventId")
    if not isinstance(parent, str) or not parent:
        parent = event_id
    rules = payload.get("rulesPrimary")
    provider = payload.get("provider")
    status = payload.get("status")
    result = payload.get("result")
    return Market(
        market_id=market_id,
        event_id=parent if isinstance(parent, str) else None,
        title=title,
        event_title=event_title,
        status=status if isinstance(status, str) else None,
        result=result if isinstance(result, str) else None,
        close_time=_close_time(payload.get("closeTime")),
        resolve_at=_resolve_at(payload.get("resolveAt")),
        resolve_at_raw=payload.get("resolveAt"),
        buy_yes_micro=buy_yes,
        buy_no_micro=buy_no,
        provider=provider if isinstance(provider, str) else None,
        rules_primary=rules if isinstance(rules, str) else None,
        raw_status_present="status" in payload,
        raw_result_present="result" in payload,
    )


def markets_from_events(payload: Any) -> tuple[Market, ...]:
    if not isinstance(payload, dict):
        return ()
    events = payload.get("data")
    if not isinstance(events, list):
        return ()
    found: list[Market] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        event_id = event.get("eventId")
        meta = event.get("metadata")
        event_title = None
        if isinstance(meta, dict) and isinstance(meta.get("title"), str):
            event_title = meta["title"]
        markets = event.get("markets")
        if not isinstance(markets, list):
            continue
        for raw in markets:
            market = parse_market(
                raw,
                event_id=event_id if isinstance(event_id, str) else None,
                event_title=event_title,
            )
            if market is not None:
                found.append(market)
    return tuple(found)


def sol_price_from_coingecko(payload: Any) -> float | None:
    if not isinstance(payload, dict):
        return None
    solana = payload.get("solana")
    if not isinstance(solana, dict):
        return None
    price = _number(solana.get("usd"))
    if price is None:
        return None
    return float(price)


def decide(yes_price_usd: float | None, recall_hint: str | None) -> tuple[str, str]:
    """Same checklist for both arms. Recall can only add a skip."""
    if recall_hint == "skip":
        return "skip", "Prior recall matched a skip rule. Same checklist otherwise."
    if yes_price_usd is None:
        return "skip", "YES buy price is missing. Checklist does not invent a price."
    if yes_price_usd >= YES_BET_AT:
        return "bet_yes", f"YES buy price {yes_price_usd:.4f} is at or above {YES_BET_AT}."
    if yes_price_usd <= NO_BET_AT:
        return "bet_no", f"YES buy price {yes_price_usd:.4f} is at or below {NO_BET_AT}."
    return "skip", f"YES buy price {yes_price_usd:.4f} is inside {NO_BET_AT} to {YES_BET_AT}."


def facts_for(market: Market, sol_price_usd: float | None) -> dict[str, Any]:
    yes = _micro_usd(market.buy_yes_micro)
    no = _micro_usd(market.buy_no_micro)
    facts: dict[str, Any] = {
        "price_usd": yes,
        "price_usd_status": "present" if yes is not None else "missing",
        "yes_price_usd": yes,
        "no_price_usd": no,
        "no_price_usd_status": "present" if no is not None else "missing",
        "sol_price_usd": sol_price_usd,
        "sol_price_usd_status": "present" if sol_price_usd is not None else "missing",
        "price_usd_meaning": "jupiter_predict_yes_buy_usd",
        "execution": "paper",
        "market_status": market.status,
        "market_result": market.result,
    }
    if market.close_time is not None:
        facts["close_time"] = market.close_time.isoformat().replace("+00:00", "Z")
    if market.event_title:
        facts["event_title"] = market.event_title
    if market.provider:
        facts["provider"] = market.provider
    if market.rules_primary:
        facts["rules_primary"] = market.rules_primary
    if sol_price_usd is not None:
        facts["sol_price_source"] = "coingecko"
        facts["sol_price_attribution"] = COINGECKO_ATTRIBUTION
    return facts


def select_markets(markets: tuple[Market, ...], now: datetime, *, limit: int = MAX_NEW_MARKETS) -> tuple[Market, ...]:
    cutoff = as_utc(now)
    window = [
        market
        for market in markets
        if market.status == "open"
        and market.close_time is not None
        and cutoff < market.close_time <= WINDOW_END
    ]
    window.sort(key=lambda market: (market.close_time, market.market_id))
    chosen: list[Market] = []
    seen_events: set[str] = set()
    for market in window:
        event_key = market.event_id or market.market_id
        if event_key in seen_events:
            continue
        seen_events.add(event_key)
        chosen.append(market)
        if len(chosen) >= limit:
            break
    return tuple(chosen)


def paper_pnl_pct(action: str, yes_price_usd: float | None, result: str) -> float | None:
    """Return on a $1 paper contract. NO cost is 1 minus the stored YES price, not a second quote."""
    if action not in ("bet_yes", "bet_no"):
        return None
    if not isinstance(yes_price_usd, (int, float)) or isinstance(yes_price_usd, bool):
        return None
    if yes_price_usd <= 0 or yes_price_usd >= 1:
        return None
    if action == "bet_yes":
        payout = 1.0 if result == "yes" else 0.0
        cost = float(yes_price_usd)
    else:
        payout = 1.0 if result == "no" else 0.0
        cost = 1.0 - float(yes_price_usd)
    return (payout - cost) / cost * 100.0


def brier_score(yes_price_usd: float | None, result: str) -> float | None:
    if not isinstance(yes_price_usd, (int, float)) or isinstance(yes_price_usd, bool):
        return None
    if not 0 <= yes_price_usd <= 1:
        return None
    actual = 1.0 if result == "yes" else 0.0
    return (float(yes_price_usd) - actual) ** 2


def skip_label(excess: float | None) -> str | None:
    """Negative excess means the favored side won and the skip held nothing."""
    if excess is None or excess == 0:
        return None
    if excess < 0:
        return "runner_missed"
    return "dump_avoided"


def attribution_from_yes(case: Case, result: str) -> Attribution:
    """Uses the store branch's benchmark. The implied probability is the stored YES price."""
    from prior.services.benchmark import attribute

    yes = case.snapshot.facts.get("yes_price_usd")
    facts = dict(case.snapshot.facts)
    if isinstance(yes, (int, float)) and not isinstance(yes, bool):
        facts["implied_probability"] = float(yes)
    view = case.model_copy(update={"snapshot": case.snapshot.model_copy(update={"facts": facts})})
    return attribute(view, None, entry_price=None, exit_price=None, sol_exit=None, resolution=result)


def outcome_for(
    market: Market,
    case_id: str,
    fetched_at: datetime,
    *,
    action: str | None = None,
    yes_price_usd: float | None = None,
    version: int = 1,
) -> Outcome | None:
    if market.result not in ("yes", "no"):
        return None
    fetched = as_utc(fetched_at)
    if market.resolve_at is not None and market.resolve_at <= fetched:
        settled_at = market.resolve_at
    else:
        settled_at = fetched
    pnl_pct = None
    if action is not None and market.result in ("yes", "no"):
        pnl_pct = paper_pnl_pct(action, yes_price_usd, market.result)
    brier = brier_score(yes_price_usd, market.result) if market.result in ("yes", "no") else None
    return Outcome(
        case_id=case_id,
        version=version,
        settled_at=settled_at,
        settled_by="resolution",
        label="resolved_yes" if market.result == "yes" else "resolved_no",
        pnl_usd=None,
        pnl_pct=pnl_pct,
        brier=brier,
        known_at=fetched,
        status="settled",
        inputs=(),
        synthetic=False,
    )


def case_id_for(arm: str, market_id: str) -> str:
    return f"case_jpx_{arm}_{market_id}"


def _has_case(store: Store, case_id: str) -> bool:
    try:
        store.decision_record(case_id)
    except PriorError as exc:
        if exc.type == "not_found":
            return False
        raise
    return True


class UrlTransport:
    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout

    def __call__(self, url: str) -> Any:
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise RuntimeError(f"upstream_unavailable: {url}") from exc


class JupiterClient:
    def __init__(self, transport: Transport, now: Clock) -> None:
        self._transport = transport
        self._now = now

    def get(self, path: str, params: dict[str, str] | None = None) -> tuple[Any, datetime]:
        query = urllib.parse.urlencode(params or {})
        url = JUPITER_BASE + path + (("?" + query) if query else "")
        payload = self._transport(url)
        return payload, self._now()

    def list_events(self, *, provider: str, category: str) -> tuple[Any, datetime]:
        return self.get(
            "/events",
            {
                "provider": provider,
                "category": category,
                "includeMarkets": "true",
                "filter": "live",
                "sortBy": "beginAt",
                "sortDirection": "desc",
                "start": "0",
                "end": "40",
            },
        )

    def market(self, market_id: str) -> tuple[Any, datetime]:
        return self.get("/markets/" + urllib.parse.quote(market_id, safe=""))


class CoinGeckoSpot:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def sol_usd(self) -> float | None:
        payload = self._transport(COINGECKO_SPOT)
        return sol_price_from_coingecko(payload)


def _record_pair(
    store: Store,
    prior_record: Callable[[Case], Case],
    market: Market,
    seen_at: datetime,
    decided_at: datetime,
    sol_price_usd: float | None,
    recall_hint: str | None,
    recalled: Recalled | None,
) -> tuple[Case, Case]:
    facts = facts_for(market, sol_price_usd)
    yes = facts["yes_price_usd"]
    recall_action, recall_why = decide(yes if isinstance(yes, float) else None, recall_hint)
    base_action, base_why = decide(yes if isinstance(yes, float) else None, None)
    recorded_at = decided_at
    instrument = Instrument(
        chain="solana",
        mint=market.market_id,
        symbol=market.title,
        market_id=market.market_id,
        venue="jupiter_predict",
    )
    snapshot = Snapshot(seen_at=seen_at, facts=facts)
    recall_case = Case(
        id=case_id_for("recall", market.market_id),
        agent_id=RECALL_AGENT,
        env="test",
        kind="prediction",
        action=recall_action,
        instrument=instrument,
        decided_at=decided_at,
        snapshot=snapshot,
        reasoning=recall_why + " Paper decision, not a fill.",
        recalled=recalled,
        recorded_at=recorded_at,
        known_at=decided_at,
        inputs=(),
        synthetic=False,
    )
    baseline = Case(
        id=case_id_for("baseline", market.market_id),
        agent_id=BASELINE_AGENT,
        env="test",
        kind="prediction",
        action=base_action,
        instrument=instrument,
        decided_at=decided_at,
        snapshot=snapshot,
        reasoning=base_why + " No Prior recall. Paper decision, not a fill.",
        recalled=None,
        recorded_at=recorded_at,
        known_at=decided_at,
        inputs=(),
        synthetic=False,
    )
    stored_recall = prior_record(recall_case)
    stored_base = store.record_case(baseline)
    return stored_recall, stored_base


def run_cycle(
    store: Store,
    jupiter: JupiterClient,
    spot: CoinGeckoSpot,
    *,
    now: Clock,
    recall_at: Callable[..., Any],
) -> dict[str, Any]:
    errors: list[str] = []
    seen: list[Market] = []
    for category in ("crypto", "sports", "esports"):
        try:
            payload, _fetched = jupiter.list_events(provider="polymarket", category=category)
        except RuntimeError as exc:
            errors.append(str(exc))
            continue
        seen.extend(markets_from_events(payload))
    sol_price: float | None
    try:
        sol_price = spot.sol_usd()
    except RuntimeError as exc:
        errors.append(str(exc))
        sol_price = None
    decided_at = now()
    fetched_at = decided_at
    chosen = select_markets(tuple(seen), decided_at)
    recorded: list[str] = []
    for market in chosen:
        recall_id = case_id_for("recall", market.market_id)
        base_id = case_id_for("baseline", market.market_id)
        if _has_case(store, recall_id) or _has_case(store, base_id):
            continue
        snapshot = Snapshot(seen_at=fetched_at, facts=facts_for(market, sol_price))
        hint = recall_at(
            store,
            snapshot,
            decided_at,
            agent_id=RECALL_AGENT,
        )
        recalled = Recalled(
            trace_id=hint.trace_id,
            cutoff=hint.as_of,
            retrieved=hint.retrieved,
            max_known_at=hint.max_known_at,
        )
        _record_pair(
            store,
            store.record_case,
            market,
            fetched_at,
            decided_at,
            sol_price,
            hint.decision_hint,
            recalled,
        )
        recorded.append(market.market_id)
    outcomes = _pull_resolutions(store, jupiter, decided_at)
    returns = backfill_returns(store, decided_at)
    labels = label_skips(store, decided_at)
    closes = [market.close_time for market in seen if market.close_time is not None and market.close_time > decided_at]
    soonest = min(closes) if closes else None
    in_window = [
        market
        for market in seen
        if market.status == "open" and market.close_time is not None and decided_at < market.close_time <= WINDOW_END
    ]
    return {
        "fetched_at": fetched_at.isoformat().replace("+00:00", "Z"),
        "decided_at": decided_at.isoformat().replace("+00:00", "Z"),
        "markets_seen": len(seen),
        "markets_open_in_window": len(in_window),
        "soonest_close": None if soonest is None else soonest.isoformat().replace("+00:00", "Z"),
        "recorded_markets": recorded,
        "recorded_cases": len(recorded) * 2,
        "outcomes_written": outcomes,
        "return_versions_written": returns["return_versions_written"],
        "returns_missing_no_price": returns["returns_missing_no_price"],
        "excess_return_versions": returns["excess_return_versions"],
        "skip_labels_written": labels["skip_labels_written"],
        "skips_left_unlabeled": labels["skips_left_unlabeled"],
        "sol_price_usd": sol_price,
        "sol_price_usd_status": "present" if sol_price is not None else "missing",
        "sol_price_attribution": COINGECKO_ATTRIBUTION if sol_price is not None else None,
        "errors": errors,
        "window_end": WINDOW_END.isoformat().replace("+00:00", "Z"),
    }


def _pull_resolutions(store: Store, jupiter: JupiterClient, as_of: datetime) -> int:
    written = 0
    seen_markets: dict[str, tuple[Any, datetime]] = {}
    for case in store.cases(as_of):
        if case.instrument.venue != "jupiter_predict" or not case.instrument.market_id:
            continue
        if case.outcome is not None and not isinstance(case.outcome, OutcomePending):
            continue
        market_id = case.instrument.market_id
        if market_id not in seen_markets:
            try:
                seen_markets[market_id] = jupiter.market(market_id)
            except RuntimeError:
                continue
        payload, fetched_at = seen_markets[market_id]
        market = parse_market(payload)
        if market is None or market.market_id != market_id:
            continue
        if market.result not in ("yes", "no"):
            continue
        yes = case.snapshot.facts.get("yes_price_usd")
        yes_price = yes if isinstance(yes, (int, float)) and not isinstance(yes, bool) else None
        outcome = outcome_for(
            market,
            case.id,
            fetched_at,
            action=case.action,
            yes_price_usd=yes_price,
        )
        if outcome is None or market.result not in ("yes", "no"):
            continue
        attribution = attribution_from_yes(case, market.result)
        label = outcome.label
        if case.action == "skip":
            labeled = skip_label(attribution.excess_return_pct)
            if labeled is not None:
                label = labeled
        outcome = outcome.model_copy(
            update={
                "attribution": attribution,
                "label": label,
                "pnl_pct": None if case.action == "skip" else attribution.decision_return_pct,
                "brier": brier_score(yes_price, market.result),
            }
        )
        store.record_outcome(outcome)
        written += 1
    return written


def _next_outcome(case: Case, fetched: datetime) -> Outcome | None:
    if not isinstance(case.outcome, Outcome):
        return None
    if case.outcome.label not in ("resolved_yes", "resolved_no"):
        return None
    if case.outcome.attribution is not None and case.outcome.attribution.excess_return_pct is not None:
        return None
    result = "yes" if case.outcome.label == "resolved_yes" else "no"
    attribution = attribution_from_yes(case, result)
    if attribution.excess_return_pct is None:
        return None
    yes = case.snapshot.facts.get("yes_price_usd")
    yes_price = yes if isinstance(yes, (int, float)) and not isinstance(yes, bool) else None
    return Outcome(
        case_id=case.id,
        version=case.outcome.version + 1,
        settled_at=case.outcome.settled_at,
        settled_by="resolution",
        label=case.outcome.label,
        pnl_usd=None,
        pnl_pct=None if case.action == "skip" else attribution.decision_return_pct,
        brier=brier_score(yes_price, result),
        known_at=fetched,
        status="settled",
        attribution=attribution,
        inputs=(),
        synthetic=False,
    )


def label_skips(store: Store, now: datetime) -> dict[str, int]:
    """Append a skip label from the stored excess. Does not touch bets or version 1."""
    written = 0
    unlabeled = 0
    fetched = as_utc(now)
    for case in store.cases(fetched):
        if case.action != "skip" or case.instrument.venue != "jupiter_predict":
            continue
        if not isinstance(case.outcome, Outcome):
            continue
        if case.outcome.label in ("runner_missed", "dump_avoided"):
            continue
        excess = None if case.outcome.attribution is None else case.outcome.attribution.excess_return_pct
        label = skip_label(excess)
        if label is None:
            unlabeled += 1
            continue
        store.record_outcome(
            case.outcome.model_copy(
                update={
                    "version": case.outcome.version + 1,
                    "label": label,
                    "known_at": fetched,
                    "settled_by": "resolution",
                }
            )
        )
        written += 1
    return {"skip_labels_written": written, "skips_left_unlabeled": unlabeled}


def backfill_returns(store: Store, now: datetime) -> dict[str, int]:
    """Append a version that carries excess_return_pct. Never updates version 1."""
    written = 0
    missing = 0
    fetched = as_utc(now)
    for case in store.cases(fetched):
        if case.instrument.venue != "jupiter_predict" or not isinstance(case.outcome, Outcome):
            continue
        if case.outcome.label not in ("resolved_yes", "resolved_no"):
            continue
        if case.outcome.attribution is not None and case.outcome.attribution.excess_return_pct is not None:
            continue
        outcome = _next_outcome(case, fetched)
        if outcome is None:
            missing += 1
            continue
        store.record_outcome(outcome)
        written += 1
    return {
        "return_versions_written": written,
        "returns_missing_no_price": missing,
        "excess_return_versions": written,
    }


def _default_recall(store: Store, snapshot: Snapshot, as_of: datetime, *, agent_id: str) -> Any:
    from prior import Prior

    return Prior(store).recall(snapshot, as_of, agent_id=agent_id)


def live_cycle(db_path: Path | None = None) -> dict[str, Any]:
    path = db_path or Path(os.environ.get("PRIOR_JUPITER_DB", DEFAULT_DB))
    path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(path)
    clock = lambda: datetime.now(timezone.utc)
    transport = UrlTransport()
    try:
        summary = run_cycle(
            store,
            JupiterClient(transport, clock),
            CoinGeckoSpot(transport),
            now=clock,
            recall_at=_default_recall,
        )
    finally:
        store.close()
    summary["db_path"] = str(path)
    log = path.parent / "cycles.jsonl"
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(summary) + "\n")
    return summary


def main() -> None:
    print(json.dumps(live_cycle()))


if __name__ == "__main__":
    main()
