"""Append-only store, time order, and lineage. Fixtures are synthetic."""

import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from prior import Prior
from prior.core.errors import PriorError
from tests.prior_factory import case, outcome, rule, utc

T0 = utc(2026, 11, 1, 12, 0, 0)


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.prior = Prior.local(Path(self.dir.name) / "prior.db")

    def tearDown(self) -> None:
        self.prior.close()
        self.dir.cleanup()

    def test_time_order_violation(self) -> None:
        seen_late = case("case_seen", T0).model_copy(
            update={"snapshot": case("case_seen", T0).snapshot.model_copy(update={"seen_at": T0 + timedelta(seconds=5)})}
        )
        with self.assertRaises(PriorError) as raised:
            self.prior.record(seen_late)
        self.assertEqual(raised.exception.type, "time_order_violation")
        self.assertEqual(raised.exception.field, "snapshot.seen_at")

        decided_late = case("case_decided", T0).model_copy(update={"recorded_at": T0 - timedelta(seconds=5)})
        with self.assertRaises(PriorError) as raised:
            self.prior.record(decided_late)
        self.assertEqual(raised.exception.type, "time_order_violation")
        self.assertEqual(raised.exception.field, "decided_at")

    def test_lineage_rejects_earlier_known_at(self) -> None:
        self.prior.record(case("case_src", T0 + timedelta(days=2)))
        early = case("case_child", T0 + timedelta(days=1)).model_copy(update={"inputs": ("case_src",)})
        with self.assertRaises(PriorError) as raised:
            self.prior.record(early)
        self.assertEqual(raised.exception.type, "lineage_violation")

        self.prior.record(case("case_ok", T0 + timedelta(days=1)))
        stolen = outcome("case_ok", T0 + timedelta(days=2)).model_copy(update={"known_at": T0})
        with self.assertRaises(PriorError) as raised:
            self.prior.record_outcome(stolen)
        self.assertEqual(raised.exception.type, "lineage_violation")

    def test_rule_cannot_predate_evidence_outcome(self) -> None:
        self.prior.record(case("case_ev", T0))
        self.prior.record_outcome(outcome("case_ev", T0 + timedelta(days=2)))
        with self.assertRaises(PriorError) as raised:
            self.prior.record_rule(rule("rv_early", T0 + timedelta(days=1), ("case_ev",)))
        self.assertEqual(raised.exception.type, "lineage_violation")

    def test_append_only_triggers(self) -> None:
        self.prior.record(case("case_lock", T0))
        self.prior.record_outcome(outcome("case_lock", T0 + timedelta(days=1)))
        self.prior.record_rule(rule("rv_lock", T0 + timedelta(days=1), ("case_lock",)))
        self.prior.close()
        conn = sqlite3.connect(Path(self.dir.name) / "prior.db")
        for sql in (
            "UPDATE cases SET known_at = known_at WHERE id = 'case_lock'",
            "DELETE FROM cases WHERE id = 'case_lock'",
            "INSERT OR REPLACE INTO cases (id, payload, decided_at, recorded_at, known_at) VALUES ('case_lock', '{}', 'x', 'x', 'x')",
            "UPDATE outcomes SET known_at = known_at WHERE case_id = 'case_lock'",
            "DELETE FROM outcomes WHERE case_id = 'case_lock'",
            "UPDATE rule_versions SET known_at = known_at WHERE id = 'rv_lock'",
            "DELETE FROM rule_versions WHERE id = 'rv_lock'",
        ):
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.IntegrityError) as raised:
                    conn.execute(sql)
                self.assertIn("append_only", str(raised.exception))
        conn.close()
        self.prior = Prior.local(Path(self.dir.name) / "prior.db")
        self.assertEqual(self.prior.cases(T0 + timedelta(days=3))[0].id, "case_lock")

    def test_change_is_a_new_outcome_version(self) -> None:
        self.prior.record(case("case_ver", T0))
        self.prior.record_outcome(outcome("case_ver", T0 + timedelta(days=1), label="loss"))
        self.prior.record_outcome(outcome("case_ver", T0 + timedelta(days=3), label="win", version=2))
        mid = T0 + timedelta(days=2)
        viewed = self.prior.cases(mid)[0].outcome
        self.assertEqual(viewed.label, "loss")
        later = self.prior.cases(T0 + timedelta(days=3))[0].outcome
        self.assertEqual(later.label, "win")
        self.assertEqual(later.version, 2)

    def test_future_outcome_is_pending_without_label(self) -> None:
        self.prior.record(case("case_pend", T0))
        self.prior.record_outcome(outcome("case_pend", T0 + timedelta(days=2), label="loss"))
        viewed = self.prior.cases(T0)[0]
        self.assertEqual(viewed.outcome.status, "pending")
        self.assertNotIn("label", viewed.outcome.model_dump())
        self.assertNotIn("loss", viewed.model_dump_json())
        self.assertEqual(self.prior.outcomes(T0), ())
        settled = self.prior.cases(T0 + timedelta(days=2))[0].outcome
        self.assertEqual(settled.label, "loss")

    def test_reads_are_the_visible_at_slice(self) -> None:
        self.prior.record(case("case_gate", T0))
        when = T0 + timedelta(hours=1)
        view = self.prior.visible_at(when)
        self.assertEqual(self.prior.cases(when), view.cases)
        self.assertEqual(self.prior.outcomes(when), view.outcomes)
        self.assertEqual(self.prior.rule_versions(when), view.rule_versions)
        self.assertEqual(self.prior.subjects(when), view.subjects)
