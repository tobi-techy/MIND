import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
CONTEXT = FIXTURES / "contexts" / "fixture-episode-1.json"
ITEMS = FIXTURES / "memory-items.json"
EMPTY = FIXTURES / "memory-empty.json"
SKILL = FIXTURES / "skills" / "fixture_skill.md"


def run(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "tracemind", *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


class CliTests(unittest.TestCase):
    def test_decide_on_fixture_context(self) -> None:
        result = run("decide", str(CONTEXT))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"action": "accept", "reason": None})

    def test_decide_with_loaded_skill(self) -> None:
        result = run("decide", str(CONTEXT), "--memory", str(SKILL))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["action"], "accept")

    def test_retrieve_on_fixture_items(self) -> None:
        result = run(
            "retrieve",
            str(ITEMS),
            "--decision-time",
            "2025-06-01T00:00:00Z",
            "--query",
            "fixture-query",
            "--episode-id",
            "fixture-episode-1",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads(result.stdout)
        self.assertEqual([item["id"] for item in body["items"]], ["fixture-fact-early", "fixture-fact-same"])
        self.assertEqual(body["log"]["query"], "fixture-query")
        self.assertEqual(body["log"]["selected"], ["fixture-fact-early", "fixture-fact-same"])
        self.assertEqual(body["log"]["scores"], [])
        self.assertIn("fixture-fact-late: outcome_known_time after decision_time", body["log"]["excluded_reasons"])
        self.assertIn("fixture-fact-missing: missing outcome_known_time", body["log"]["excluded_reasons"])
        self.assertTrue(all(item["synthetic"] is True for item in body["items"]))

    def test_retrieve_empty_store(self) -> None:
        result = run("retrieve", str(EMPTY), "--decision-time", "2025-06-01T00:00:00Z")
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads(result.stdout)
        self.assertEqual(body["items"], [])
        self.assertEqual(body["log"]["selected"], [])
        self.assertEqual(body["log"]["candidates"], [])


if __name__ == "__main__":
    unittest.main()
