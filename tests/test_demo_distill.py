"""The distillation step runs the gate and writes only what it accepts."""

from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from prior.core.errors import PriorError
from prior.core.models import Attribution, Outcome, RuleEffect, RuleVersion
from prior.services.consolidate import MIN_EVIDENCE, ConsolidationResult
from prior.store.sqlite import Store
from scripts.demo.distill import as_dict, distill, main, render
from tests.prior_factory import AGENT, case, utc

WHEN = utc(2026, 11, 1, 12, 0, 0)
BENCHMARK = -1.0
CUTOFF = utc(2026, 12, 4, 9, 46, 0)
FACT = "top10_holders_pct"


def _settled(case_id: str, when: datetime, *, excess: float = -12.0, status: str = "settled") -> Outcome:
    return Outcome(
        case_id=case_id,
        version=1,
        settled_at=when + timedelta(minutes=1),
        settled_by="manual",
        label="loss",
        known_at=when + timedelta(minutes=1),
        status=status,
        attribution=Attribution(
            benchmark="SOL",
            benchmark_return_pct=BENCHMARK,
            excess_return_pct=excess,
            decision_return_pct=excess + BENCHMARK,
            decision_quality=excess / 100,
        ),
        synthetic=True,
        inputs=(case_id,),
    )


def _losses(count: int) -> list:
    return [
        (
            case(
                f"case_loss_{index}",
                WHEN + timedelta(minutes=index),
                facts={FACT: 70, "price_usd": 1},
                action="buy",
            ),
            _settled(f"case_loss_{index}", WHEN + timedelta(minutes=index)),
        )
        for index in range(count)
    ]


def _store(self: unittest.TestCase) -> Store:
    directory = tempfile.TemporaryDirectory(prefix="prior-demo-distill-")
    self.addCleanup(directory.cleanup)
    store = Store(Path(directory.name) / "prior.db")
    self.addCleanup(store.close)
    return store


def _record(store: Store, pairs: list) -> None:
    for item, settled in pairs:
        store.record_case(item)
        store.record_outcome(settled)


class ScreenTests(unittest.TestCase):
    def test_a_screen_writes_no_rule_version_into_the_store(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        path = store.path
        before = len(store.rule_versions(CUTOFF))
        result = distill(path, now=CUTOFF, agent_id=AGENT)
        store_after = Store(path)
        self.addCleanup(store_after.close)
        self.assertEqual(len(store_after.rule_versions(CUTOFF)), before)
        self.assertEqual(result.mode, "screen")
        self.assertEqual(result.written, ())
        self.assertEqual(len(result.screens), MIN_EVIDENCE)
        self.assertTrue(result.passed)

    def test_the_screen_names_every_settled_case_and_its_excess(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        result = distill(store.path, now=CUTOFF, agent_id=AGENT)
        self.assertEqual(
            [screen.case_id for screen in result.screens],
            [f"case_loss_{index}" for index in range(MIN_EVIDENCE)],
        )
        self.assertTrue(all(screen.excess_return_pct == -12.0 for screen in result.screens))
        text = render(result)
        self.assertIn("case\tcase_loss_0\taction\tbuy\tlabel\tloss\texcess\t-12\tretrieved\tmissing", text)
        self.assertIn("considered\t8", text)
        self.assertIn("Data by Coingecko API", text)

    def test_the_screen_names_the_gate_that_made_the_proposal_and_its_p_and_q(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        result = distill(store.path, now=CUTOFF, agent_id=AGENT)
        (gate,) = result.gates
        self.assertEqual(gate.handle, "R-evidence")
        self.assertIsNotNone(gate.p_value)
        self.assertIsNotNone(gate.q_value)
        self.assertTrue(gate.accepted)
        self.assertEqual(gate.rejected, ())
        self.assertEqual([case.id for case in gate.evidence], [f"case_loss_{index}" for index in range(MIN_EVIDENCE)])
        text = render(result)
        self.assertIn(f"gate\tR-evidence\tp\t{gate.p_value:.6g}\tq\t{gate.q_value:.6g}", text)
        self.assertIn("accepted\ttrue\trejected\tnone", text)
        self.assertEqual(
            as_dict(result)["gates"],
            [
                {
                    "handle": "R-evidence",
                    "p_value": gate.p_value,
                    "q_value": gate.q_value,
                    "accepted": True,
                    "rejected": [],
                    "evidence": [f"case_loss_{index}" for index in range(MIN_EVIDENCE)],
                }
            ],
        )

    def test_an_agent_with_no_settled_case_screens_nothing(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        result = distill(store.path, now=CUTOFF, agent_id="ag_other")
        self.assertEqual(result.screens, ())
        self.assertEqual(result.proposals, ())
        self.assertEqual(result.candidates_tried, 0)


class FailureTests(unittest.TestCase):
    def test_a_store_that_is_not_there_is_an_error_and_creates_nothing(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="prior-demo-distill-")
        self.addCleanup(directory.cleanup)
        missing = Path(directory.name) / "absent.db"
        result = distill(missing, now=CUTOFF, agent_id=AGENT)
        self.assertFalse(result.passed)
        self.assertEqual(result.screens, ())
        self.assertEqual(result.proposals, ())
        (error,) = result.errors
        self.assertIn("not_found", error)
        self.assertIn(str(missing), error)
        self.assertIn(f"error\t{error}", render(result))
        self.assertFalse(missing.exists())

    def test_a_gate_that_raises_is_not_a_pass_and_exits_non_zero(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        printed = io.StringIO()
        with patch(
            "scripts.demo.distill.consolidate",
            side_effect=PriorError("store_unreadable", "the store will not open"),
        ):
            result = distill(store.path, now=CUTOFF, agent_id=AGENT)
            with redirect_stdout(printed):
                code = main(["--db", store.path, "--agent", AGENT, "--cutoff", CUTOFF.isoformat()])
        self.assertFalse(result.passed)
        self.assertIn("passed\tfalse", printed.getvalue())
        self.assertIn("error\tstore_unreadable: the store will not open", printed.getvalue())
        self.assertEqual(result.errors, ("store_unreadable: the store will not open",))
        self.assertEqual(result.conflicts, ())
        self.assertEqual(code, 1)
        self.assertEqual([rule.id for rule in store.rule_versions(CUTOFF)], [])

    def test_a_store_with_a_wal_screens_the_cases_it_holds(self) -> None:
        store = _store(self)
        keeper = sqlite3.connect(store.path)
        self.addCleanup(keeper.close)
        keeper.execute("PRAGMA journal_mode = WAL")
        keeper.commit()
        _record(store, _losses(MIN_EVIDENCE))
        self.assertGreater(Path(f"{store.path}-wal").stat().st_size, 0)

        result = distill(store.path, now=CUTOFF, agent_id=AGENT)

        self.assertTrue(result.passed)
        self.assertEqual(
            [screen.case_id for screen in result.screens],
            [f"case_loss_{index}" for index in range(MIN_EVIDENCE)],
        )
        (accepted,) = result.proposals
        self.assertEqual(accepted.version.status, "proposed")


class ProposalTests(unittest.TestCase):
    def test_the_gate_proposes_one_version_whose_evidence_is_the_screened_cases(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        result = distill(store.path, now=CUTOFF, agent_id=AGENT)
        (proposal,) = result.proposals
        self.assertEqual(proposal.version.handle, "R-evidence")
        self.assertEqual(proposal.version.status, "proposed")
        self.assertEqual(proposal.version.effect.type, "skip")
        self.assertEqual(
            proposal.version.evidence,
            tuple(screen.case_id for screen in result.screens),
        )
        self.assertFalse(proposal.written)
        self.assertEqual(proposal.detail, "accepted, not written")

    def test_write_mode_records_the_gate_return_and_a_rerun_keeps_it_once(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        first = distill(store.path, now=CUTOFF, agent_id=AGENT, write=True)
        (written,) = first.written
        self.assertEqual(written.status, "proposed")
        held = [rule for rule in store.rule_versions(CUTOFF) if rule.agent_id == AGENT]
        self.assertEqual([rule.id for rule in held], [written.id])

        second = distill(store.path, now=CUTOFF, agent_id=AGENT, write=True)
        self.assertEqual(second.written, ())
        self.assertEqual(second.proposals, ())
        (conflict,) = second.conflicts
        self.assertIn("conflict", conflict)
        self.assertIn(written.id, conflict)
        self.assertTrue(second.passed)
        self.assertEqual(len(store.rule_versions(CUTOFF)), len(held))

    def test_a_proposal_citing_an_unscreened_case_is_refused_and_writes_nothing(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        (accepted,) = distill(store.path, now=CUTOFF, agent_id=AGENT).proposals
        doctor = accepted.version.model_copy(
            update={"id": "rv_injected", "rule_id": "rule_injected", "evidence": ("case_not_screened",)}
        )
        doctored = ConsolidationResult(
            considered=tuple(store.cases(CUTOFF)),
            proposed=(doctor,),
            known_at=CUTOFF,
            candidates_tried=1,
        )
        with patch("scripts.demo.distill.consolidate", return_value=doctored):
            result = distill(store.path, now=CUTOFF, agent_id=AGENT, write=True)
        self.assertFalse(result.passed)
        self.assertEqual(
            result.violations,
            ("proposal rv_injected cites case_not_screened, which the gate did not screen",),
        )
        self.assertEqual(result.written, ())
        self.assertEqual([rule.id for rule in store.rule_versions(CUTOFF)], [])

    def test_the_json_reader_carries_the_same_reads(self) -> None:
        store = _store(self)
        _record(store, _losses(MIN_EVIDENCE))
        result = distill(store.path, now=CUTOFF, agent_id=AGENT)
        payload = as_dict(result)
        self.assertEqual(payload["considered"], MIN_EVIDENCE)
        self.assertEqual(payload["mode"], "screen")
        self.assertEqual(payload["rules"][0]["evidence"], [f"case_loss_{index}" for index in range(MIN_EVIDENCE)])
        self.assertEqual(payload["attribution"], "Data by Coingecko API")
