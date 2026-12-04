"""Idempotency retries. The write and the read must use one fingerprint. Fixtures are synthetic."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib import error, request

import uvicorn

from prior.api.app import create_app
from prior.store.sqlite import Store
from tests.prior_factory import case, utc

T0 = utc(2026, 12, 1, 12, 0, 0)
LATER = utc(2026, 12, 2, 12, 0, 0)


class IdempotencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.dir.name) / "prior.db")
        self.key, self.secret = self.store.issue_key(
            name="idempotency",
            env="test",
            scopes=("record", "recall", "read", "admin"),
            agent_id="ag_fixture",
            synthetic=True,
            now=T0,
        )
        self.base = _serve(self.store)

    def tearDown(self) -> None:
        self.store.close()
        self.dir.cleanup()

    def test_identical_retry_returns_the_same_201(self) -> None:
        payload = _case_body("case_idem")
        first = self._post("/cases", payload, "idem-same")
        second = self._post("/cases", payload, "idem-same")
        self.assertEqual(first[0], 201, first[1])
        self.assertEqual(second[0], 201, second[1])
        self.assertEqual(second[1], first[1])

    def test_different_body_returns_409(self) -> None:
        self._post("/cases", _case_body("case_idem", action="buy"), "idem-conflict")
        status, body = self._post("/cases", _case_body("case_idem", action="skip"), "idem-conflict")
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"]["type"], "conflict")

    def test_replay_twice_returns_the_same_audit(self) -> None:
        created = self._post("/cases", _case_body("case_replay"), "idem-record")
        self.assertEqual(created[0], 201, created[1])
        case_id = created[1]["id"]
        first = self._post(f"/cases/{case_id}/replay", {}, f"replay:{case_id}")
        second = self._post(f"/cases/{case_id}/replay", {}, f"replay:{case_id}")
        self.assertEqual(first[0], 200, first[1])
        self.assertEqual(second[0], 200, second[1])
        self.assertEqual(second[1], first[1])

    def test_one_case_on_the_book_after_a_retry(self) -> None:
        payload = _case_body("case_once")
        first = self._post("/cases", payload, "idem-once")
        second = self._post("/cases", payload, "idem-once")
        self.assertEqual(first[0], 201, first[1])
        self.assertEqual(second[0], 201, second[1])
        self.assertEqual([item.id for item in self.store.cases(LATER)], ["case_once"])

    def _post(self, path: str, payload: dict, idem: str) -> tuple[int, dict]:
        req = request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {self.secret}",
                "Content-Type": "application/json",
                "Idempotency-Key": idem,
            },
        )
        try:
            with request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except error.HTTPError as exc:
            return exc.code, json.loads(exc.read())


def _case_body(case_id: str, *, action: str = "buy") -> dict:
    return case(case_id, T0, action=action).model_dump(mode="json")


def _serve(store: Store) -> str:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    config = uvicorn.Config(create_app(store), host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"
