"""Whoami: the key that called, the agent it is scoped to, its owner and the clock.

The token and its hash never leave the store, so no field of this body may carry them.
"""

from __future__ import annotations

import io
import json
import socket
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib.metadata import version
from datetime import timedelta
from urllib import error, request

import uvicorn

from prior.api.app import create_app
from prior.api.routes.common import Context
from prior.api.routes.whoami import get_whoami
from prior.cli.main import main as cli
from prior.core.models import Agent
from prior.core.time import format_utc
from prior.store.sqlite import Store
from tests.prior_factory import AGENT, case, utc

NOW = utc(2026, 12, 1, 12)
OTHER = "ag_other"


def _key(store: Store, *, agent: str = AGENT, scopes: tuple[str, ...] = ("read",), name: str = "console e2e admin"):
    key, secret = store.issue_key(
        name=name, env="test", scopes=scopes, agent_id=agent, synthetic=True, now=NOW
    )
    return key, secret


def _get(store: Store, **kwargs) -> tuple[object, dict]:
    key = kwargs.pop("key", None)
    if key is None:
        key, _ = _key(store, **kwargs)
    context = Context(store=store, key=key, body={}, query={}, started=time.perf_counter())
    response = get_whoami(context)
    return response, json.loads(response.body)


class WhoamiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(tempfile.mktemp(suffix=".db"))

    def tearDown(self) -> None:
        self.store.close()

    def _case(self, case_id: str, minutes_ago: int, agent: str = AGENT) -> None:
        seeded = case(case_id, NOW - timedelta(minutes=minutes_ago))
        self.store.record_case(seeded.model_copy(update={"agent_id": agent}))

    def test_whoami_returns_key_without_secret(self) -> None:
        key, secret = _key(self.store)
        _, body = _get(self.store, key=key)
        text = json.dumps(body)
        self.assertNotIn("token", text)
        self.assertNotIn("token_hash", text)
        self.assertNotIn(secret, text)
        self.assertEqual(body["key"]["id"], key.id)
        self.assertEqual(body["key"]["name"], key.name)
        self.assertEqual(body["key"]["prefix"], secret[:16])
        self.assertEqual(body["key"]["env"], "test")
        self.assertEqual(sorted(body["key"]["scopes"]), ["read"])
        self.assertEqual(body["plan"], {"id": "dev", "name": "Developer"})
        self.assertEqual(body["server"]["version"], version("prior-sdk"))
        self.assertTrue(body["server"]["as_of"].endswith("Z"))

    def test_whoami_agent_counts_match_cases(self) -> None:
        self._case("case_a", 30)
        self._case("case_b", 20)
        self._case("case_c", 10)
        self._case("case_elsewhere", 5, agent=OTHER)
        _, body = _get(self.store)
        self.assertEqual(body["agent"]["cases"], 3)
        self.assertEqual(body["agent"]["first_case_at"], format_utc(NOW - timedelta(minutes=30)))
        self.assertEqual(body["agent"]["last_case_at"], format_utc(NOW - timedelta(minutes=10)))

    def test_whoami_falls_back_to_agent_id_when_unnamed(self) -> None:
        self._case("case_a", 30)
        _, body = _get(self.store)
        self.assertEqual(body["agent"]["id"], AGENT)
        self.assertEqual(body["agent"]["name"], AGENT)
        self.assertIsNone(body["agent"]["created_at"])
        self.assertEqual(body["owner"], {"name": None, "email": None})

    def test_whoami_reports_the_named_agent_and_its_owner(self) -> None:
        self.store.record_agent(
            Agent(
                id=AGENT,
                name="Replay spot agent",
                owner_name="Tobiloba Omotade",
                owner_email="tobi@example.com",
                created_at=NOW,
            )
        )
        _, body = _get(self.store)
        self.assertEqual(body["agent"]["name"], "Replay spot agent")
        self.assertEqual(body["agent"]["created_at"], format_utc(NOW))
        self.assertEqual(body["owner"], {"name": "Tobiloba Omotade", "email": "tobi@example.com"})

    def test_whoami_needs_no_scope_beyond_read(self) -> None:
        key, _ = _key(self.store, scopes=("read",))
        response, body = _get(self.store, key=key)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["key"]["scopes"], ["read"])
        self.assertEqual(response.headers["cache-control"], "private, max-age=60")

    def test_revoked_key_gets_401(self) -> None:
        key, secret = _key(self.store)
        self.store.revoke_key(key.id, NOW + timedelta(minutes=1))
        base = _serve(self.store)
        status, body = _call(base, "/v1/whoami", token=secret)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["type"], "unauthorized")

    def test_keys_create_names_the_agent_for_whoami(self) -> None:
        db = tempfile.mktemp(suffix=".db")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli(
                [
                    "keys",
                    "create",
                    "--db",
                    db,
                    "--name",
                    "console e2e admin",
                    "--scopes",
                    "read,record",
                    "--agent",
                    AGENT,
                    "--agent-name",
                    "Replay spot agent",
                    "--owner",
                    "Tobiloba Omotade <tobi@example.com>",
                ]
            )
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("agent_name\tReplay spot agent", out.getvalue())
        store = Store(db)
        self.addCleanup(store.close)
        stored = store.agent(AGENT)
        self.assertIsNotNone(stored)
        self.assertEqual(stored.name, "Replay spot agent")
        self.assertEqual((stored.owner_name, stored.owner_email), ("Tobiloba Omotade", "tobi@example.com"))
        self.assertIsNone(store.agent("ag_unmentioned"))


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


def _call(base: str, path: str, *, token: str) -> tuple[int, dict]:
    req = request.Request(base + path, headers={"authorization": f"Bearer {token}"})
    try:
        with request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read())
    except error.HTTPError as exc:
        return exc.code, json.loads(exc.read())
