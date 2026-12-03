"""CLI for cases, recall, replay --audit, and leak-test. --json is for scripts."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from io import StringIO
from pathlib import Path

from prior.sdk import Prior
from prior.sdk.tests.test_local import INSTRUMENT, WHEN
from prior.cli.main import main


class _Port:
    def __init__(self) -> None:
        self.calls: list = []

    def list_cases(self, query):
        self.calls.append(query)
        return {
            "trace_id": "tr_list",
            "cases": [
                {
                    "id": "case_fixture",
                    "trace_id": "tr_case",
                    "action": "skip",
                    "symbol": "FIXTURE",
                    "decided_at": "2026-11-15T12:00:00Z",
                    "outcome_label": "loss",
                }
            ],
            "next_cursor": None,
        }

    def get_case(self, case_id, query):
        self.calls.append((case_id, query))
        return {"id": case_id, "trace_id": "tr_case", "action": "skip"}

    def recall(self, body):
        self.calls.append(body)
        return {
            "trace_id": "tr_recall",
            "decision_hint": "proceed",
            "rules": [],
            "playbooks": [],
            "similar_cases": [],
            "degraded": False,
        }

    def replay(self, case_id):
        return {
            "trace_id": "tr_replay",
            "case_id": case_id,
            "cutoff": "2026-11-15T12:00:00Z",
            "replay_match": False,
            "violations": [{"detail": "known_at after cutoff"}],
            "max_known_at": "2026-11-16T00:00:00Z",
            "passed": False,
        }

    def leak_test(self):
        return {
            "trace_id": "tr_leak",
            "passed": False,
            "cutoffs_checked": 2,
            "violations": [
                {
                    "as_of": "2026-11-15T12:00:00Z",
                    "kind": "case",
                    "object_id": "case_fixture",
                    "detail": "visible after cutoff",
                }
            ],
        }

    def record(self, body):
        raise AssertionError("record")


class CliTests(unittest.TestCase):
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
        self._env = os.environ.copy()
        os.environ.pop("PRIOR_API_KEY", None)
        os.environ.pop("PRIOR_DB", None)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv, client=self.client)
        return code, out.getvalue(), err.getvalue()

    def test_cases_list_json(self) -> None:
        code, out, err = self._run(["cases", "list", "--json", "--outcome", "loss"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["trace_id"], "tr_list")
        self.assertEqual(payload["cases"][0]["id"], "case_fixture")
        self.assertEqual(self.port.calls[-1]["outcome"], "loss")

    def test_bad_as_of_exits_nonzero(self) -> None:
        code, out, err = self._run(["cases", "list", "--as-of", "not-a-time"])
        self.assertEqual(code, 1)
        self.assertIn("as_of", err)
        self.assertEqual(self.port.calls, [])

    def test_replay_audit_failure_exits_nonzero(self) -> None:
        code, out, err = self._run(["replay", "case_fixture", "--audit", "--json"])
        self.assertEqual(code, 1, err)
        payload = json.loads(out)
        self.assertFalse(payload["replay_match"])
        self.assertEqual(payload["violations"][0]["detail"], "known_at after cutoff")

    def test_replay_without_audit_is_usage(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            self._run(["replay", "case_fixture"])
        self.assertEqual(caught.exception.code, 2)

    def test_leak_test_failure_is_json(self) -> None:
        code, out, err = self._run(["leak-test", "--json"])
        self.assertEqual(code, 1, err)
        payload = json.loads(out)
        self.assertFalse(payload["passed"])
        self.assertEqual(payload["cutoffs_checked"], 2)

    def test_missing_credentials(self) -> None:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["cases", "list"])
        self.assertEqual(code, 1)
        self.assertIn("PRIOR_API_KEY", err.getvalue())


class CliLocalTests(unittest.TestCase):
    def test_leak_test_against_the_store(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "prior.db"
        client = Prior.local(path, agent_id="ag_fixture", retry_interval_s=None, record_budget_ms=1000)
        self.addCleanup(client.close)
        receipt = client.record(
            action="skip",
            synthetic=True,
            instrument=INSTRUMENT,
            facts={},
            seen_at=WHEN - timedelta(seconds=1),
            decided_at=WHEN,
            recorded_at=WHEN + timedelta(seconds=1),
        )
        self.assertTrue(receipt.accepted, receipt.error)
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["leak-test", "--json", "--db", str(path), "--agent", "ag_fixture"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertTrue(json.loads(out.getvalue())["passed"])


if __name__ == "__main__":
    unittest.main()
