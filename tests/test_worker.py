"""The worker pass and the heartbeat it leaves behind. Fixtures only, no network."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from prior.api.routes.common import Context
from prior.api.routes.health import get_health
from prior.core.errors import PriorError
from prior.core.time import format_utc
from prior.services.runner import RunResult
from prior.services.worker import (
    DISTILL_INTERVAL,
    Stages,
    coingecko_stage,
    distill_stage,
    run_once,
    watch,
)
from prior.store.sqlite import Store
from tests.prior_factory import AGENT, case, utc

T0 = utc(2026, 12, 4, 9, 0, 0)


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start
        self.slept: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now = self.now + timedelta(seconds=seconds)


class Counter:
    def __init__(self, result: RunResult | None = None) -> None:
        self.calls: list[datetime] = []
        self.result = result or RunResult(ran=3, settled=1, deferred=1, failed=1, skipped=2)

    def __call__(self, store: Store, now: datetime) -> RunResult:
        self.calls.append(now)
        return self.result


class Distiller:
    def __init__(self) -> None:
        self.calls: list[tuple[datetime, str]] = []

    def __call__(self, store: Store, now: datetime, agent_id: str) -> object:
        self.calls.append((now, agent_id))
        return object()


class WorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(str(Path(self.tmp.name) / "worker.db"))
        self.addCleanup(self.store.close)

    def test_a_pass_writes_the_counts_it_measured(self) -> None:
        counter = Counter()
        outcome = run_once(self.store, now=T0, stages=Stages(checkbacks=counter))
        self.assertEqual(len(counter.calls), 1)
        self.assertEqual(outcome.checkbacks, counter.result)
        beat = self.store.heartbeat()
        self.assertIsNotNone(beat)
        self.assertEqual(beat.last_checkback_at, T0)
        self.assertEqual(beat.due, 5)
        self.assertEqual(beat.deferred, 1)
        self.assertEqual(beat.failed, 1)
        self.assertIsNone(beat.last_distill_at)

    def test_health_reads_null_before_any_pass_and_the_beat_after(self) -> None:
        key, _secret = self.store.issue_key(
            name="reader", env="test", scopes=("read",), agent_id=AGENT, synthetic=False, now=T0
        )
        context = Context(store=self.store, key=key, body={}, query={}, started=0.0)
        before = json.loads(get_health(context).body)
        for field in ("last_checkback_at", "last_distill_at", "due", "deferred", "failed"):
            self.assertIsNone(before[field], field)

        run_once(self.store, now=T0, stages=Stages(checkbacks=Counter()))
        after = json.loads(get_health(context).body)
        self.assertEqual(after["last_checkback_at"], format_utc(T0))
        self.assertIsNone(after["last_distill_at"])
        self.assertEqual(after["due"], 5)

    def test_a_pass_without_checkbacks_keeps_the_last_time_it_did_measure(self) -> None:
        run_once(self.store, now=T0, stages=Stages(checkbacks=Counter()))
        later = T0 + timedelta(minutes=5)
        run_once(self.store, now=later, stages=Stages(distill=Distiller()))
        beat = self.store.heartbeat()
        self.assertEqual(beat.last_checkback_at, T0)
        self.assertEqual(beat.last_distill_at, later)
        self.assertEqual(beat.due, 5)
        self.assertEqual(beat.deferred, 1)

    def test_distillation_runs_once_per_agent_in_the_store(self) -> None:
        self.store.record_case(case("case_a", T0 - timedelta(hours=1)))
        distiller = Distiller()
        outcome = run_once(self.store, now=T0, stages=Stages(distill=distiller))
        self.assertEqual(outcome.distilled, (AGENT,))
        self.assertEqual(distiller.calls, [(T0, AGENT)])

    def test_the_real_distill_stage_proposes_and_writes_no_rule(self) -> None:
        self.store.record_case(case("case_a", T0 - timedelta(hours=1)))
        before = self.store.rule_versions(T0)
        result = run_once(self.store, now=T0, stages=Stages(distill=distill_stage()))
        self.assertEqual(result.distilled, (AGENT,))
        self.assertEqual(self.store.rule_versions(T0), before)

    def test_the_loop_distills_on_its_own_slower_clock(self) -> None:
        clock = Clock(T0)
        counter = Counter()
        distiller = Distiller()
        self.store.record_case(case("case_a", T0 - timedelta(hours=1)))
        ticks = watch(
            self.store,
            stages=Stages(checkbacks=counter, distill=distiller),
            interval=60,
            distill_interval=DISTILL_INTERVAL,
            clock=clock,
            sleep=clock.sleep,
            limit=4,
        )
        self.assertEqual(len(ticks), 4)
        self.assertEqual(len(counter.calls), 4)
        self.assertEqual([at for at, _ in distiller.calls], [T0])
        self.assertEqual(clock.slept, [60, 60, 60])
        beat = self.store.heartbeat()
        self.assertEqual(beat.last_checkback_at, T0 + timedelta(minutes=3))
        self.assertEqual(beat.last_distill_at, T0)


class StageTests(unittest.TestCase):
    def test_the_price_stage_will_not_start_without_a_key(self) -> None:
        with self.assertRaises(PriorError) as caught:
            coingecko_stage(environ={})
        self.assertEqual(caught.exception.field, "COINGECKO_API_KEY")

    def test_the_price_stage_will_not_guess_the_coingecko_tier(self) -> None:
        with self.assertRaises(PriorError) as caught:
            coingecko_stage(environ={"COINGECKO_API_KEY": "cg-fixture"})
        self.assertEqual(caught.exception.field, "COINGECKO_TIER")
        self.assertIn("pro", str(caught.exception))
        self.assertIn("demo", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
