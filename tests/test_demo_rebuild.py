"""The demo store: a deterministic rebuild at a path, and the fingerprint that proves it."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from prior import Prior, PriorError
from prior.store import Store

from tests.prior_factory import case, outcome, utc

from scripts.demo.rebuild import SIDECARS, RebuildError, fingerprint, rebuild
from scripts.demo.recorded import fixture_path, load


class RebuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.recorded = load(fixture_path())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prior-demo-")))

    def test_two_rebuilds_of_the_same_set_share_a_fingerprint(self):
        first = rebuild(self.recorded, self.root / "first.db")
        second = rebuild(self.recorded, self.root / "second.db")
        first_print = fingerprint(first, as_of=self.recorded.known_at)
        self.assertEqual(first_print, fingerprint(second, as_of=self.recorded.known_at))
        self.assertEqual(len(first_print), 64)

    def test_an_existing_store_is_refused_until_force_replaces_it(self):
        path = rebuild(self.recorded, self.root / "demo.db")
        expected = fingerprint(path, as_of=self.recorded.known_at)
        with self.assertRaises(RebuildError):
            rebuild(self.recorded, path)
        again = rebuild(self.recorded, path, force=True)
        self.assertEqual(fingerprint(again, as_of=self.recorded.known_at), expected)

    def test_a_store_holding_cases_the_fixture_lacks_is_refused_even_with_force(self):
        path = rebuild(self.recorded, self.root / "live.db")
        store = Store(path)
        try:
            store.record_case(case("case_with_live_only", utc(2026, 12, 4, 10, 2, 19)))
        finally:
            store.close()
        with self.assertRaises(RebuildError):
            rebuild(self.recorded, path, force=True)
        store = Store(path)
        try:
            held = {item.id for item in store.cases(utc(2026, 12, 5))}
        finally:
            store.close()
        self.assertIn("case_with_live_only", held)

    def test_a_store_holding_outcomes_is_refused_until_discard_replaces_it(self):
        path = rebuild(self.recorded, self.root / "live.db")
        store = Store(path)
        try:
            settled = self.recorded.case_ids[0]
            store.record_outcome(outcome(settled, utc(2026, 12, 4, 10, 2, 19)))
        finally:
            store.close()
        with self.assertRaises(RebuildError) as caught:
            rebuild(self.recorded, path, force=True)
        self.assertIn("1 outcome", str(caught.exception))
        rebuilt = rebuild(self.recorded, path, force=True, discard=True)
        store = Store(rebuilt)
        try:
            self.assertEqual(len(store.outcomes(utc(2026, 12, 5))), 0)
            self.assertEqual(
                sorted(item.id for item in store.cases(utc(2026, 12, 5))),
                sorted(self.recorded.case_ids),
            )
        finally:
            store.close()

    def test_a_rebuild_removes_the_sidecars_an_earlier_store_left(self):
        path = self.root / "demo.db"
        stalled = [Path(f"{path}{suffix}") for suffix in SIDECARS if suffix]
        for sidecar in stalled:
            sidecar.write_text("stale\n", encoding="utf-8")
        rebuilt = rebuild(self.recorded, path, force=True)
        leftovers = [sidecar.name for sidecar in stalled if sidecar.exists()]
        self.assertEqual(leftovers, [])
        self.assertEqual(fingerprint(rebuilt, as_of=self.recorded.known_at), fingerprint(path, as_of=self.recorded.known_at))

    def test_a_store_missing_one_case_fingerprints_differently(self):
        full = fingerprint(rebuild(self.recorded, self.root / "full.db"), as_of=self.recorded.known_at)
        partial_path = self.root / "partial.db"
        store = Store(partial_path)
        try:
            ordered = sorted(self.recorded.cases, key=lambda item: (item.decided_at, item.id))
            for case in ordered[1:]:
                store.record_case(case)
        finally:
            store.close()
        partial = fingerprint(partial_path, as_of=self.recorded.known_at)
        self.assertNotEqual(partial, full)

    def test_record_case_persists_the_execution_and_refuses_check_backs_handed_in(self):
        store = Store(self.root / "strip.db")
        try:
            case = self.recorded.arm_cases("ag_memecoin", "prior")[0]
            self.assertIsNotNone(case.execution)
            stored = store.record_case(case)
            held = {item.id: item for item in store.cases(self.recorded.known_at)}[case.id]
            self.assertEqual(len(store.case_checkbacks(case.id)), 4)
            handed_in = case.model_copy(
                update={"id": "case_prior_handed_in", "check_backs": store.case_checkbacks(case.id)}
            )
            with self.assertRaises(PriorError):
                store.record_case(handed_in)
        finally:
            store.close()
        self.assertEqual(
            {item.horizon for item in stored.check_backs}, {"1h", "6h", "24h", "7d"}
        )
        self.assertIsNone(stored.outcome)
        self.assertIsNotNone(held.execution)
        self.assertEqual(held.execution.status, "not_sent")
        self.assertIsNone(held.outcome)


class RebuiltStoreReadsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.recorded = load(fixture_path())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prior-demo-")))
        self.path = rebuild(self.recorded, self.root / "demo.db")

    def test_the_rebuilt_store_holds_the_recorded_cases_with_their_executions(self):
        prior = Prior.local(self.path)
        try:
            cases = prior.cases(self.recorded.known_at)
        finally:
            prior.close()
        self.assertEqual(sorted(case.id for case in cases), sorted(self.recorded.case_ids))
        held = {case.id: case for case in cases}
        for case in self.recorded.cases:
            execution = held[case.id].execution
            self.assertIsNotNone(execution)
            self.assertEqual(execution.status, "not_sent")
            self.assertEqual(execution.quote_price, case.execution.quote_price)
            self.assertIsNone(execution.fill_price)
            self.assertIsNone(execution.tx_sig)

    def test_each_rebuilt_case_carries_the_four_pending_check_backs(self):
        store = Store(self.path)
        try:
            for case_id in self.recorded.case_ids:
                held = store.case_checkbacks(case_id)
                self.assertEqual(len(held), 4)
                self.assertEqual({item.status for item in held}, {"pending"})
                self.assertEqual(
                    {item.horizon for item in held}, {"1h", "6h", "24h", "7d"}
                )
        finally:
            store.close()

    def test_the_rebuilt_store_holds_no_outcome(self):
        store = Store(self.path)
        try:
            self.assertEqual(store.outcomes(self.recorded.known_at), ())
        finally:
            store.close()
