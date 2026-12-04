"""The finder's moments: a split instant that lost, a loosened rule, and the reasons it cannot name a refuser."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path

from prior.core.models import Attribution, Instrument
from prior.store import Store

from scripts.demo.find_moments import (
    LIVE_REASON,
    REPLAY_REASON,
    UNNAMED,
    Findings,
    as_dict,
    collect,
    live_scan,
    loosened,
    main,
    render,
    replay_scan,
)
from tests.prior_factory import AGENT, case, outcome, rule, utc

NOW = utc(2026, 12, 6)
WHEN = utc(2026, 12, 1)
SETTLED = WHEN + timedelta(hours=24)
LATER = SETTLED + timedelta(hours=1)


def decided(case_id: str, action: str, arm: str, *, when=WHEN, kind="spot", market="mint-momo", symbol="MOMO"):
    return case(case_id, when, action=action).model_copy(
        update={
            "arm": arm,
            "kind": kind,
            "instrument": Instrument(mint=market, symbol=symbol, market_id=market),
        }
    )


def settled(case_id: str, *, label: str = "loss", pnl: float | None = -31.4):
    return outcome(case_id, SETTLED, label=label).model_copy(
        update={
            "pnl_pct": pnl,
            "attribution": Attribution(
                benchmark="solana",
                benchmark_return_pct=-2.0,
                excess_return_pct=None if pnl is None else pnl + 2.0,
                decision_return_pct=pnl,
            ),
        }
    )


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="prior-moments-")))
        self.path = self.root / "live.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)

    def write(self, cases, outcomes=()) -> None:
        for item in cases:
            self.store.record_case(item)
        for item in outcomes:
            self.store.record_outcome(item)


class LiveMomentTests(StoreCase):
    def test_a_prior_skip_beside_a_baseline_take_that_lost_is_a_moment(self):
        self.write(
            (
                decided("case_with_momo", "skip", "prior"),
                decided("case_without_momo", "buy", "no_memory"),
            ),
            (settled("case_without_momo"),),
        )
        (scan,) = (live_scan(self.store, now=NOW),)
        self.assertEqual((scan.skips, scan.takes, scan.losses), (1, 1, 1))
        self.assertEqual(scan.reason, LIVE_REASON)
        (moment,) = scan.moments
        self.assertEqual(moment.source, "live")
        self.assertEqual(moment.agent_id, AGENT)
        self.assertEqual(moment.symbol, "MOMO")
        self.assertEqual(moment.market, "mint-momo")
        self.assertEqual(moment.decided_at, WHEN)
        self.assertEqual(moment.skip_case_id, "case_with_momo")
        self.assertEqual(moment.take_case_id, "case_without_momo")
        self.assertEqual(moment.take_action, "buy")
        self.assertEqual(moment.label, "loss")
        self.assertEqual(moment.take_pct, -31.4)
        self.assertEqual(moment.excess_pct, -29.4)
        self.assertIsNone(moment.refuser)
        self.assertEqual(moment.evidence, ())

    def test_a_take_that_settled_flat_is_not_a_moment(self):
        self.write(
            (
                decided("case_with_momo", "skip", "prior"),
                decided("case_without_momo", "buy", "no_memory"),
            ),
            (settled("case_without_momo", label="flat", pnl=0.1),),
        )
        scan = live_scan(self.store, now=NOW)
        self.assertEqual((scan.takes, scan.losses, scan.moments), (1, 0, ()))

    def test_two_skips_at_one_instant_are_not_a_take(self):
        self.write(
            (
                decided("case_with_momo", "skip", "prior"),
                decided("case_without_momo", "skip", "no_memory"),
            ),
            (settled("case_without_momo", label="dump_avoided", pnl=None),),
        )
        scan = live_scan(self.store, now=NOW)
        self.assertEqual((scan.skips, scan.takes, scan.losses), (1, 0, 0))

    def test_a_bet_that_resolved_against_the_baseline_is_a_moment(self):
        self.write(
            (
                decided("case_with_race", "skip", "prior", kind="prediction", market="mkt_1", symbol="Race"),
                decided("case_without_race", "bet_yes", "no_memory", kind="prediction", market="mkt_1", symbol="Race"),
            ),
            (settled("case_without_race", label="resolved_no", pnl=-100.0),),
        )
        (moment,) = live_scan(self.store, now=NOW).moments
        self.assertEqual((moment.take_action, moment.label, moment.take_pct), ("bet_yes", "resolved_no", -100.0))

    def test_a_bet_that_resolved_for_the_baseline_is_not_a_moment(self):
        self.write(
            (
                decided("case_with_race", "skip", "prior", kind="prediction", market="mkt_1", symbol="Race"),
                decided("case_without_race", "bet_yes", "no_memory", kind="prediction", market="mkt_1", symbol="Race"),
            ),
            (settled("case_without_race", label="resolved_yes", pnl=90.0),),
        )
        self.assertEqual(live_scan(self.store, now=NOW).moments, ())

    def test_a_store_with_no_split_reports_the_pairing_it_did_see(self):
        self.write(
            (
                decided("case_with_momo", "skip", "prior"),
                decided("case_without_momo", "skip", "no_memory"),
            ),
            (settled("case_without_momo", label="dump_avoided", pnl=None),),
        )
        scan = live_scan(self.store, now=NOW)
        self.assertEqual((scan.skips, scan.takes, scan.losses), (1, 0, 0))
        self.assertIn("0 of 0 baseline takes settled a loss, across 1 Prior skips", render(self.findings(scan)))

    def findings(self, *scans):
        return Findings(as_of=NOW, live=tuple(scans), replay=(), loosened=())


class ReplayMomentTests(StoreCase):
    def report(self, *, treatment_skips: int, changes=()) -> dict:
        return {
            "agents": [
                {
                    "agent_id": "ag_replay_spot",
                    "arms": [
                        {"name": "no_memory", "skip_count": 0},
                        {"name": "prior", "skip_count": treatment_skips},
                    ],
                    "changes": list(changes),
                }
            ]
        }

    def change(self, case_id: str) -> dict:
        return {"case_id": case_id, "decided_at": "2026-12-01T00:00:00Z", "outcome": "loss", "excess_pct": -12.0}

    def test_a_reconciled_change_that_lost_is_a_moment_without_a_named_refuser(self):
        self.write((decided("case_replay_momo", "buy", None),), (settled("case_replay_momo"),))
        scan = replay_scan(self.store, self.report(treatment_skips=1, changes=(self.change("case_replay_momo"),)), where="report.json")
        self.assertEqual((scan.skips, scan.takes, scan.losses, scan.unnamed), (1, 1, 1, 1))
        self.assertEqual(scan.reason, REPLAY_REASON)
        (moment,) = scan.moments
        self.assertEqual(moment.source, "replay")
        self.assertIsNone(moment.skip_case_id)
        self.assertEqual(moment.take_case_id, "case_replay_momo")
        self.assertEqual(moment.take_pct, -31.4)
        self.assertIsNone(moment.refuser)

    def test_a_skip_gap_the_changes_do_not_match_is_refused_not_guessed(self):
        self.write((decided("case_replay_momo", "buy", None),), (settled("case_replay_momo"),))
        scan = replay_scan(self.store, self.report(treatment_skips=3, changes=(self.change("case_replay_momo"),)), where="report.json")
        self.assertEqual(scan.moments, ())
        self.assertIn("1 changes against a skip gap of 3", scan.note or "")

    def test_a_report_that_carries_the_refusal_names_it_and_its_evidence(self):
        self.write((decided("case_replay_momo", "buy", None),), (settled("case_replay_momo"),))
        change = self.change("case_replay_momo") | {
            "attribution": {"refused_by": "rule:R-thin", "refusal_evidence": ["case_replay_prior"]}
        }
        scan = replay_scan(self.store, self.report(treatment_skips=1, changes=(change,)), where="report.json")
        self.assertEqual((scan.unnamed, scan.reason), (0, None))
        (moment,) = scan.moments
        self.assertEqual((moment.refuser, moment.evidence), ("rule:R-thin", ("case_replay_prior",)))

    def test_a_report_without_the_refusal_says_it_was_not_recorded(self):
        self.write((decided("case_replay_momo", "buy", None),), (settled("case_replay_momo"),))
        scan = replay_scan(self.store, self.report(treatment_skips=1, changes=(self.change("case_replay_momo"),)), where="report.json")
        text = render(Findings(as_of=NOW, live=(), replay=(scan,), loosened=()))
        self.assertIn(f"1 of those rows are {UNNAMED}", text)

    def test_an_agent_the_arms_agree_on_is_quiet(self):
        self.write((decided("case_replay_momo", "buy", None),), (settled("case_replay_momo"),))
        scan = replay_scan(self.store, self.report(treatment_skips=0), where="report.json")
        self.assertEqual((scan.skips, scan.note, scan.reason), (0, None, None))

    def test_a_change_whose_case_is_not_a_take_is_skipped_with_its_reason(self):
        self.write((decided("case_replay_momo", "skip", None),), (settled("case_replay_momo", label="dump_avoided", pnl=None),))
        scan = replay_scan(self.store, self.report(treatment_skips=1, changes=(self.change("case_replay_momo"),)), where="report.json")
        self.assertEqual(scan.moments, ())
        self.assertIn("the take is skip", scan.note or "")


class LoosenedTests(StoreCase):
    def test_a_loose_rule_version_cites_the_runner_it_missed(self):
        self.write(
            (decided("case_with_runner", "skip", "prior"),),
            (settled("case_with_runner", label="runner_missed", pnl=140.0),),
        )
        self.store.record_rule(
            rule("rv_thin_loose", LATER, ("case_with_runner",), handle="R-thin-loose", value=45)
        )
        (found,) = loosened(self.store, now=NOW)
        self.assertEqual(found.handle, "R-thin-loose")
        self.assertEqual(found.refuser, "rule:R-thin")
        self.assertEqual(found.evidence, ("case_with_runner",))
        self.assertEqual(found.effect["type"], "skip")
        (missed,) = found.misses
        self.assertEqual((missed.case_id, missed.label, missed.settled_pct), ("case_with_runner", "runner_missed", 140.0))
        text = render(
            collect(stores=(self.path,), now=NOW, report_path=None)
        )
        self.assertIn("rule:R-thin\tR-thin-loose", text)
        self.assertIn("case_with_runner", text)

    def test_a_store_without_a_loose_rule_says_so(self):
        self.assertEqual(loosened(self.store, now=NOW), ())
        text = render(collect(stores=(self.path,), now=NOW, report_path=None))
        self.assertIn("no skip has been loosened yet", text)


class RenderTests(StoreCase):
    def test_the_json_carries_every_moment_and_the_unnamed_reason(self):
        self.write(
            (
                decided("case_with_momo", "skip", "prior"),
                decided("case_without_momo", "buy", "no_memory"),
            ),
            (settled("case_without_momo"),),
        )
        findings = collect(stores=(self.path,), now=NOW, report_path=None)
        payload = as_dict(findings)
        self.assertEqual(payload["attribution"], "Data by Coingecko API")
        self.assertEqual(payload["as_of"], "2026-12-06T00:00:00Z")
        (live,) = payload["live"]
        self.assertEqual((live["skips"], live["takes"], live["losses"]), (1, 1, 1))
        (moment,) = live["moments"]
        self.assertEqual(moment["refuser"], UNNAMED)
        self.assertEqual(moment["decided_at"], "2026-12-01T00:00:00Z")
        self.assertEqual(json.loads(json.dumps(payload))["loosened"], [])

    def test_the_cli_prints_a_row_per_moment_and_the_read_instant(self):
        self.write(
            (
                decided("case_with_momo", "skip", "prior"),
                decided("case_without_momo", "buy", "no_memory"),
            ),
            (settled("case_without_momo"),),
        )
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["--store", str(self.path), "--no-replay", "--now", "2026-12-06T00:00:00Z"]), 0)
        text = out.getvalue()
        self.assertIn("read at 2026-12-06T00:00:00Z", text)
        self.assertIn("case_with_momo/case_without_momo", text)
        self.assertIn("loss", text.split("cases")[1])
        self.assertIn("-31.40", text)

    def test_a_missing_store_is_a_clear_refusal(self):
        with self.assertRaises(SystemExit) as raised, redirect_stdout(io.StringIO()):
            main(["--store", str(self.root / "absent.db"), "--no-replay"])
        self.assertIn("no store at", str(raised.exception))
