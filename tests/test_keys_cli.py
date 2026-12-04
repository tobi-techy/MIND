"""`prior keys` and the bootstrap admin key. The token is shown once and stored hashed."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from prior.cli.main import main
from prior.core.errors import PriorError
from prior.services.bootstrap import BOOTSTRAP_ENV, bootstrap_admin_key, open_store
from prior.store.sqlite import Store

AGENT = "ag_cli"
NOW = datetime(2026, 12, 4, 9, 0, 0, tzinfo=timezone.utc)


def run(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class KeysCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "keys.db")

    def create(self, *extra: str) -> tuple[int, str, str]:
        return run(
            "keys",
            "create",
            "--db",
            self.db,
            "--name",
            "Backtest runner",
            "--scopes",
            "record,recall,read",
            "--agent",
            AGENT,
            *extra,
        )

    def test_create_prints_the_token_once_and_the_store_keeps_only_its_hash(self) -> None:
        code, out, err = self.create()
        self.assertEqual(code, 0, err)
        token = next(line.split("\t")[1] for line in out.splitlines() if line.startswith("token\t"))
        self.assertTrue(token.startswith("pr_test_"))
        self.assertIn("shown once", err)
        self.assertNotIn(token, Path(self.db).read_bytes().decode("utf-8", "replace"))

        store = Store(self.db)
        self.addCleanup(store.close)
        key = store.authenticate(token)
        self.assertIsNotNone(key)
        self.assertEqual(key.agent_id, AGENT)
        self.assertEqual(key.scopes, ("record", "recall", "read"))

    def test_list_never_prints_a_token(self) -> None:
        self.create()
        code, out, err = run("keys", "list", "--db", self.db, "--json")
        self.assertEqual(code, 0, err)
        items = json.loads(out)
        self.assertEqual(len(items), 1)
        self.assertNotIn("token", items[0])
        self.assertNotIn("secret", items[0])
        code, out, err = run("keys", "list", "--db", self.db)
        self.assertEqual(code, 0, err)
        self.assertIn(AGENT, out)
        self.assertIn("active", out)

    def test_revoke_stops_the_token_authenticating(self) -> None:
        _code, out, _err = self.create("--env", "live")
        token = next(line.split("\t")[1] for line in out.splitlines() if line.startswith("token\t"))
        key_id = next(line.split("\t")[1] for line in out.splitlines() if line.startswith("key\t"))
        code, out, err = run("keys", "revoke", "--db", self.db, key_id)
        self.assertEqual(code, 0, err)
        self.assertIn("revoked_at\t", out)
        store = Store(self.db)
        self.addCleanup(store.close)
        self.assertIsNotNone(store.authenticate(token).revoked_at)
        _code, out, _err = run("keys", "list", "--db", self.db)
        self.assertIn("revoked", out)

    def test_a_key_without_an_agent_is_refused(self) -> None:
        code, _out, err = run("keys", "create", "--db", self.db, "--name", "loose")
        self.assertEqual(code, 2)
        self.assertIn("--agent", err)

    def test_an_unknown_scope_is_refused_by_the_store(self) -> None:
        code, _out, err = run(
            "keys", "create", "--db", self.db, "--name", "bad", "--scopes", "trade", "--agent", AGENT
        )
        self.assertEqual(code, 1)
        self.assertIn("scopes", err)


class BootstrapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "bootstrap.db")

    def test_an_empty_store_takes_the_bootstrap_token_once(self) -> None:
        store = open_store(self.db, environ={BOOTSTRAP_ENV: "pr_live_fixturebootstrap"})
        self.addCleanup(store.close)
        self.assertEqual(store.key_count(), 1)
        self.assertIsNotNone(store.authenticate("pr_live_fixturebootstrap"))
        self.assertIsNone(bootstrap_admin_key(store, environ={BOOTSTRAP_ENV: "pr_live_second"}, now=NOW))
        self.assertEqual(store.key_count(), 1)

    def test_no_bootstrap_variable_is_a_no_op(self) -> None:
        store = Store(self.db)
        self.addCleanup(store.close)
        self.assertIsNone(bootstrap_admin_key(store, environ={}))
        self.assertEqual(store.key_count(), 0)

    def test_a_token_without_a_prefix_is_refused_and_never_echoed(self) -> None:
        store = Store(self.db)
        self.addCleanup(store.close)
        with self.assertRaises(PriorError) as caught:
            bootstrap_admin_key(store, environ={BOOTSTRAP_ENV: "hunter2"})
        self.assertEqual(caught.exception.field, BOOTSTRAP_ENV)
        self.assertNotIn("hunter2", str(caught.exception))
        self.assertEqual(store.key_count(), 0)


if __name__ == "__main__":
    unittest.main()
