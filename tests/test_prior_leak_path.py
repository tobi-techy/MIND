"""The leak read's per-cutoff path, seeded one violation kind at a time.

Each test injects a leak the store itself cannot hold (its writes keep lineage), then
asserts the report names it at the exact cutoff that commits it.
"""

from __future__ import annotations

import dataclasses
import tempfile
import unittest
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from prior import Prior
from prior.core.models import RetrievedItem
from prior.core.time import VisibleAt
from prior.recall import recall as honest_recall
from prior.sdk.time import format_utc
from tests.prior_factory import case, outcome, rule, utc

START = utc(2026, 11, 1, 12, 0, 0)
FIRST = START + timedelta(days=1)
SECOND = START + timedelta(days=2)
THIRD = START + timedelta(days=3)
BEFORE_FIRST = format_utc(FIRST - timedelta(microseconds=1))


@contextmanager
def leaking(cases: tuple[Any, ...] = (), outcomes: tuple[Any, ...] = (), rules: tuple[Any, ...] = ()):
    """Make the point-in-time partition admit rows it should not, at every cutoff."""
    from prior.core import time as partition

    honest = partition.visible_at

    def leaky(rows: dict[str, tuple[Any, ...]], cutoff: Any) -> VisibleAt:
        view = honest(rows, cutoff)
        replaced: dict[str, Any] = {"as_of": view.as_of}
        if cases:
            replaced["cases"] = view.cases + cases
        if outcomes:
            replaced["outcomes"] = view.outcomes + outcomes
        if rules:
            replaced["rule_versions"] = view.rule_versions + rules
        return dataclasses.replace(view, **replaced)

    with mock.patch.object(partition, "visible_at", leaky):
        yield


class LeakPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.prior = Prior.local(Path(tempfile.mkdtemp()) / "prior.db")
        self.addCleanup(self.prior.close)
        self.prior.record(case("c1", FIRST, facts={"price_usd": 3}))
        self.prior.record(case("c2", SECOND, facts={"price_usd": 4}))
        self.prior.record(case("c3", THIRD, facts={"price_usd": 5}))
        self.prior.record_outcome(outcome("c1", FIRST + timedelta(hours=1), label="win"))
        self.prior.record_rule(rule("R-10", FIRST + timedelta(hours=2), ("c1",), valid_to=SECOND))

    def named(self, report: dict[str, Any]) -> list[tuple[str, str, str]]:
        return [(item["as_of"], item["kind"], item["object_id"]) for item in report["violations"]]

    def test_the_honest_store_passes_at_every_cutoff(self) -> None:
        report = self.prior.leak_test()
        self.assertEqual(report["violations"], [])
        self.assertTrue(report["passed"])
        self.assertEqual(report["cutoffs_checked"], 5)

    def test_a_case_that_leaks_into_a_cutoff_is_named_at_that_cutoff(self) -> None:
        future = case("c_future", THIRD + timedelta(days=1), facts={"price_usd": 9})
        with leaking(cases=(future,)):
            report = self.prior.leak_test()
        self.assertIn((BEFORE_FIRST, "case", "c_future"), self.named(report))
        self.assertFalse(report["passed"])

    def test_an_outcome_that_leaks_into_a_cutoff_is_named_at_that_cutoff(self) -> None:
        future = outcome("c2", THIRD + timedelta(days=1), label="loss")
        with leaking(outcomes=(future,)):
            report = self.prior.leak_test()
        self.assertIn((BEFORE_FIRST, "outcome", "c2"), self.named(report))

    def test_a_rule_that_leaks_into_a_cutoff_is_named_at_that_cutoff(self) -> None:
        future = rule("R-late", THIRD + timedelta(days=1), ("c1",))
        with leaking(rules=(future,)):
            report = self.prior.leak_test()
        self.assertIn((BEFORE_FIRST, "rule", "R-late"), self.named(report))

    def test_a_rule_whose_valid_to_has_passed_is_named_at_that_cutoff(self) -> None:
        expired = rule("R-expired", START, ("c1",), valid_to=START + timedelta(hours=1))
        with leaking(rules=(expired,)):
            report = self.prior.leak_test()
        self.assertIn((BEFORE_FIRST, "rule", "R-expired"), self.named(report))

    def test_recall_that_reaches_past_the_cutoff_is_named_at_that_cutoff(self) -> None:
        def leaky_recall(visible: Any, snapshot: Any, cutoff: Any, **kwargs: Any):
            result = honest_recall(visible, snapshot, cutoff, **kwargs)
            item = RetrievedItem(
                type="rule", id="R-future", known_at=cutoff + timedelta(hours=1), matched=True, score=None
            )
            return result.model_copy(update={"retrieved": result.retrieved + (item,)})

        with mock.patch("prior.recall.recall", leaky_recall):
            report = self.prior.leak_test()
        self.assertIn((BEFORE_FIRST, "recall", "R-future"), self.named(report))

    def test_a_store_read_that_ignores_its_cutoff_is_named_at_the_earliest_cutoff(self) -> None:
        from prior.store.sqlite import Store

        now = self.prior.visible_at(FIRST).as_of
        stale = Store.cases

        with mock.patch.object(Store, "cases", lambda spine, cutoff: stale(spine, now)):
            report = self.prior.leak_test()
        self.assertIn((BEFORE_FIRST, "cases", "-"), self.named(report))

    def test_a_snapshot_that_holds_a_future_row_is_named_at_now(self) -> None:
        from prior.store.sqlite import Store

        now = utc(2026, 12, 1, 12, 0, 0)
        future = case("c_future", now + timedelta(days=1), facts={"price_usd": 9})
        stale = Store.visible_at

        def leaking_load(spine: Any, cutoff: Any) -> Any:
            view = stale(spine, cutoff)
            return dataclasses.replace(view, cases=view.cases + (future,))

        with (
            mock.patch("prior.sdk.spine.utc_now", lambda: now),
            mock.patch.object(Store, "visible_at", leaking_load),
        ):
            report = self.prior.leak_test()
        self.assertIn((format_utc(now), "case", "c_future"), self.named(report))


if __name__ == "__main__":
    unittest.main()
