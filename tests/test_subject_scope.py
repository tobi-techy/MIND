"""A subject version of a handle replaces its agent twin, whether or not it matches."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from prior import Prior
from prior.recall import recall as recall_at
from prior.core.models import Snapshot
from tests.prior_factory import AGENT, MINT, SYMBOL, case, rule, subject, utc

WHEN = utc(2026, 12, 1, 12, 0, 0)
HANDLE = "R-1"
SUBJECT = "sub_moodeng"
OTHER = "sub_other"


class SubjectScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.prior = Prior.local(Path(directory.name) / "prior.db")
        self.addCleanup(self.prior.close)
        self.store = self.prior._store
        evidence = self.store.record_case(case("case_evidence", WHEN - timedelta(days=20)))
        self.evidence = (evidence.id,)

    def _rule(self, rule_id: str, *, subject_id: str | None = None, value: float = 60, op: str = ">") -> str:
        version = rule(
            rule_id,
            WHEN - timedelta(days=10),
            self.evidence,
            subject_id=subject_id,
            value=value,
            op=op,
            handle=HANDLE,
        )
        self.store.record_rule(version)
        return version.id

    def _recall(self, *, subject_id: str | None = SUBJECT, top10: int = 90):
        snapshot = Snapshot(seen_at=WHEN, facts={"top10_holders_pct": top10, "price_usd": 1.0, "sol_price_usd": 100.0})
        return recall_at(
            self.store.visible_at(WHEN),
            snapshot,
            WHEN,
            agent_id=AGENT,
            subject_id=subject_id,
        )

    def test_a_matching_subject_version_suppresses_the_agent_version(self) -> None:
        self._rule("rv_agent")
        self._rule("rv_subject", subject_id=SUBJECT, value=88)
        result = self._recall()
        self.assertEqual([item["id"] for item in result.rules], ["rv_subject"])
        self.assertTrue(result.rules[0]["matched"])
        self.assertEqual(result.rules[0]["scope"], "subject")
        self.assertEqual(result.decision_hint, "skip")

    def test_a_non_matching_subject_version_still_suppresses_the_agent_version(self) -> None:
        self._rule("rv_agent")
        self._rule("rv_subject", subject_id=SUBJECT, value=100)
        result = self._recall()
        self.assertEqual([item["id"] for item in result.rules], ["rv_subject"])
        self.assertFalse(result.rules[0]["matched"])
        self.assertNotEqual(result.decision_hint, "skip")
        self.assertEqual([item.id for item in result.retrieved if item.type == "rule"], ["rv_subject"])

    def test_without_a_subject_the_agent_version_stays(self) -> None:
        self._rule("rv_agent")
        self._rule("rv_subject", subject_id=SUBJECT, value=100)
        result = self._recall(subject_id=None)
        self.assertEqual([item["id"] for item in result.rules], ["rv_agent"])
        self.assertEqual(result.decision_hint, "skip")

    def test_another_subject_does_not_override_this_one(self) -> None:
        self._rule("rv_other", subject_id=OTHER, value=100)
        self._rule("rv_agent")
        result = self._recall()
        self.assertEqual([item["id"] for item in result.rules], ["rv_agent"])
        self.assertEqual(result.decision_hint, "skip")

    def test_a_subject_version_leaves_other_subjects_on_the_agent_version(self) -> None:
        self._rule("rv_agent")
        self._rule("rv_subject", subject_id=SUBJECT, value=100)
        self.assertEqual([item["id"] for item in self._recall().rules], ["rv_subject"])
        self.assertEqual([item["id"] for item in self._recall(subject_id="sub_elsewhere").rules], ["rv_agent"])

    def test_a_paused_subject_version_does_not_fall_back_to_the_agent_twin(self) -> None:
        self._rule("rv_agent")
        subject_id = self._rule("rv_subject", subject_id=SUBJECT, value=60)
        self.store.record_rule_change(
            __import__("prior.core.models", fromlist=["RuleChange"]).RuleChange(
                id="rc_subject_paused",
                rule_version_id=subject_id,
                change="paused",
                at=WHEN - timedelta(hours=1),
                known_at=WHEN - timedelta(hours=1),
                synthetic=True,
            )
        )
        self.assertEqual(self._recall().rules, ())

    def test_the_moodeng_fixture_keeps_its_subject_facts_apart(self) -> None:
        self.store.record_subject(subject(SUBJECT, WHEN - timedelta(days=30)))
        self._rule("rv_agent")
        self._rule("rv_subject", subject_id=SUBJECT, value=95)
        snapshot = Snapshot(seen_at=WHEN, facts={"top10_holders_pct": 90, "price_usd": 1.0, "sol_price_usd": 100.0})
        result = self.prior.recall(
            subject=SUBJECT,
            instrument={"mint": MINT, "symbol": SYMBOL, "venue": "fixture"},
            facts=dict(snapshot.facts),
            as_of=WHEN,
            agent_id=AGENT,
        )
        self.assertEqual(list(result.rules), [])
        self.assertEqual([item["id"] for item in result.ignored], ["rv_subject"])
        self.assertNotEqual(result.decision_hint, "skip")
