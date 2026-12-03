from datetime import datetime, timezone

import unittest

from pydantic import ValidationError

from console.models import Case, Condition, EvalSummary, MemoryItem, MemoryScope, Outcome, ReadQuery

WHEN = "2026-11-30T00:00:00Z"


def case_body():
    return {
        "id": "case_fixture",
        "agent_id": "ag_fixture",
        "subject_id": None,
        "env": "test",
        "kind": "spot",
        "action": "skip",
        "instrument": {
            "chain": "solana",
            "venue": "jupiter",
            "symbol": "FIXTURE",
            "mint": None,
            "market_id": None,
        },
        "decided_at": WHEN,
        "snapshot": {
            "seen_at": WHEN,
            "facts": {"dev_sold": False},
            "sources": [{"name": "fixture", "fetched_at": WHEN}],
        },
        "reasoning": "fixture",
        "recorded_at": "2026-11-30T00:00:01Z",
        "check_backs": [{
            "id": "cb_fixture",
            "horizon": "24h",
            "due_at": "2026-12-01T00:00:00Z",
            "status": "pending",
        }],
        "outcome": None,
        "labels": {"strategy": "fixture"},
        "unspecified_spine_field": True,
    }


class ModelTests(unittest.TestCase):
    def test_case_parses_spec_shape_and_ignores_unknown_fields(self):
        case = Case.model_validate(case_body())
        self.assertEqual(case.action, "skip")
        self.assertIsNone(case.execution)
        self.assertIsNone(case.outcome)
        self.assertEqual(case.check_backs[0].status, "pending")
        self.assertEqual(case.snapshot.facts["dev_sold"], False)
        self.assertNotIn("unspecified_spine_field", case.model_dump())

    def test_case_rejects_broken_time_order_and_naive_timestamps(self):
        body = case_body()
        body["decided_at"] = "2026-11-29T00:00:00Z"
        with self.assertRaises(ValidationError):
            Case.model_validate(body)
        body = case_body()
        body["snapshot"]["seen_at"] = "2026-11-30T00:00:00"
        with self.assertRaises(ValidationError):
            Case.model_validate(body)

    def test_outcome_requires_known_at(self):
        with self.assertRaises(ValidationError):
            Outcome.model_validate({
                "case_id": "case_fixture",
                "version": 1,
                "settled_at": WHEN,
                "settled_by": "checkback:24h",
                "label": "loss",
                "status": "settled",
            })

    def test_condition_and_memory_scope(self):
        condition = Condition.model_validate(
            {"all": [{"fact": "top10_holders_pct", "op": ">", "value": 60}]}
        )
        self.assertEqual(condition.all[0].fact, "top10_holders_pct")
        with self.assertRaises(ValidationError):
            Condition.model_validate({"fact": "x", "op": ">", "value": 1, "all": []})
        with self.assertRaises(ValidationError):
            Condition.model_validate({"fact": "x"})
        MemoryScope.model_validate({"level": "agent", "subject_id": None})
        with self.assertRaises(ValidationError):
            MemoryScope.model_validate({"level": "subject", "subject_id": None})
        with self.assertRaises(ValidationError):
            MemoryScope.model_validate({"level": "agent", "subject_id": "sub_fixture"})

    def test_memory_item_requires_known_at_on_versions(self):
        item = MemoryItem.model_validate({
            "id": "rule_fixture",
            "handle": "R-14",
            "agent_id": "ag_fixture",
            "scope": {"level": "agent", "subject_id": None},
            "kind": "rule",
            "title": "fixture rule",
            "versions": [{
                "id": "rv_fixture",
                "version": 3,
                "status": "current",
                "condition": {"fact": "top10_holders_pct", "op": ">", "value": 60},
                "effect": {"type": "skip"},
                "text": "Skip when the fixture fact is over the fixture threshold.",
                "author": "consolidation",
                "known_at": WHEN,
                "valid_from": WHEN,
                "evidence": ["case_fixture"],
            }],
        })
        self.assertEqual(item.versions[0].effect.type, "skip")
        self.assertEqual(item.versions[0].known_at, datetime(2026, 11, 30, tzinfo=timezone.utc))
        payload = item.model_dump()
        payload["versions"][0].pop("known_at")
        with self.assertRaises(ValidationError):
            MemoryItem.model_validate(payload)

    def test_eval_summary_keeps_metrics_without_requiring_prices(self):
        summary = EvalSummary.model_validate({
            "id": "ev_fixture",
            "dataset": "ds_fixture",
            "mode": "walk_forward",
            "arms": [{"name": "no_memory", "metrics": {}}, {"name": "prior", "metrics": {}}],
            "curve": [{"week": "2026-W48", "arm": "prior", "metrics": {}}],
            "disagreements": [{
                "case_id": "case_fixture",
                "label": "loss",
                "arms": {"prior": "skip", "no_memory": "buy"},
            }],
        })
        self.assertEqual([arm.name for arm in summary.arms], ["no_memory", "prior"])
        self.assertEqual(summary.curve[0].metrics, {})
        self.assertIsNone(summary.trace_id)

    def test_read_query_rejects_a_naive_as_of(self):
        with self.assertRaises(ValidationError):
            ReadQuery(as_of=datetime(2026, 11, 30))
        query = ReadQuery(as_of="2026-11-30")
        self.assertEqual(query.as_of, datetime(2026, 11, 30, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()
