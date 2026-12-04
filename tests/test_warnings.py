"""Warnings are append-only rows at three stages, and a case read unions them."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from types import SimpleNamespace
from pathlib import Path

from prior import Prior
from prior.core.models import Outcome, warning_id
from prior.replay import _warn, replay
from prior.sdk.models import RecallResult, RuleHit
from prior.store.sqlite import SETTLE_NO_ATTRIBUTION, Store
from tests.prior_factory import AGENT, MINT, SYMBOL, case, claimed, rule, utc

ROOT = Path(__file__).resolve().parents[1]
WHEN = utc(2026, 12, 1, 12, 0, 0)
RULE = "rv_gate"


class WarningTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "prior.db"
        self.prior = Prior.local(self.path)
        self.addCleanup(self.prior.close)
        self.store = self.prior._store

    def _record_without_prices(self, case_id: str = "case_dec") -> str:
        receipt = self.prior.record(
            "buy",
            agent_id=AGENT,
            synthetic=True,
            instrument={"mint": MINT, "symbol": SYMBOL, "venue": "fixture"},
            facts={"top10_holders_pct": 80},
            size_usd=50.0,
            kind="spot",
            arm="prior",
            seen_at=WHEN,
            decided_at=WHEN,
            recorded_at=WHEN + timedelta(seconds=1),
        )
        self.assertTrue(receipt.accepted, receipt.error)
        return receipt.trace_id if False else receipt.id  # type: ignore[attr-defined]

    def _cite(self, handle: str, rule_id: str) -> RecallResult:
        return RecallResult(
            trace_id="tr_fixture",
            cutoff=WHEN,
            decision_hint="proceed",
            rules=[RuleHit(handle=handle, id=rule_id, known_at=WHEN)],
        )

    def _record_with_prices(self, case_id: str = "case_clean", *, recalled=None) -> str:
        receipt = self.prior.record(
            "buy",
            agent_id=AGENT,
            synthetic=True,
            instrument={"mint": MINT, "symbol": SYMBOL, "venue": "fixture"},
            facts={"top10_holders_pct": 80, "price_usd": 1.0, "sol_price_usd": 100.0},
            recall=self._cite("R-1", recalled) if recalled else None,
            size_usd=50.0,
            kind="spot",
            arm="prior",
            seen_at=WHEN,
            decided_at=WHEN,
            recorded_at=WHEN + timedelta(seconds=1),
        )
        self.assertTrue(receipt.accepted, receipt.error)
        return receipt.id  # type: ignore[attr-defined]

    def _settle(self, case_id: str, *, attribution: object | None = None, when=None) -> None:
        at = WHEN + timedelta(hours=1) if when is None else when
        self.store.record_outcome(
            Outcome(
                case_id=case_id,
                version=1,
                settled_at=at,
                label="loss",
                pnl_pct=-2,
                known_at=at,
                attribution=attribution,  # type: ignore[arg-type]
                synthetic=True,
                inputs=(case_id,),
            )
        )

    def test_a_record_without_prices_writes_one_warning_per_missing_price(self) -> None:
        case_id = self._record_without_prices()
        warnings = self.store.case_warnings(case_id)
        self.assertEqual([item.stage for item in warnings], ["record", "record"])
        texts = [item.text for item in warnings]
        self.assertIn("missing price_usd; settlement and attribution need it", texts)
        self.assertIn("missing sol_price_usd; settlement and attribution need it", texts)
        self.assertEqual(
            sorted(item.id for item in warnings),
            sorted(warning_id(case_id, "record", text) for text in texts),
        )
        self.assertEqual({item.known_at for item in warnings}, {WHEN + timedelta(seconds=1)})

    def test_a_priced_record_writes_no_record_warning(self) -> None:
        case_id = self._record_with_prices()
        self.assertEqual(self.store.case_warnings(case_id), ())

    def test_settling_without_attribution_writes_a_settle_warning(self) -> None:
        case_id = self._record_with_prices()
        self._settle(case_id)
        warnings = self.store.case_warnings(case_id)
        self.assertEqual([item.stage for item in warnings], ["settle"])
        self.assertEqual(warnings[0].text, SETTLE_NO_ATTRIBUTION)
        self.assertEqual(warnings[0].id, warning_id(case_id, "settle", SETTLE_NO_ATTRIBUTION))

    def test_settling_with_attribution_writes_no_settle_warning(self) -> None:
        from prior.core.models import Attribution

        case_id = self._record_with_prices()
        self._settle(case_id, attribution=Attribution(benchmark="SOL", benchmark_return_pct=0, excess_return_pct=-2))
        self.assertEqual(self.store.case_warnings(case_id), ())

    def test_a_case_read_unions_record_settle_and_replay_warnings(self) -> None:
        case_id = self._record_with_prices(recalled="rv_ghost")
        self._settle(case_id)
        audit = replay(self.store, case_id, now=WHEN + timedelta(hours=2))
        self.assertFalse(audit.passed)
        stages = [item.stage for item in self.store.case_warnings(case_id)]
        self.assertEqual(stages, ["settle", "replay"])
        read_at = WHEN + timedelta(hours=3)
        view = self.store.get_case(case_id, read_at)
        self.assertIsNotNone(view)
        texts = list(view.warnings)
        self.assertIn(SETTLE_NO_ATTRIBUTION, texts)
        self.assertTrue(any("not in storage" in text for text in texts))
        self.assertEqual([item.stage for item in self.store.case_warnings(case_id)], stages)
        listed = self.store.cases(read_at)
        self.assertEqual(len(listed), 1)
        self.assertEqual(list(listed[0].warnings), texts)

    def _seed_rule(self) -> None:
        self.store.record_case(case("case_ev", WHEN - timedelta(days=2)))
        self.store.record_rule(rule(RULE, WHEN - timedelta(days=1), ("case_ev",)))

    def test_a_clean_replay_writes_no_replay_warning(self) -> None:
        self._seed_rule()
        clean = self.prior.record(
            case("case_core_clean", WHEN, facts={"top10_holders_pct": 80, "price_usd": 1.0})
        )
        self.assertEqual([item.id for item in clean.recalled.retrieved], [RULE])
        before = self.store.case_warnings(clean.id)
        audit = replay(self.store, clean.id, now=WHEN + timedelta(hours=2))
        self.assertTrue(audit.passed, audit.violations)
        self.assertEqual(self.store.case_warnings(clean.id), before)

    def test_a_tampered_replay_writes_exactly_one_replay_warning(self) -> None:
        tampered = self.prior.record(
            case("case_core_tampered", WHEN, facts={"top10_holders_pct": 80, "price_usd": 1.0}, recalled=claimed("rv_ghost", WHEN))
        )
        replay(self.store, tampered.id, now=WHEN + timedelta(hours=2))
        replay(self.store, tampered.id, now=WHEN + timedelta(hours=2))
        case_id = tampered.id
        warnings = [item for item in self.store.case_warnings(case_id) if item.stage == "replay"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("rv_ghost", warnings[0].text)
        self.assertEqual(warnings[0].known_at, WHEN + timedelta(hours=2))
        self.assertTrue(warnings[0].synthetic)

    def test_a_store_without_append_warning_is_left_unwritten(self) -> None:
        class ReadOnly:
            def decision_record(self, case_id: str):
                return SimpleNamespace(synthetic=True)

        self.assertIsNone(_warn(ReadOnly(), "case_x", ["retrieval set does not match"], WHEN))
        self.assertIsNone(_warn(object(), "case_x", [], None))

    def test_cli_cases_show_prints_the_warnings(self) -> None:
        case_id = self._record_without_prices()
        self._settle(case_id)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        result = subprocess.run(
            [sys.executable, "-m", "prior", "cases", "show", case_id, "--json", "--db", str(self.path)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertIn("missing price_usd; settlement and attribution need it", payload["warnings"])
        self.assertIn(SETTLE_NO_ATTRIBUTION, payload["warnings"])
