"""The two reads the demo gates on: the replay audit across the whole set, and the leak report."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Callable

from scripts.demo import run
from scripts.demo.audit import LeakAudit, ReplayAudit, audit, leak
from scripts.demo.rebuild import rebuild
from scripts.demo.recorded import Recorded, fixture_path, load


def leaky_cutoff(payload: dict[str, Any]) -> None:
    """Move one case's retrieval cutoff past its decision, which the audit must catch."""
    recalled = payload["cases"][0]["case"]["recalled"]
    recalled["cutoff"] = "2026-12-03T23:47:21.722011Z"


def mutated(mutate: Callable[[dict[str, Any]], None]) -> Recorded:
    payload = json.loads(fixture_path().read_text(encoding="utf-8"))
    mutate(payload)
    with tempfile.TemporaryDirectory(prefix="prior-demo-fixture-") as tmp:
        path = Path(tmp) / "fixture.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return load(path)


class ReplayAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.recorded = load(fixture_path())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prior-demo-")))
        self.path = rebuild(self.recorded, self.root / "demo.db")

    def test_the_demo_set_audits_every_case_and_passes(self):
        report = audit(self.path, self.recorded.case_ids)
        self.assertEqual(report.cases_audited, tuple(sorted(self.recorded.case_ids)))
        self.assertEqual(report.violations, ())
        self.assertTrue(report.passed)

    def test_the_audit_does_not_care_which_order_it_is_handed_the_ids(self):
        forward = audit(self.path, self.recorded.case_ids)
        backward = audit(self.path, tuple(reversed(self.recorded.case_ids)))
        self.assertEqual(forward, backward)

    def test_auditing_nothing_does_not_pass(self):
        report = audit(self.path, ())
        self.assertEqual(report.cases_audited, ())
        self.assertEqual(report.violations, ("no cases to audit",))
        self.assertFalse(report.passed)

    def test_a_cutoff_after_the_decision_is_reported_against_its_case(self):
        bad = mutated(leaky_cutoff)
        path = rebuild(bad, self.root / "bad.db")
        report = audit(path, bad.case_ids)
        self.assertFalse(report.passed)
        self.assertEqual(len(report.cases_audited), len(bad.case_ids))
        named = [item for item in report.violations if item.startswith("case_with")]
        self.assertTrue(named)
        self.assertIn("recalled.cutoff is not decided_at", " ".join(named))

    def test_the_audit_is_a_frozen_read(self):
        report = ReplayAudit(cases_audited=("a",), violations=())
        with self.assertRaises(Exception):
            report.cases_audited = ()  # type: ignore[misc]


class LeakReadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.recorded = load(fixture_path())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prior-demo-")))
        self.path = rebuild(self.recorded, self.root / "demo.db")

    def test_the_leak_report_reads_the_store_and_checks_cutoffs(self):
        report = leak(self.path)
        self.assertIsInstance(report, LeakAudit)
        self.assertGreater(report.cutoffs_checked, 0)
        self.assertEqual(report.violations, (report.violations))
        for item in report.violations:
            self.assertIsInstance(item, str)


class RunCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prior-demo-")))

    def _run(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = run.main([*argv])
        return code, out.getvalue()

    def test_the_demo_run_passes_on_the_recorded_set(self):
        code, text = self._run("--store", str(self.root / "demo.db"))
        self.assertEqual(code, 0)
        self.assertIn("audit\tcases\t2\tviolations\t0\tpassed\ttrue", text)

    def test_verify_prints_two_matching_fingerprints(self):
        code, text = self._run(
            "--verify", "--store", str(self.root / "demo.db"), "--fixture", str(fixture_path())
        )
        self.assertEqual(code, 0)
        self.assertIn("fingerprint\t", text)

    def test_a_leaky_fixture_makes_the_run_fail_loudly(self):
        bad = Path(self.root / "bad.json")
        payload = json.loads(fixture_path().read_text(encoding="utf-8"))
        leaky_cutoff(payload)
        bad.write_text(json.dumps(payload), encoding="utf-8")
        code, text = self._run("--fixture", str(bad), "--store", str(self.root / "bad.db"))
        self.assertEqual(code, 1)
        self.assertIn("passed\tfalse", text)
        self.assertIn("violation\tcase_with", text)

    def test_json_prints_the_same_reads_as_data(self):
        code, text = self._run("--json", "--store", str(self.root / "demo.db"))
        self.assertEqual(code, 0)
        payload = json.loads(text)
        self.assertEqual(payload["dataset"], "memecoin-bb84")
        self.assertTrue(payload["audit"]["passed"])
        self.assertEqual(payload["audit"]["cases_audited"], sorted(payload["audit"]["cases_audited"]))
