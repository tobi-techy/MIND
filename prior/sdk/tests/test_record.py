"""record returns without raising when strict is false, including a queued write."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from prior.sdk import Prior, RecordError
from prior.sdk.queue import read_spill


class _Port:
    def __init__(self, record):
        self._record = record
        self.calls: list[dict] = []

    def record(self, body):
        self.calls.append(body)
        return self._record(body)

    def recall(self, body):
        raise AssertionError("recall")

    def list_cases(self, query):
        raise AssertionError("list")

    def get_case(self, case_id, query):
        raise AssertionError("get")

    def replay(self, case_id):
        raise AssertionError("replay")

    def leak_test(self):
        raise AssertionError("leak")


class RecordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.spill = Path(self.dir.name) / "spill.jsonl"

    def tearDown(self) -> None:
        self.dir.cleanup()

    def test_queued_write_returns_without_raising(self) -> None:
        release = threading.Event()

        def blocked(body):
            if not release.wait(2):
                raise TimeoutError("store did not return")
            return {"id": body["id"], "trace_id": "tr_store", "action": body["action"]}

        port = _Port(blocked)
        client = Prior(port=port, spill_path=self.spill, retry_interval_s=None, record_budget_ms=50)
        self.addCleanup(client.close)
        started = time.perf_counter()
        receipt = client.record(action="skip", facts={"liquidity_usd": 1})
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.5)
        self.assertFalse(release.is_set())
        self.assertTrue(receipt.queued)
        self.assertFalse(receipt.accepted)
        self.assertTrue(receipt.trace_id)
        release.set()
        client.flush()
        self.assertEqual(port.calls[0]["id"], receipt.id)
        self.assertEqual(port.calls[0]["action"], "skip")

    def test_fast_write_is_accepted(self) -> None:
        port = _Port(lambda body: {"id": "case_store", "trace_id": "tr_store", "action": body["action"]})
        client = Prior(port=port, spill_path=self.spill, retry_interval_s=None)
        self.addCleanup(client.close)
        receipt = client.record(action="buy", facts={})
        self.assertTrue(receipt.accepted)
        self.assertFalse(receipt.queued)
        self.assertEqual(receipt.id, "case_store")
        self.assertEqual(receipt.trace_id, "tr_store")
        self.assertFalse(self.spill.exists())

    def test_down_store_does_not_raise_and_spills(self) -> None:
        def down(body):
            raise RuntimeError("down")

        port = _Port(down)
        client = Prior(port=port, spill_path=self.spill, retry_interval_s=None)
        self.addCleanup(client.close)
        receipt = client.record(action="buy", facts={"pool_age_min": 1})
        self.assertFalse(receipt.accepted)
        self.assertTrue(receipt.spilled)
        spilled = read_spill(self.spill)
        self.assertEqual(spilled[0]["id"], receipt.id)
        self.assertNotIn("down", spilled[0]["body"].get("facts", {}))

        def up(body):
            return {"id": body["id"], "trace_id": "tr_ok", "action": body["action"]}

        port._record = up
        self.assertEqual(client.flush(), 1)
        self.assertFalse(self.spill.exists())

    def test_strict_raises_when_the_store_fails(self) -> None:
        port = _Port(lambda body: (_ for _ in ()).throw(RuntimeError("down")))
        client = Prior(port=port, spill_path=self.spill, retry_interval_s=None, strict=True)
        self.addCleanup(client.close)
        with self.assertRaises(RecordError):
            client.record(action="skip", facts={})

    def test_secret_is_not_sent_or_spilled(self) -> None:
        port = _Port(lambda body: {"id": body["id"], "trace_id": "tr", "action": body["action"]})
        client = Prior(port=port, spill_path=self.spill, retry_interval_s=None)
        self.addCleanup(client.close)
        receipt = client.record(action="skip", facts={"private_key": "do-not-store"})
        self.assertFalse(receipt.accepted)
        self.assertFalse(receipt.spilled)
        self.assertEqual(port.calls, [])
        self.assertNotIn("do-not-store", receipt.error or "")
        self.assertFalse(self.spill.exists())

    def test_time_order_does_not_raise_when_strict_is_false(self) -> None:
        port = _Port(lambda body: {"id": body["id"], "trace_id": "tr", "action": body["action"]})
        client = Prior(port=port, spill_path=self.spill, retry_interval_s=None)
        self.addCleanup(client.close)
        receipt = client.record(
            action="skip",
            facts={},
            seen_at="2026-12-03T08:12:05Z",
            decided_at="2026-12-03T08:12:04Z",
        )
        self.assertFalse(receipt.accepted)
        self.assertEqual(port.calls, [])
        self.assertIn("time_order_violation", receipt.error or "")


if __name__ == "__main__":
    unittest.main()
