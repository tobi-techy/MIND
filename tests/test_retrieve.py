import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from prior.checklist import retrieve
from prior.checklist.models import MemoryFact

ROOT = Path(__file__).resolve().parents[1]
ITEMS = ROOT / "tests" / "fixtures" / "memory-items.json"
T0 = datetime(2025, 6, 1, tzinfo=timezone.utc)
LOGGED = datetime(2025, 6, 2, tzinfo=timezone.utc)


class RetrieveTests(unittest.TestCase):
    def test_empty_store_is_a_valid_log(self) -> None:
        result = retrieve("fixture-query", T0, [], retrieval_ts=LOGGED)
        self.assertEqual(result.items, [])
        self.assertEqual(result.log.query, "fixture-query")
        self.assertEqual(result.log.candidates, [])
        self.assertEqual(result.log.selected, [])
        self.assertEqual(result.log.excluded_reasons, [])
        self.assertEqual(result.log.scores, [])
        self.assertEqual(result.log.retrieval_ts, LOGGED)
        self.assertIsNone(result.log.episode_id)

    def test_log_names_kept_and_excluded_items(self) -> None:
        items = json.loads(ITEMS.read_text(encoding="utf-8"))
        result = retrieve("", T0, items, episode_id="fixture-episode-1", retrieval_ts=LOGGED)
        self.assertEqual([item["id"] for item in result.items], ["fixture-fact-early", "fixture-fact-same"])
        self.assertEqual(result.log.selected, ["fixture-fact-early", "fixture-fact-same"])
        self.assertEqual(
            result.log.excluded_reasons,
            [
                "fixture-fact-late: outcome_known_time after decision_time",
                "fixture-fact-missing: missing outcome_known_time",
            ],
        )
        self.assertEqual(result.log.candidates, [item["id"] for item in items])
        self.assertEqual(result.log.scores, [])
        self.assertEqual(result.log.episode_id, "fixture-episode-1")
        self.assertEqual(len(items), 4)

    def test_bad_decision_time_fails_when_nothing_is_dated(self) -> None:
        missing = {"id": "fixture-fact-missing", "outcome_known_time": None, "synthetic": True}
        with self.assertRaises(ValueError):
            retrieve("q", "not-a-time", [])
        with self.assertRaises(ValueError):
            retrieve("q", "not-a-time", [missing])
        with self.assertRaises(ValueError):
            retrieve("q", None, [])

    def test_null_outcome_known_time_is_excluded(self) -> None:
        pending = {
            "id": "fixture-fact-null",
            "field": "fixture_flag",
            "value": False,
            "outcome_known_time": None,
            "synthetic": True,
        }
        result = retrieve("q", T0, [pending], retrieval_ts=LOGGED)
        self.assertEqual(result.items, [])
        self.assertEqual(result.log.excluded_reasons, ["fixture-fact-null: missing outcome_known_time"])

    def test_keeps_model_instances_and_does_not_score(self) -> None:
        early = MemoryFact(
            id="fixture-fact-model",
            field="fixture_flag",
            value=True,
            as_of=T0 - timedelta(days=1),
            outcome_known_time=T0 - timedelta(days=1),
            source="fixture",
        )
        result = retrieve("q", T0, [early], retrieval_ts=LOGGED)
        self.assertIs(result.items[0], early)
        self.assertEqual(result.log.scores, [])


if __name__ == "__main__":
    unittest.main()
