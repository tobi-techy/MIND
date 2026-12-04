"""Acceptance leak sweep. Every object is synthetic. No venue tokens."""

import random
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile

from prior import Prior
from prior.core.models import Snapshot
from prior.core.time import format_utc
from tests.prior_factory import AGENT, case, outcome, rule

START = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


class LeakTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.prior = Prior.local(Path(self.dir.name) / "prior.db")
        self.prior.record(case("case_evidence", START - timedelta(days=1)))
        for day in range(30):
            when = START + timedelta(days=day)
            self.prior.record(case(f"case_{day:02d}", when, facts={"top10_holders_pct": 70}))
            self.prior.record_outcome(outcome(f"case_{day:02d}", when + timedelta(days=1), label="loss"))
        for day, handle in ((9, "R-10"), (19, "R-20"), (27, "R-28")):
            when = START + timedelta(days=day)
            self.prior.record_rule(rule(f"rv_{handle}", when, ("case_evidence",), handle=handle))

    def tearDown(self) -> None:
        self.prior.close()
        self.dir.cleanup()

    def test_fifty_cutoffs_hide_the_future(self) -> None:
        rng = random.Random(0)
        end = datetime(2026, 12, 1, tzinfo=timezone.utc)
        span = (end - START).total_seconds()
        cutoffs = [START + timedelta(seconds=rng.random() * span) for _ in range(50)]
        cutoffs.extend([START, START + timedelta(days=14), end - timedelta(microseconds=1)])
        for cutoff in cutoffs:
            self._assert_closed(cutoff)

    def _assert_closed(self, cutoff: datetime) -> None:
        view = self.prior.visible_at(cutoff)
        self.assertEqual(self.prior.cases(cutoff), view.cases)
        self.assertEqual(self.prior.outcomes(cutoff), view.outcomes)
        self.assertEqual(self.prior.rule_versions(cutoff), view.rule_versions)
        for item in self.prior.cases(cutoff):
            self.assertLessEqual(item.decided_at, cutoff)
            self.assertLessEqual(item.known_at, cutoff)
            self.assertTrue(item.synthetic)
            self.assertEqual(item.instrument.mint, "fixture-mint")
            if item.outcome is None:
                continue
            if item.outcome.status == "pending":
                self.assertNotIn("label", item.outcome.model_dump())
                self.assertNotIn("loss", item.model_dump_json())
            else:
                self.assertLessEqual(item.outcome.known_at, cutoff)
                self.assertLessEqual(item.outcome.settled_at, cutoff)
        for item in self.prior.outcomes(cutoff):
            self.assertLessEqual(item.known_at, cutoff)
            self.assertLessEqual(item.settled_at, cutoff)
        for item in self.prior.rule_versions(cutoff):
            self.assertLessEqual(item.known_at, cutoff)
            self.assertLessEqual(item.valid_from, cutoff)
            self.assertTrue(item.valid_to is None or cutoff < item.valid_to)
        recalled = self.prior.recall(
            Snapshot(seen_at=cutoff, facts={"top10_holders_pct": 90}),
            cutoff,
            agent_id=AGENT,
        )
        self.assertTrue(all(item.known_at <= cutoff for item in recalled.retrieved))
        ceiling = format_utc(cutoff)
        for similar in recalled.similar_cases:
            self.assertIsNotNone(similar["known_at"])
            self.assertLessEqual(str(similar["known_at"]), ceiling)
        self.assertNotIn("loss", recalled.model_dump_json(exclude={"similar_cases"}))
