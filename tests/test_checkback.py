import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from prior.services.apply import record_checkbacks, retry_stored, run_stored, settle_stored
from prior.services.checkback import (
    DEFAULT_HORIZONS,
    MAX_RETRIES,
    RETRY_BACKOFF,
    CheckBackClosed,
    CheckBackNotDue,
    KnownAtBackdate,
    retry_checkback,
    run_checkback,
    schedule_checkbacks,
)
from prior.services.models import (
    CaseRecord,
    Execution,
    Instrument,
    Intent,
    Size,
    SkipThresholds,
    Snapshot,
)
from prior.services.settle import settle

T0 = datetime(2026, 12, 3, 8, 12, 4, tzinfo=timezone.utc)
MINT = "ED5nyyWEzpPPiWimP8vYm7sD7TD3LAt3Q3gRTWHzPJBY"


class Quote:
    def __init__(self, price, liquidity=Decimal("1000"), dead=False):
        self.price_usd = None if price is None else Decimal(price)
        self.liquidity_usd = None if liquidity is None else Decimal(liquidity)
        self.dead = dead
        self.source = "fake"


class Spot:
    def __init__(self, price=Decimal("1"), liquidity=Decimal("1000"), dead=False, fail=False):
        self.quote = Quote(price, liquidity, dead)
        self.fail = fail
        self.calls = 0

    def fetch_spot_price(self, *, chain, mint):
        self.calls += 1
        if self.fail:
            raise RuntimeError("upstream down")
        return self.quote


class Resolution:
    def __init__(self, resolved=False, outcome=None, resolved_at=None):
        self.resolved = resolved
        self.outcome = outcome
        self.resolved_at = resolved_at
        self.source = "fake-resolution"
        self.calls = 0

    def fetch_resolution(self, *, market_id):
        self.calls += 1
        return self


class Close:
    def __init__(self, closed=False, price=None, reason="close", funding=None, closed_at=None):
        self.closed = closed
        self.price_usd = None if price is None else Decimal(price)
        self.reason = reason
        self.funding_paid_usd = None if funding is None else Decimal(funding)
        self.closed_at = closed_at
        self.source = "fake-close"
        self.calls = 0

    def fetch_close(self, *, market_id):
        self.calls += 1
        return self


class FakeStore:
    def __init__(self):
        self.cases = {}
        self.checkbacks = {}
        self.outcomes = []
        self.saves = 0
        self.appends = 0

    def get_case(self, case_id):
        return self.cases[case_id]

    def get_checkback(self, checkback_id):
        return self.checkbacks[checkback_id]

    def list_checkbacks(self, case_id):
        return [cb for cb in self.checkbacks.values() if cb.case_id == case_id]

    def save_checkbacks(self, checkbacks):
        self.saves += 1
        for checkback in checkbacks:
            self.checkbacks[checkback.id] = checkback

    def latest_outcome(self, case_id):
        found = [item for item in self.outcomes if item.case_id == case_id]
        return found[-1] if found else None

    def append_outcome(self, outcome):
        self.appends += 1
        self.outcomes.append(outcome)


def case(action="buy", kind="spot", execution=True, price="1", market_id=None):
    filled = None
    if execution and action != "skip":
        filled = Execution(
            status="filled",
            fill_price=Decimal(price),
            quote_price=Decimal(price),
            filled_pct=Decimal(100),
            fees_usd=Decimal("0"),
        )
    return CaseRecord(
        id="case_skip" if action == "skip" else "case_1",
        agent_id="ag_test",
        kind=kind,
        action=action,
        instrument=Instrument(chain="solana", mint=MINT, market_id=market_id, venue="jupiter"),
        decided_at=T0,
        snapshot=Snapshot(seen_at=T0, facts={"price_usd": Decimal(price)}),
        size=Size(quote_amount=Decimal("50")),
        recorded_at=T0,
        execution=filled,
    )


class ScheduleTests(unittest.TestCase):
    def test_skip_gets_the_same_checkbacks_as_a_buy(self) -> None:
        skipped = schedule_checkbacks(case("skip", execution=False))
        bought = schedule_checkbacks(case("buy"))
        self.assertEqual([cb.horizon for cb in skipped], list(DEFAULT_HORIZONS["spot"]))
        self.assertEqual([cb.horizon for cb in skipped], [cb.horizon for cb in bought])
        self.assertTrue(all(cb.status == "pending" and cb.known_at is None for cb in skipped))
        self.assertIsNone(case("skip", execution=False).execution)

    def test_due_at_is_decided_at_plus_horizon_not_a_read_time(self) -> None:
        created = {cb.horizon: cb for cb in schedule_checkbacks(case("skip", execution=False))}
        self.assertEqual(created["1h"].due_at, T0 + timedelta(hours=1))
        self.assertEqual(created["6h"].due_at, T0 + timedelta(hours=6))
        self.assertEqual(created["24h"].due_at, T0 + timedelta(hours=24))
        self.assertEqual(created["7d"].due_at, T0 + timedelta(days=7))

    def test_perp_and_prediction_horizons(self) -> None:
        perp = schedule_checkbacks(case("open_long", kind="perp", market_id="mkt"))
        self.assertEqual([cb.horizon for cb in perp], ["1h", "6h", "24h", "close"])
        prediction = schedule_checkbacks(case("bet_yes", kind="prediction", market_id="pred"))
        self.assertEqual([cb.horizon for cb in prediction], ["resolution"])
        self.assertEqual(prediction[0].max_due_at, T0 + timedelta(days=30))

    def test_record_saves_skip_checkbacks_through_the_port(self) -> None:
        store = FakeStore()
        skipped = case("skip", execution=False)
        store.cases[skipped.id] = skipped
        saved = record_checkbacks(store, skipped)
        self.assertEqual(store.saves, 1)
        self.assertEqual(len(store.list_checkbacks(skipped.id)), 4)
        self.assertEqual(saved[0].id, store.get_checkback(saved[0].id).id)


class ReadTests(unittest.TestCase):
    def test_late_read_stamps_known_at_with_the_clock_not_due_at(self) -> None:
        checkback = schedule_checkbacks(case("buy"))[0]
        spot = Spot(Decimal("0.9"))
        late = checkback.due_at + timedelta(hours=2)
        done = run_checkback(checkback, case("buy"), now=late, spot=spot)
        self.assertEqual(done.known_at, late)
        self.assertNotEqual(done.known_at, done.due_at)
        self.assertEqual(done.price_usd, Decimal("0.9"))
        self.assertEqual(done.status, "settled")
        self.assertEqual(checkback.known_at, None)

    def test_not_due_does_not_read(self) -> None:
        checkback = schedule_checkbacks(case("buy"))[0]
        spot = Spot()
        with self.assertRaises(CheckBackNotDue):
            run_checkback(checkback, case("buy"), now=checkback.due_at - timedelta(seconds=1), spot=spot)
        self.assertEqual(spot.calls, 0)

    def test_retried_read_does_not_backdate_known_at(self) -> None:
        checkback = schedule_checkbacks(case("buy"))[0]
        spot = Spot(fail=True)
        first = run_checkback(checkback, case("buy"), now=checkback.due_at + timedelta(minutes=5), spot=spot)
        earlier = first.known_at - timedelta(seconds=1)
        with self.assertRaises(KnownAtBackdate):
            retry_checkback(first, case("buy"), now=earlier, spot=spot)
        self.assertEqual(first.known_at, checkback.due_at + timedelta(minutes=5))
        self.assertIsNone(checkback.known_at)
        self.assertEqual(spot.calls, 1)

    def test_successful_retry_moves_known_at_later(self) -> None:
        checkback = schedule_checkbacks(case("buy"))[0]
        failing = Spot(fail=True)
        failed = run_checkback(checkback, case("buy"), now=checkback.due_at + timedelta(minutes=5), spot=failing)
        later = failed.known_at + timedelta(minutes=10)
        recovered = Spot(Decimal("1.2"))
        done = retry_checkback(failed, case("buy"), now=later, spot=recovered)
        self.assertGreater(done.known_at, failed.known_at)
        self.assertEqual(done.known_at, later)
        self.assertNotEqual(done.known_at, done.due_at)
        self.assertEqual(done.status, "settled")
        self.assertEqual(failed.status, "pending")

    def test_three_retries_then_failed(self) -> None:
        checkback = schedule_checkbacks(case("buy"))[0]
        spot = Spot(fail=True)
        now = checkback.due_at
        current = run_checkback(checkback, case("buy"), now=now, spot=spot)
        self.assertEqual(current.status, "pending")
        self.assertEqual(current.next_retry_at, now + RETRY_BACKOFF[0])
        for retry in range(MAX_RETRIES - 1):
            now = current.next_retry_at
            current = run_checkback(current, case("buy"), now=now, spot=spot)
            self.assertEqual(current.status, "pending")
            self.assertEqual(current.next_retry_at, now + RETRY_BACKOFF[retry + 1])
        now = current.next_retry_at
        current = run_checkback(current, case("buy"), now=now, spot=spot)
        self.assertEqual(current.status, "failed")
        self.assertEqual(current.retries, MAX_RETRIES)
        self.assertIsNone(current.next_retry_at)
        self.assertEqual(spot.calls, 1 + MAX_RETRIES)

    def test_dead_pool_is_a_zero_price_not_a_guess(self) -> None:
        checkback = next(cb for cb in schedule_checkbacks(case("buy")) if cb.horizon == "24h")
        spot = Spot(Decimal("1.5"), liquidity=Decimal("0"), dead=True)
        done = run_checkback(checkback, case("buy"), now=checkback.due_at, spot=spot)
        self.assertEqual(done.price_usd, Decimal(0))
        self.assertEqual(done.known_at, checkback.due_at)

    def test_missing_price_does_not_invent_one(self) -> None:
        checkback = schedule_checkbacks(case("buy"))[0]
        spot = Spot(None, liquidity=None, dead=False)
        done = run_checkback(checkback, case("buy"), now=checkback.due_at, spot=spot)
        self.assertIsNone(done.price_usd)
        self.assertEqual(done.status, "pending")
        self.assertEqual(done.error, "missing_price")

    def test_resolution_and_close_use_their_sources(self) -> None:
        predicted = schedule_checkbacks(case("bet_yes", kind="prediction", market_id="pred"))[0]
        unresolved = Resolution(resolved=False)
        still = run_checkback(
            predicted,
            case("bet_yes", kind="prediction", market_id="pred"),
            now=T0,
            resolution=unresolved,
        )
        self.assertEqual(still.status, "pending")
        self.assertEqual(still.known_at, T0)
        resolved_at = T0 + timedelta(days=2)
        resolved = Resolution(resolved=True, outcome="yes", resolved_at=resolved_at)
        done = run_checkback(still, case("bet_yes", kind="prediction", market_id="pred"), now=resolved_at + timedelta(minutes=3), resolution=resolved)
        self.assertEqual(done.resolution, "yes")
        self.assertEqual(done.known_at, resolved_at + timedelta(minutes=3))
        self.assertEqual(done.event_at, resolved_at)
        self.assertIsNone(done.price_usd)

        opened = next(cb for cb in schedule_checkbacks(case("open_long", kind="perp", market_id="mkt")) if cb.horizon == "close")
        closed_at = T0 + timedelta(hours=5)
        closer = Close(closed=True, price="1.4", reason="liquidation", funding="0.25", closed_at=closed_at)
        closed = run_checkback(opened, case("open_long", kind="perp", market_id="mkt"), now=closed_at + timedelta(minutes=1), close=closer)
        self.assertEqual(closed.close_reason, "liquidation")
        self.assertEqual(closed.funding_paid_usd, Decimal("0.25"))
        self.assertEqual(closed.price_usd, Decimal("1.4"))
        self.assertEqual(closed.known_at, closed_at + timedelta(minutes=1))


class SettleTests(unittest.TestCase):
    def _path(self, action, prices, kind="spot", execution=True):
        recorded = case(action, kind=kind, execution=execution, price="1", market_id="mkt" if kind != "spot" else None)
        created = schedule_checkbacks(recorded)
        spot = Spot()
        done = []
        for checkback in created:
            if checkback.horizon not in prices:
                done.append(checkback)
                continue
            spot.quote = Quote(prices[checkback.horizon])
            read_at = checkback.due_at + timedelta(minutes=4)
            done.append(run_checkback(checkback, recorded, now=read_at, spot=spot))
        return recorded, done

    def test_skip_dump_avoided_and_runner_missed_use_spec_defaults(self) -> None:
        dumped, reads = self._path("skip", {"24h": "0.49"}, execution=False)
        outcome = settle(dumped, reads)
        self.assertEqual(outcome.label, "dump_avoided")
        self.assertEqual(outcome.pnl_usd, Decimal(0))
        self.assertEqual(outcome.counterfactual_pnl_usd, Decimal("50") * (Decimal("0.49") - 1))
        self.assertEqual(outcome.settled_by, "checkback:24h")
        self.assertEqual(outcome.known_at, reads[2].known_at)
        self.assertEqual(outcome.settled_at, reads[2].due_at)
        self.assertGreater(outcome.known_at, outcome.settled_at)

        ran, reads = self._path("skip", {"24h": "2.01"}, execution=False)
        self.assertEqual(settle(ran, reads).label, "runner_missed")

        flat, reads = self._path("skip", {"24h": "1.1"}, execution=False)
        self.assertEqual(settle(flat, reads).label, "flat")

    def test_thresholds_are_strict_and_configurable(self) -> None:
        exact_dump, reads = self._path("skip", {"24h": "0.5"}, execution=False)
        self.assertEqual(settle(exact_dump, reads).label, "flat")
        exact_run, reads = self._path("skip", {"24h": "2"}, execution=False)
        self.assertEqual(settle(exact_run, reads).label, "flat")
        tight, reads = self._path("skip", {"24h": "0.79"}, execution=False)
        labeled = settle(tight, reads, thresholds=SkipThresholds(dump_drop=Decimal("0.20")))
        self.assertEqual(labeled.label, "dump_avoided")

    def test_enriching_horizon_does_not_label(self) -> None:
        recorded, reads = self._path("skip", {"1h": "0.1"}, execution=False)
        outcome = settle(recorded, reads)
        self.assertEqual(outcome.status, "partially_settled")
        self.assertIsNone(outcome.label)
        self.assertEqual(outcome.price_path, {"1h": Decimal("0.1")})
        self.assertEqual(outcome.version, 1)

    def test_settlement_appends_a_version_and_does_not_update(self) -> None:
        recorded, reads = self._path("buy", {"1h": "1.1", "24h": "1.2"})
        hour = [cb for cb in reads if cb.horizon == "1h" or cb.status != "settled"]
        first = settle(recorded, hour)
        second = settle(recorded, reads, previous=first)
        self.assertEqual(first.version, 1)
        self.assertEqual(first.status, "partially_settled")
        self.assertEqual(second.version, 2)
        self.assertEqual(second.label, "win")
        self.assertEqual(second.status, "settled")
        self.assertEqual(first.model_dump(), settle(recorded, hour).model_dump())
        self.assertEqual(second.price_path["1h"], Decimal("1.1"))
        self.assertEqual(second.price_path["24h"], Decimal("1.2"))
        self.assertNotEqual(second.known_at, second.settled_at)

    def test_buy_loss_and_execution_cost(self) -> None:
        recorded = case("buy", price="1.01")
        recorded = recorded.model_copy(
            update={
                "execution": Execution(
                    status="filled",
                    fill_price=Decimal("1.01"),
                    quote_price=Decimal("1.00"),
                    filled_pct=Decimal("50"),
                    fees_usd=Decimal("0.10"),
                ),
                "intent": Intent(horizon="24h", target_pct=Decimal("40"), stop_pct=Decimal("-20")),
            }
        )
        created = {cb.horizon: cb for cb in schedule_checkbacks(recorded)}
        spot = Spot(Decimal("0.80"))
        read_at = created["24h"].due_at + timedelta(seconds=9)
        done = run_checkback(created["24h"], recorded, now=read_at, spot=spot)
        outcome = settle(
            recorded,
            [done],
            benchmark="SOL",
            benchmark_return_pct=Decimal("-3.1"),
        )
        self.assertEqual(outcome.label, "loss")
        self.assertEqual(outcome.known_at, read_at)
        self.assertEqual(outcome.settled_at, created["24h"].due_at)
        self.assertEqual(outcome.attribution.luck_flag, "unclear")
        self.assertIsNone(outcome.attribution.decision_quality)
        self.assertEqual(outcome.attribution.benchmark, "SOL")
        self.assertEqual(
            outcome.attribution.execution_cost_pct,
            (Decimal("1.01") - Decimal("1.00")) / Decimal("1.00") * 100 + Decimal("0.10") / Decimal("50") * 100,
        )
        self.assertEqual(outcome.attribution.intent_met, False)
        self.assertLess(outcome.pnl_usd, 0)

    def test_prediction_and_liquidation_settle_from_their_event_time(self) -> None:
        predicted = case("bet_yes", kind="prediction", market_id="pred", price="1")
        predicted = predicted.model_copy(update={"size": Size(quote_amount=Decimal("50"), probability=Decimal("0.7"))})
        created = schedule_checkbacks(predicted)[0]
        resolved_at = T0 + timedelta(days=2)
        read_at = resolved_at + timedelta(minutes=3)
        done = run_checkback(
            created,
            predicted,
            now=read_at,
            resolution=Resolution(resolved=True, outcome="no", resolved_at=resolved_at),
        )
        outcome = settle(predicted, [done])
        self.assertEqual(outcome.label, "resolved_no")
        self.assertEqual(outcome.settled_by, "resolution")
        self.assertEqual(outcome.settled_at, resolved_at)
        self.assertEqual(outcome.known_at, read_at)
        self.assertEqual(outcome.brier, (Decimal("0.7") - Decimal(0)) ** 2)

        opened = case("open_long", kind="perp", market_id="mkt", price="1")
        close_cb = next(cb for cb in schedule_checkbacks(opened) if cb.horizon == "close")
        closed_at = T0 + timedelta(hours=5)
        closed = run_checkback(
            close_cb,
            opened,
            now=closed_at + timedelta(minutes=1),
            close=Close(closed=True, price="1.4", reason="liquidation", funding="0.25", closed_at=closed_at),
        )
        settled = settle(opened, [closed])
        self.assertEqual(settled.settled_by, "liquidation")
        self.assertEqual(settled.funding_paid_usd, Decimal("0.25"))
        self.assertEqual(settled.settled_at, closed_at)
        self.assertEqual(settled.known_at, closed_at + timedelta(minutes=1))
        self.assertEqual(settled.label, "win")

    def test_stored_settlement_appends_and_keeps_the_previous_version(self) -> None:
        store = FakeStore()
        recorded = case("skip", execution=False)
        store.cases[recorded.id] = recorded
        record_checkbacks(store, recorded)
        day = next(cb for cb in store.list_checkbacks(recorded.id) if cb.horizon == "24h")
        spot = Spot(Decimal("0.2"), dead=False)
        run_stored(store, recorded.id, now=day.due_at + timedelta(minutes=1), spot=spot)
        first = settle_stored(store, recorded.id)
        self.assertEqual(first.label, "dump_avoided")
        self.assertEqual(store.appends, 1)
        again = settle_stored(store, recorded.id)
        self.assertEqual(again.version, 2)
        self.assertIs(store.outcomes[0], first)
        self.assertEqual(first.version, 1)
        self.assertEqual(len(store.outcomes), 2)

    def test_stored_retry_refuses_an_earlier_clock(self) -> None:
        store = FakeStore()
        recorded = case("buy")
        store.cases[recorded.id] = recorded
        record_checkbacks(store, recorded)
        hour = next(cb for cb in store.list_checkbacks(recorded.id) if cb.horizon == "1h")
        failing = Spot(fail=True)
        run_stored(store, recorded.id, now=hour.due_at + timedelta(minutes=3), spot=failing)
        saved = store.get_checkback(hour.id)
        with self.assertRaises(KnownAtBackdate):
            retry_stored(store, hour.id, now=saved.known_at - timedelta(seconds=1), spot=failing)
        self.assertIs(store.get_checkback(hour.id), saved)
        self.assertEqual(failing.calls, 1)
        with self.assertRaises(CheckBackClosed):
            retry_checkback(saved.model_copy(update={"status": "settled"}), recorded, now=saved.known_at, spot=Spot())


if __name__ == "__main__":
    unittest.main()
