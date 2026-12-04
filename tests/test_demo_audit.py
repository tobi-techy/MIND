"""The two reads the demo gates on: the replay audit across the whole set, and the leak report."""

from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from prior.core.models import Outcome
from scripts.demo import run
from scripts.demo.audit import (
    LeakAudit,
    ReplayAudit,
    audit,
    audit_incremental,
    leak,
)
from scripts.demo.audit import main as audit_main
from scripts.demo.rebuild import rebuild
from scripts.demo.recorded import Recorded, fixture_path, load


def leaky_cutoff(payload: dict[str, Any]) -> None:
    """Move one case's retrieval cutoff past its decision, which the audit must catch."""
    recalled = payload["cases"][0]["recalled"]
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


class IncrementalAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.recorded = load(fixture_path())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prior-demo-")))
        self.path = rebuild(self.recorded, self.root / "demo.db")
        self.state = self.root / "audit-state.json"

    def _settle_again(self, case_id: str) -> None:
        """Append a newer outcome version, the way a re-settle reaches the store."""
        outcome = Outcome(
            case_id=case_id,
            version=2,
            settled_at=datetime(2026, 12, 5, tzinfo=timezone.utc),
            label="flat",
            known_at=datetime(2026, 12, 5, tzinfo=timezone.utc),
            synthetic=False,
        )
        connection = sqlite3.connect(self.path)
        try:
            connection.execute(
                "INSERT INTO outcomes (case_id, version, payload, settled_at, known_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    case_id,
                    outcome.version,
                    outcome.model_dump_json(),
                    outcome.settled_at.isoformat(),
                    outcome.known_at.isoformat(),
                ),
            )
            connection.commit()
        finally:
            connection.close()

    def test_the_first_incremental_pass_audits_every_case(self):
        report = audit_incremental(self.path, self.recorded.case_ids, self.state)
        self.assertEqual(report.cases_audited, tuple(sorted(self.recorded.case_ids)))
        self.assertEqual(report.audited_this_run, len(self.recorded.case_ids))
        self.assertTrue(report.passed)
        self.assertEqual(report.violations, ())

    def test_an_unchanged_set_is_not_replayed_on_the_next_tick(self):
        first = audit_incremental(self.path, self.recorded.case_ids, self.state)
        second = audit_incremental(self.path, self.recorded.case_ids, self.state)
        self.assertEqual(second.audited_this_run, 0)
        self.assertEqual(second.cases_audited, first.cases_audited)
        self.assertTrue(second.passed)

    def test_a_newer_outcome_brings_its_case_back_for_audit(self):
        audit_incremental(self.path, self.recorded.case_ids, self.state)
        target = sorted(self.recorded.case_ids)[0]
        self._settle_again(target)
        report = audit_incremental(self.path, self.recorded.case_ids, self.state)
        self.assertEqual(report.audited_this_run, 1)
        self.assertEqual(report.cases_audited, tuple(sorted(self.recorded.case_ids)))
        self.assertTrue(report.passed)

    def test_a_new_case_is_audited_in_the_tick_it_arrives(self):
        audit_incremental(self.path, self.recorded.case_ids, self.state)
        arriving = (*self.recorded.case_ids, "case_with_never_recorded")
        report = audit_incremental(self.path, arriving, self.state)
        self.assertEqual(report.audited_this_run, 1)
        self.assertFalse(report.passed)
        self.assertIn("case_with_never_recorded: case case_with_never_recorded is not in the store", report.violations)

    def test_a_violation_is_reported_until_its_case_is_replayed(self):
        bad = mutated(leaky_cutoff)
        path = rebuild(bad, self.root / "bad.db")
        state = self.root / "bad-state.json"
        first = audit_incremental(path, bad.case_ids, state)
        self.assertFalse(first.passed)
        second = audit_incremental(path, bad.case_ids, state)
        self.assertEqual(second.audited_this_run, 0)
        self.assertFalse(second.passed)
        self.assertEqual(second.violations, first.violations)

    def test_a_full_pass_covers_everything_and_stamps_itself(self):
        audit_incremental(self.path, self.recorded.case_ids, self.state)
        full = audit_incremental(self.path, self.recorded.case_ids, self.state, full=True)
        self.assertEqual(full.audited_this_run, len(self.recorded.case_ids))
        self.assertIsNotNone(full.last_full_pass)
        later = audit_incremental(self.path, self.recorded.case_ids, self.state)
        self.assertEqual(later.audited_this_run, 0)
        self.assertEqual(later.last_full_pass, full.last_full_pass)

    def test_an_unreadable_state_costs_time_and_not_coverage(self):
        self.state.write_text("{not json", encoding="utf-8")
        report = audit_incremental(self.path, self.recorded.case_ids, self.state)
        self.assertEqual(report.audited_this_run, len(self.recorded.case_ids))
        self.assertEqual(report.cases_audited, tuple(sorted(self.recorded.case_ids)))

    def test_the_state_file_holds_every_revision_it_audited(self):
        report = audit_incremental(self.path, self.recorded.case_ids, self.state)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(sorted(state["revisions"]), list(report.cases_audited))
        self.assertEqual(state["version"], 1)
        self.assertEqual(state["violations"], {})

    def test_the_command_reports_the_same_verdict_and_its_increment(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = audit_main(["--store", str(self.path), "--state", str(self.state)])
        self.assertEqual(code, 0)
        self.assertIn("audit\tcases\t2\tviolations\t0\tpassed\ttrue", out.getvalue())
        self.assertIn("audited_this_tick\t2", out.getvalue())
        self.assertIn("last_full_pass\t2026", out.getvalue())
