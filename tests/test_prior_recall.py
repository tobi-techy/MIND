"""Condition recall. A missing fact is not matched. Fixtures are synthetic."""

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from prior import Prior
from prior.core.errors import PriorError
from prior.core.models import RuleEffect, Snapshot
from tests.prior_factory import AGENT, case, rule, utc

T0 = utc(2026, 11, 10, 12, 0, 0)


class RecallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.prior = Prior.local(Path(self.dir.name) / "prior.db")
        self.prior.record(case("case_ev", T0 - timedelta(days=1)))
        self.prior.record_rule(rule("rv_skip", T0 - timedelta(hours=1), ("case_ev",)))

    def tearDown(self) -> None:
        self.prior.close()
        self.dir.cleanup()

    def test_missing_fact_is_not_matched(self) -> None:
        result = self.prior.recall(Snapshot(seen_at=T0, facts={}), T0, agent_id=AGENT)
        self.assertEqual(result.decision_hint, "proceed")
        self.assertEqual(result.similar_cases, ())
        self.assertEqual(result.retrieved[0].matched, False)
        self.assertFalse(result.rules[0]["matched"])

    def test_missing_fact_inside_not_does_not_match(self) -> None:
        self.prior.record_rule(
            rule("rv_not", T0 - timedelta(minutes=30), ("case_ev",), handle="R-2").model_copy(
                update={"condition": {"not": {"fact": "dev_sold", "op": "==", "value": True}}}
            )
        )
        result = self.prior.recall(Snapshot(seen_at=T0, facts={}), T0, agent_id=AGENT)
        not_rule = next(item for item in result.retrieved if item.id == "rv_not")
        self.assertFalse(not_rule.matched)

    def test_skip_hint_when_rule_matches(self) -> None:
        result = self.prior.recall(
            Snapshot(seen_at=T0, facts={"top10_holders_pct": 71}),
            T0,
            agent_id=AGENT,
        )
        self.assertEqual(result.decision_hint, "skip")
        self.assertTrue(result.retrieved[0].matched)

    def test_ops_and_type_mismatch_do_not_raise(self) -> None:
        self.prior.record_rule(
            rule("rv_in", T0 - timedelta(minutes=20), ("case_ev",), handle="R-3", op="in", value=1).model_copy(
                update={"condition": {"any": [{"fact": "symbol", "op": "in", "value": ["FIXTURE", "OTHER"]}]}}
            )
        )
        result = self.prior.recall(
            Snapshot(seen_at=T0, facts={"symbol": "FIXTURE", "top10_holders_pct": "nope"}),
            T0,
            agent_id=AGENT,
        )
        by_id = {item.id: item.matched for item in result.retrieved}
        self.assertFalse(by_id["rv_skip"])
        self.assertTrue(by_id["rv_in"])

    def test_fact_known_later_is_missing(self) -> None:
        later = (T0 + timedelta(days=1)).isoformat().replace("+00:00", "Z")
        result = self.prior.recall(
            Snapshot(
                seen_at=T0,
                facts={"top10_holders_pct": {"value": 90, "known_at": later}},
            ),
            T0,
            agent_id=AGENT,
        )
        self.assertFalse(result.retrieved[0].matched)
        self.assertEqual(result.decision_hint, "proceed")

    def test_playbook_does_not_skip(self) -> None:
        self.prior.record_rule(
            rule("rv_pb", T0 - timedelta(minutes=10), ("case_ev",), effect="prefer", handle="P-1").model_copy(
                update={"kind": "playbook", "effect": RuleEffect(type="prefer")}
            )
        )
        result = self.prior.recall(
            Snapshot(seen_at=T0, facts={"top10_holders_pct": 10}),
            T0,
            agent_id=AGENT,
        )
        self.assertEqual(result.decision_hint, "proceed")
        self.assertEqual(len(result.playbooks), 1)

    def test_snapshot_seen_after_cutoff_is_rejected(self) -> None:
        with self.assertRaises(PriorError) as raised:
            self.prior.recall(
                Snapshot(seen_at=T0 + timedelta(days=1), facts={"top10_holders_pct": 90}),
                T0,
                agent_id=AGENT,
            )
        self.assertEqual(raised.exception.type, "time_order_violation")
        self.assertEqual(raised.exception.field, "snapshot.seen_at")

    def test_future_rule_is_not_recalled(self) -> None:
        self.prior.record_rule(rule("rv_future", T0 + timedelta(days=5), ("case_ev",), handle="R-9"))
        result = self.prior.recall(
            Snapshot(seen_at=T0, facts={"top10_holders_pct": 99}),
            T0,
            agent_id=AGENT,
        )
        self.assertNotIn("rv_future", [item.id for item in result.retrieved])
        self.assertTrue(all(item.known_at <= T0 for item in result.retrieved))
