"""A recall timeout is an empty degraded result. A bad as_of is rejected before the store."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from prior.sdk import Prior, PriorValidationError


class _Port:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.release = threading.Event()
        self.started = threading.Event()

    def recall(self, body):
        self.calls.append(body)
        self.started.set()
        if not self.release.wait(2):
            raise TimeoutError("left hanging")
        return {
            "trace_id": "tr_store",
            "decision_hint": "skip",
            "rules": [{"handle": "R-14", "text": "skip", "matched": True}],
            "playbooks": [],
            "similar_cases": [],
        }

    def record(self, body):
        raise AssertionError("record")

    def list_cases(self, query):
        self.calls.append(query)
        return {"trace_id": "tr_list", "cases": []}

    def get_case(self, case_id, query):
        raise AssertionError("get")

    def replay(self, case_id):
        raise AssertionError("replay")

    def leak_test(self):
        raise AssertionError("leak")


class RecallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.port = _Port()
        self.client = Prior(
            port=self.port,
            spill_path=Path(self.dir.name) / "spill.jsonl",
            retry_interval_s=None,
        )
        self.addCleanup(self.client.close)
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.port.release.set)

    def test_timeout_returns_empty_degraded_result(self) -> None:
        result = self.client.recall(facts={"top10_holders_pct": 70}, timeout_ms=40)
        self.assertTrue(self.port.started.wait(1))
        self.assertTrue(result.degraded)
        self.assertEqual(result.reason, "timeout")
        self.assertIsNone(result.decision_hint)
        self.assertEqual(result.rules, [])
        self.assertEqual(result.similar_cases, [])
        self.assertTrue(result.trace_id.startswith("tr_"))
        self.assertNotEqual(result.trace_id, "tr_store")
        self.assertFalse(self.port.release.is_set())

    def test_bad_as_of_does_not_call_the_store(self) -> None:
        for value in ("not-a-time", "2026-13-01", "2026-11-30T08:12:04", ""):
            with self.subTest(value=value):
                with self.assertRaises(PriorValidationError):
                    self.client.recall(as_of=value, facts={})
                with self.assertRaises(PriorValidationError):
                    self.client.cases.list(as_of=value)
        self.assertEqual(self.port.calls, [])

    def test_date_only_as_of_is_midnight_utc(self) -> None:
        self.port.release.set()
        result = self.client.recall(as_of="2026-11-30", facts={})
        self.assertFalse(result.degraded)
        self.assertEqual(self.port.calls[-1]["as_of"], "2026-11-30T00:00:00Z")
        self.assertEqual(result.decision_hint, "skip")
        self.assertEqual(result.trace_id, "tr_store")


if __name__ == "__main__":
    unittest.main()
