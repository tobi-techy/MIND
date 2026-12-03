"""The hosted client sends the key as a header and never echoes it in an error."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from urllib import error

from prior.sdk import ApiError, Prior


class _Response:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class HttpTests(unittest.TestCase):
    def test_record_sends_bearer_and_idempotency_key(self) -> None:
        seen: dict = {}

        def opener(req, timeout):
            seen["auth"] = req.get_header("Authorization")
            seen["idem"] = req.get_header("Idempotency-key")
            seen["timeout"] = timeout
            body = json.loads(req.data.decode())
            seen["id"] = body["id"]
            return _Response({"id": body["id"], "trace_id": "tr_api", "action": body["action"]})

        client = Prior(
            api_key="pr_test_secret",
            opener=opener,
            spill_path=Path(tempfile.mkdtemp()) / "spill.jsonl",
            retry_interval_s=None,
        )
        self.addCleanup(client.close)
        receipt = client.record(action="skip", facts={})
        self.assertTrue(receipt.accepted)
        self.assertEqual(seen["auth"], "Bearer pr_test_secret")
        self.assertEqual(seen["idem"], seen["id"])
        self.assertNotIn("pr_test_secret", receipt.error or "")

    def test_api_error_hides_the_key(self) -> None:
        secret = "pr_test_secret"

        def opener(req, timeout):
            payload = json.dumps(
                {"error": {"type": "time_order_violation", "message": "seen_at", "field": "snapshot.seen_at"}}
            ).encode()
            raise error.HTTPError(req.full_url, 400, "bad", hdrs=None, fp=BytesIO(payload))

        client = Prior(
            api_key=secret,
            opener=opener,
            spill_path=Path(tempfile.mkdtemp()) / "spill.jsonl",
            retry_interval_s=None,
        )
        self.addCleanup(client.close)
        receipt = client.record(action="skip", facts={})
        self.assertFalse(receipt.accepted)
        self.assertNotIn(secret, receipt.error or "")
        with self.assertRaises(ApiError) as caught:
            client._port.record({"id": "case_x", "action": "skip"})
        self.assertEqual(caught.exception.error_type, "time_order_violation")
        self.assertNotIn(secret, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
