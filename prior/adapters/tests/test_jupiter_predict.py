"""Jupiter Predict adapter. Fixtures are recorded response shapes, not live calls."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from prior.core.models import Case, Outcome, RuleEffect, RuleVersion, Snapshot
from prior.core.time import parse_utc
from prior.store.sqlite import Store
from prior.adapters.jupiter_predict import (
    BASELINE_AGENT,
    RECALL_AGENT,
    WINDOW_END,
    backfill_returns,
    case_id_for,
    decide,
    facts_for,
    markets_from_events,
    outcome_for,
    paper_pnl_pct,
    skip_label,
    parse_market,
    run_cycle,
    select_markets,
    sol_price_from_coingecko,
)
from tests.prior_factory import case as fixture_case
from tests.prior_factory import utc

T0 = utc(2026, 12, 3, 22, 0, 0)
CLOSE = utc(2026, 12, 4, 18, 0, 0)


def _event(market: dict, event_id: str = "POLY-1") -> dict:
    return {
        "data": [
            {
                "eventId": event_id,
                "metadata": {"title": "ETH up or down"},
                "markets": [market],
            }
        ]
    }


def _market(**overrides: object) -> dict:
    payload = {
        "marketId": "POLY-1-0",
        "eventId": "POLY-1",
        "provider": "polymarket",
        "title": "Up",
        "status": "open",
        "result": None,
        "closeTime": int(CLOSE.timestamp()),
        "resolveAt": None,
        "pricing": {
            "buyYesPriceUsd": 720000,
            "buyNoPriceUsd": 300000,
            "sellYesPriceUsd": 700000,
            "sellNoPriceUsd": 280000,
            "volume": 10,
        },
        "rulesPrimary": "Resolves YES if the named source says up.",
    }
    payload.update(overrides)
    return payload


class MapTransport:
    def __init__(self, routes: dict[str, object]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def __call__(self, url: str) -> object:
        self.calls.append(url)
        if url not in self.routes:
            raise RuntimeError(f"upstream_unavailable: {url}")
        return self.routes[url]


class ParserTests(unittest.TestCase):
    def test_missing_price_stays_missing(self) -> None:
        market = parse_market(_market(pricing={}))
        self.assertIsNotNone(market)
        assert market is not None
        facts = facts_for(market, None)
        self.assertIsNone(facts["price_usd"])
        self.assertEqual(facts["price_usd_status"], "missing")
        self.assertIsNone(facts["sol_price_usd"])
        self.assertEqual(facts["sol_price_usd_status"], "missing")
        self.assertNotIn("sol_price_attribution", facts)
        action, _why = decide(facts["yes_price_usd"], None)
        self.assertEqual(action, "skip")

    def test_absent_market_is_not_invented(self) -> None:
        self.assertIsNone(parse_market({"title": "Up", "status": "open"}))
        self.assertEqual(markets_from_events({"data": []}), ())
        self.assertIsNone(sol_price_from_coingecko({}))

    def test_zero_price_is_present(self) -> None:
        market = parse_market(_market(pricing={"buyYesPriceUsd": 0, "buyNoPriceUsd": 0}))
        assert market is not None
        facts = facts_for(market, 70.48)
        self.assertEqual(facts["price_usd"], 0.0)
        self.assertEqual(facts["price_usd_status"], "present")
        self.assertEqual(facts["sol_price_usd"], 70.48)
        self.assertEqual(facts["sol_price_attribution"], "Data by Coingecko API")

    def test_selects_only_open_markets_inside_the_window(self) -> None:
        late = _market(marketId="POLY-late", closeTime=int(datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc).timestamp()))
        past = _market(marketId="POLY-past", closeTime=int(utc(2026, 12, 1, 0, 0, 0).timestamp()))
        closed = _market(marketId="POLY-closed", status="closed")
        events = {
            "data": [
                {"eventId": "e1", "markets": [_market()]},
                {"eventId": "e2", "markets": [late]},
                {"eventId": "e3", "markets": [past, closed]},
            ]
        }
        chosen = select_markets(markets_from_events(events), T0)
        self.assertEqual([market.market_id for market in chosen], ["POLY-1-0"])
        self.assertLessEqual(chosen[0].close_time, WINDOW_END)


class OutcomeTests(unittest.TestCase):
    def test_known_at_is_fetch_time_and_close_time_is_not_used(self) -> None:
        fetched = utc(2026, 12, 4, 19, 0, 0)
        market = parse_market(_market(status="closed", result="yes", resolveAt=None))
        assert market is not None
        outcome = outcome_for(market, "case_jpx_recall_POLY-1-0", fetched)
        assert outcome is not None
        self.assertEqual(outcome.known_at, fetched)
        self.assertEqual(outcome.settled_at, fetched)
        self.assertNotEqual(outcome.settled_at, market.close_time)
        self.assertEqual(outcome.label, "resolved_yes")
        self.assertIsNone(outcome.pnl_usd)

    def test_observed_resolve_at_is_event_time(self) -> None:
        fetched = utc(2026, 12, 4, 19, 0, 0)
        resolve = "2026-12-04T18:10:00.000Z"
        market = parse_market(_market(status="closed", result="no", resolveAt=resolve))
        assert market is not None
        outcome = outcome_for(market, "case_1", fetched)
        assert outcome is not None
        self.assertEqual(outcome.settled_at, parse_utc(resolve))
        self.assertEqual(outcome.known_at, fetched)
        self.assertEqual(outcome.label, "resolved_no")

    def test_future_resolve_at_is_not_used(self) -> None:
        fetched = utc(2026, 12, 4, 19, 0, 0)
        market = parse_market(_market(result="yes", resolveAt="2026-12-05T00:00:00Z"))
        assert market is not None
        outcome = outcome_for(market, "case_1", fetched)
        assert outcome is not None
        self.assertEqual(outcome.settled_at, fetched)
        self.assertEqual(outcome.known_at, fetched)

    def test_return_uses_stored_yes_price_and_leaves_size_missing(self) -> None:
        self.assertAlmostEqual(paper_pnl_pct("bet_yes", 0.72, "yes"), (1 - 0.72) / 0.72 * 100)
        self.assertEqual(paper_pnl_pct("bet_yes", 0.72, "no"), -100)
        self.assertAlmostEqual(paper_pnl_pct("bet_no", 0.2, "no"), (1 - 0.8) / 0.8 * 100)
        self.assertEqual(paper_pnl_pct("bet_no", 0.2, "yes"), -100)
        self.assertIsNone(paper_pnl_pct("skip", 0.72, "yes"))
        self.assertIsNone(paper_pnl_pct("bet_yes", 0, "yes"))
        self.assertIsNone(paper_pnl_pct("bet_yes", None, "yes"))
        self.assertEqual(skip_label(-12.0), "runner_missed")
        self.assertEqual(skip_label(12.0), "dump_avoided")
        self.assertIsNone(skip_label(0))
        self.assertIsNone(skip_label(None))

    def test_unresolved_and_cancelled_write_nothing(self) -> None:
        fetched = utc(2026, 12, 4, 19, 0, 0)
        open_market = parse_market(_market())
        cancelled = parse_market(_market(status="cancelled", result=None))
        assert open_market is not None and cancelled is not None
        self.assertIsNone(outcome_for(open_market, "case_1", fetched))
        self.assertIsNone(outcome_for(cancelled, "case_1", fetched))


class CycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.dir.name) / "prior.db")
        self.now = T0

    def tearDown(self) -> None:
        self.store.close()
        self.dir.cleanup()

    def _recall(self, store: Store, snapshot: Snapshot, as_of: datetime, *, agent_id: str):
        from prior import Prior

        return Prior(store).recall(snapshot, as_of, agent_id=agent_id)

    def test_two_arms_share_the_checklist(self) -> None:
        transport = MapTransport(
            {
                "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=crypto&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": _event(
                    _market()
                ),
                "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=sports&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": {
                    "data": []
                },
                "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=esports&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": {
                    "data": []
                },
                "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd": {"solana": {"usd": 70.48}},
            }
        )
        from prior.adapters.jupiter_predict import CoinGeckoSpot, JupiterClient

        summary = run_cycle(
            self.store,
            JupiterClient(transport, lambda: self.now),
            CoinGeckoSpot(transport),
            now=lambda: self.now,
            recall_at=self._recall,
        )
        self.assertEqual(summary["recorded_cases"], 2)
        self.assertEqual(summary["sol_price_usd"], 70.48)
        recall = self.store.decision_record(case_id_for("recall", "POLY-1-0"))
        baseline = self.store.decision_record(case_id_for("baseline", "POLY-1-0"))
        self.assertEqual(recall.action, "bet_yes")
        self.assertEqual(baseline.action, "bet_yes")
        self.assertIsNone(baseline.recalled)
        self.assertIsNotNone(recall.recalled)
        self.assertEqual(recall.snapshot.facts["price_usd"], 0.72)
        self.assertEqual(recall.snapshot.facts["sol_price_usd"], 70.48)
        self.assertFalse(recall.synthetic)
        self.assertEqual(recall.kind, "prediction")
        self.assertLessEqual(recall.snapshot.seen_at, recall.decided_at)

    def test_recall_skip_does_not_change_the_baseline(self) -> None:
        evidence = fixture_case("case_evidence", T0 - timedelta(days=2))
        self.store.record_case(evidence)
        self.store.record_outcome(
            Outcome(
                case_id=evidence.id,
                version=1,
                settled_at=T0 - timedelta(days=1),
                settled_by="manual",
                label="loss",
                known_at=T0 - timedelta(days=1),
                synthetic=True,
                inputs=(evidence.id,),
            )
        )
        self.store.record_rule(
            RuleVersion(
                id="rv_skip_yes",
                rule_id="rule_skip_yes",
                handle="R-jp",
                agent_id=RECALL_AGENT,
                condition={"all": [{"fact": "yes_price_usd", "op": ">=", "value": 0.65}]},
                effect=RuleEffect(type="skip"),
                text="Skip when the YES buy price is at or above 0.65.",
                evidence=(evidence.id,),
                valid_from=T0 - timedelta(hours=1),
                known_at=T0 - timedelta(hours=1),
                synthetic=True,
            )
        )
        transport = MapTransport(
            {
                "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=crypto&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": _event(
                    _market()
                ),
                "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=sports&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": {
                    "data": []
                },
                "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=esports&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": {
                    "data": []
                },
                "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd": {},
            }
        )
        from prior.adapters.jupiter_predict import CoinGeckoSpot, JupiterClient

        run_cycle(
            self.store,
            JupiterClient(transport, lambda: self.now),
            CoinGeckoSpot(transport),
            now=lambda: self.now,
            recall_at=self._recall,
        )
        recall = self.store.decision_record(case_id_for("recall", "POLY-1-0"))
        baseline = self.store.decision_record(case_id_for("baseline", "POLY-1-0"))
        self.assertEqual(recall.action, "skip")
        self.assertEqual(baseline.action, "bet_yes")
        self.assertEqual(recall.snapshot.facts["sol_price_usd_status"], "missing")
        self.assertIsNone(baseline.recalled)
        self.assertEqual(recall.agent_id, RECALL_AGENT)
        self.assertEqual(baseline.agent_id, BASELINE_AGENT)

    def test_second_cycle_does_not_duplicate_and_writes_outcome(self) -> None:
        open_payload = _event(_market())
        routes: dict[str, object] = {
            "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=crypto&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": open_payload,
            "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=sports&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": {
                "data": []
            },
            "https://api.jup.ag/prediction/v1/events?provider=polymarket&category=esports&includeMarkets=true&filter=live&sortBy=beginAt&sortDirection=desc&start=0&end=40": {
                "data": []
            },
            "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd": {"solana": {"usd": 70.0}},
            "https://api.jup.ag/prediction/v1/markets/POLY-1-0": _market(),
        }
        transport = MapTransport(routes)
        from prior.adapters.jupiter_predict import CoinGeckoSpot, JupiterClient

        first = run_cycle(
            self.store,
            JupiterClient(transport, lambda: self.now),
            CoinGeckoSpot(transport),
            now=lambda: self.now,
            recall_at=self._recall,
        )
        later = T0 + timedelta(days=1)
        transport.routes["https://api.jup.ag/prediction/v1/markets/POLY-1-0"] = _market(
            status="closed",
            result="yes",
            resolveAt="2026-12-04T18:10:00Z",
        )
        second = run_cycle(
            self.store,
            JupiterClient(transport, lambda: later),
            CoinGeckoSpot(transport),
            now=lambda: later,
            recall_at=self._recall,
        )
        self.assertEqual(first["recorded_cases"], 2)
        self.assertEqual(second["recorded_cases"], 0)
        self.assertEqual(second["outcomes_written"], 2)
        outcomes = self.store.outcomes(later)
        self.assertEqual(len(outcomes), 2)
        for outcome in outcomes:
            self.assertEqual(outcome.known_at, later)
            self.assertEqual(outcome.settled_at, parse_utc("2026-12-04T18:10:00Z"))
            self.assertEqual(outcome.label, "resolved_yes")
        self.assertEqual(len(self.store.cases(later)), 2)
        visible = self.store.outcomes(later)
        self.assertEqual(len(visible), 2)
        for item in visible:
            self.assertIsNotNone(item.pnl_pct)
            self.assertIsNone(item.pnl_usd)
            self.assertIsNotNone(item.attribution)
            self.assertIsNotNone(item.attribution.excess_return_pct)
            self.assertEqual(item.attribution.benchmark, "implied_probability")
            self.assertIsNone(item.attribution.intent_met)
            self.assertIsNone(item.attribution.execution_cost_pct)
