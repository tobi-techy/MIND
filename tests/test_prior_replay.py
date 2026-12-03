"""Lookahead audit. Fixtures are synthetic."""

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from prior import Prior
from tests.prior_factory import AGENT, case, claimed, rule, utc

ROOT = Path(__file__).resolve().parents[1]
T0 = utc(2026, 11, 12, 15, 0, 0)


class ReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "prior.db"
        self.prior = Prior.local(self.path)

    def tearDown(self) -> None:
        self.prior.close()
        self.dir.cleanup()

    def test_replay_matches_and_excludes_future_rule(self) -> None:
        self.prior.record(case("case_ev", T0 - timedelta(days=2)))
        self.prior.record_rule(rule("rv_now", T0 - timedelta(days=1), ("case_ev",)))
        recorded = self.prior.record(
            case("case_dec", T0, facts={"top10_holders_pct": 80})
        )
        self.prior.record_rule(rule("rv_later", T0 + timedelta(days=3), ("case_ev",), handle="R-9"))
        audit = self.prior.replay(recorded.id)
        self.assertTrue(audit.passed, audit.violations)
        self.assertTrue(audit.replay_match)
        self.assertEqual(audit.violations, ())
        self.assertLessEqual(audit.max_known_at, audit.cutoff)
        self.assertGreaterEqual(audit.excluded_as_future["rule_versions"], 1)
        self.assertNotIn("rv_later", [obj.id for obj in audit.objects])
        self.assertIn("rv_now", [item.id for item in recorded.recalled.retrieved])

    def test_seeded_rule_with_later_known_at_fails_audit(self) -> None:
        when = T0
        self.prior.record(case("case_ev", when - timedelta(days=1)))
        recorded = self.prior.record(case("case_dec", when, recalled=claimed("rv_late", when)))
        self.prior.record_rule(rule("rv_late", when + timedelta(days=9), ("case_ev",), handle="R-late"))
        audit = self.prior.replay(recorded.id)
        self.assertFalse(audit.passed)
        self.assertFalse(audit.replay_match)
        self.assertTrue(any("known_at after cutoff" in item for item in audit.violations))
        self.assertTrue(any("rv_late" in item for item in audit.violations))

    def test_backdated_rule_breaks_the_stored_set(self) -> None:
        self.prior.record(case("case_ev", T0 - timedelta(days=3)))
        recorded = self.prior.record(case("case_dec", T0, facts={"top10_holders_pct": 80}))
        self.prior.record_rule(rule("rv_back", T0 - timedelta(hours=1), ("case_ev",), handle="R-back"))
        audit = self.prior.replay(recorded.id)
        self.assertFalse(audit.passed)
        self.assertFalse(audit.replay_match)

    def test_one_hundred_replays_match(self) -> None:
        rng = random.Random(11)
        origin = utc(2026, 11, 1, 8, 0, 0)
        self.prior.record(case("case_ev", origin))
        for index in range(4):
            when = origin + timedelta(days=index * 7)
            self.prior.record_rule(
                rule(f"rv_{index}", when, ("case_ev",), handle=f"R-{index}", value=50 + index)
            )
        ids: list[str] = []
        for index in range(100):
            when = origin + timedelta(hours=index * 6)
            facts = {"top10_holders_pct": rng.choice([10, 40, 70, 90])}
            ids.append(self.prior.record(case(f"case_{index}", when, facts=facts)).id)
        for case_id in ids:
            audit = self.prior.replay(case_id)
            self.assertTrue(audit.passed, (case_id, audit.violations))
            self.assertTrue(audit.replay_match)
            self.assertEqual(audit.violations, ())
            self.assertLessEqual(audit.max_known_at, audit.cutoff)

    def test_example_fails_replay_when_a_future_rule_is_seeded(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        result = subprocess.run(
            [sys.executable, str(ROOT / "examples" / "prior_local.py")],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        audit = json.loads(lines[-1])
        self.assertFalse(audit["passed"])
        self.assertTrue(any("rv_late" in item for item in audit["violations"]))

    def test_cli_replay_audit(self) -> None:
        self.prior.record(case("case_ev", T0 - timedelta(days=1)))
        recorded = self.prior.record(case("case_cli", T0))
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        result = subprocess.run(
            [sys.executable, "-m", "prior", "replay", recorded.id, "--audit", "--json", "--db", str(self.path)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["violations"], [])
        self.assertLessEqual(payload["max_known_at"], payload["cutoff"])
        self.prior = Prior.local(self.path)
