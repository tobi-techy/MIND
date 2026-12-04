"""Spec 5.2 gate statistics hold a proposal to samples, clusters, and its family."""

from __future__ import annotations

import unittest
from datetime import timedelta

from prior.core.models import Attribution, Case, Outcome
from prior.services.gate_stats import (
    FDR_Q,
    MIN_EFFECTIVE,
    Gate,
    benjamini_hochberg_q,
    split,
    stats,
    text_contradicts,
)
from tests.prior_factory import case, utc

WHEN = utc(2026, 11, 1, 12, 0, 0)
CONDITION = {"all": [{"fact": "top10_holders_pct", "op": ">=", "value": 70}]}
TEXT = "skip when top10_holders_pct >= 70"


def _slot(index: int) -> int:
    """A liquidity whose banded value is its own, so each slot is its own situation."""

    return (1 + index % 9) * 10 ** (3 + index // 9)


def _settled(item: Case, *, excess: float, known_day: int, label: str = "loss", luck: str = "unclear") -> Outcome:
    return Outcome(
        case_id=item.id,
        version=1,
        settled_at=WHEN + timedelta(days=known_day, hours=2),
        settled_by="manual",
        label=label,
        known_at=WHEN + timedelta(days=known_day, hours=2),
        attribution=Attribution(
            benchmark="SOL",
            benchmark_return_pct=-1,
            excess_return_pct=excess,
            decision_quality=excess / 100,
            luck_flag=luck,
        ),
        synthetic=True,
        inputs=(item.id,),
        status="settled",
    )


def _case(
    case_id: str,
    *,
    slot: int = 0,
    top10: int = 70,
    excess: float = -5.0,
    known_day: int = 0,
    label: str = "loss",
    luck: str = "unclear",
) -> Case:
    facts = {"top10_holders_pct": top10, "liquidity_usd": _slot(slot), "price_usd": 1}
    item = case(case_id, WHEN, facts=facts)
    return item.model_copy(update={"outcome": _settled(item, excess=excess, known_day=known_day, label=label, luck=luck)})


def _history(losses: int, wins: int) -> tuple[list[Case], list[Case]]:
    """`losses` negative cases first in knowledge time, then `wins` positive ones."""

    cases = [_case(f"case_loss_{index}", slot=index, excess=-5, known_day=index) for index in range(losses)]
    cases += [
        _case(f"case_win_{index}", slot=losses + index, top10=30, excess=3, known_day=losses + index, label="win")
        for index in range(wins)
    ]
    return cases, [item for item in cases if item.id.startswith("case_loss_")]


class SplitTest(unittest.TestCase):
    """Gap one: the holdout is the newest quarter by when the outcome was known."""

    def test_the_newest_quarter_by_known_at_is_the_holdout(self) -> None:
        cases, _ = _history(40, 0)
        train, holdout = split(cases)
        self.assertEqual(len(train), 30)
        self.assertEqual(len(holdout), 10)
        self.assertEqual([item.id for item in holdout], [f"case_loss_{index}" for index in range(30, 40)])

    def test_the_split_reads_knowledge_time_not_decision_time(self) -> None:
        cases, _ = _history(40, 0)
        decided_backwards = [
            item.model_copy(update={"decided_at": WHEN + timedelta(days=39 - index)})
            for index, item in enumerate(cases)
        ]
        train, holdout = split(decided_backwards)
        self.assertEqual([item.id for item in train], [f"case_loss_{index}" for index in range(30)])
        self.assertEqual([item.id for item in holdout], [f"case_loss_{index}" for index in range(30, 40)])

    def test_a_holdout_too_thin_to_speak_collapses_into_train(self) -> None:
        cases, _ = _history(12, 0)
        train, holdout = split(cases)
        self.assertEqual(train, tuple(cases))
        self.assertEqual(holdout, ())


class ClusterWeightTest(unittest.TestCase):
    """Gap two: a crowded situation is one sample, and a lucky outcome is half."""

    def test_one_situation_repeated_does_not_weigh_ten_times(self) -> None:
        cases = [_case(f"case_repeat_{index}", excess=-30, known_day=index) for index in range(10)]
        cases.append(_case("case_other", slot=1, excess=-3, known_day=10))
        found = stats(cases)
        self.assertEqual(found.n, 11)
        self.assertEqual(found.fired, 11)
        self.assertAlmostEqual(found.n_effective, 2.0)
        self.assertAlmostEqual(found.mean_edge or 0.0, -16.5)

    def test_a_lucky_outcome_weighs_half_an_ordinary_one(self) -> None:
        cases = [_case(f"case_repeat_{index}", excess=-30, known_day=index) for index in range(9)]
        cases.append(_case("case_lucky", excess=-30, known_day=9, luck="good_decision_bad_outcome"))
        found = stats(cases)
        self.assertAlmostEqual(found.n_effective, 0.95)

    def test_an_interval_over_one_cluster_keeps_the_negative_edge(self) -> None:
        cases = [_case(f"case_repeat_{index}", excess=-5, known_day=index) for index in range(8)]
        found = stats(cases)
        self.assertEqual((found.ci_low, found.ci_high), (-5.0, -5.0))
        self.assertFalse(found.crosses_zero)

    def test_an_interval_over_a_mixed_set_includes_zero(self) -> None:
        cases = [_case(f"case_loss_{index}", excess=-10, known_day=index) for index in range(6)]
        cases += [
            _case(f"case_win_{index}", top10=30, excess=10, known_day=6 + index, label="win")
            for index in range(6)
        ]
        found = stats(cases)
        self.assertIsNotNone(found.mean_edge)
        self.assertAlmostEqual(found.mean_edge, 0.0)
        self.assertTrue(found.crosses_zero)


class GateTest(unittest.TestCase):
    """Gaps three to five: the floor, the family correction, and the text."""

    def test_a_candidate_can_clear_the_holdout_and_the_floor(self) -> None:
        cases, fired = _history(20, 40)
        gate = Gate(cases, now=WHEN)
        self.assertEqual(len(gate.holdout), 15)
        gate.consider(CONDITION, text=TEXT, evidence=tuple(fired), handle="R-wide", fired=fired)
        screen = gate.screened()[0]
        self.assertEqual(screen.rejected, ())
        self.assertGreaterEqual(screen.stats.n_effective, MIN_EFFECTIVE)
        self.assertEqual(gate.accepted(), (screen,))

    def test_fewer_than_fifteen_effective_samples_is_rejected(self) -> None:
        cases, _ = _history(20, 40)
        narrow = [_case(f"case_narrow_{index}") for index in range(6)]
        gate = Gate(cases, now=WHEN)
        gate.consider(CONDITION, text=TEXT, evidence=tuple(narrow), handle="R-narrow", fired=narrow)
        screen = gate.screened()[0]
        self.assertIn("n_effective", screen.rejected)
        self.assertNotIn("interval", screen.rejected)
        self.assertEqual(gate.accepted(), ())

    def test_the_interval_must_stay_off_zero(self) -> None:
        cases = [_case(f"case_loss_{index}", excess=-10, known_day=index) for index in range(6)]
        cases += [
            _case(f"case_win_{index}", top10=30, excess=10, known_day=6 + index, label="win")
            for index in range(6)
        ]
        gate = Gate(cases, now=WHEN)
        gate.consider(CONDITION, text=TEXT, evidence=tuple(cases), handle="R-mixed", fired=cases)
        screen = gate.screened()[0]
        self.assertTrue(screen.stats.crosses_zero)
        self.assertIn("interval", screen.rejected)
        self.assertEqual(gate.accepted(), ())

    def test_the_correction_can_only_make_the_gate_stricter(self) -> None:
        cases, _ = _history(4, 0)
        alone = Gate(cases, now=WHEN)
        alone.consider(CONDITION, text=TEXT, evidence=tuple(cases), handle="R-solo")
        screen = alone.screened()[0]
        self.assertAlmostEqual(screen.p_value or 0.0, 0.0625)
        self.assertAlmostEqual(screen.q_value or 0.0, 0.0625)
        self.assertLessEqual(screen.q_value or 1.0, FDR_Q)
        self.assertNotIn("fdr", screen.rejected)
        self.assertEqual(alone.accepted(), (screen,))

        family = Gate(cases, now=WHEN)
        for handle, size in (("R-one", 4), ("R-two", 2), ("R-three", 1)):
            family.consider(CONDITION, text=TEXT, evidence=tuple(cases[:size]), handle=handle, fired=cases[:size])
        screens = family.screened()
        self.assertEqual([screen.handle for screen in screens], ["R-one", "R-two", "R-three"])
        self.assertEqual([screen.p_value for screen in screens], [0.0625, 0.25, 0.5])
        self.assertEqual([screen.q_value for screen in screens], [0.1875, 0.375, 0.5])
        for screen in screens:
            self.assertGreater(screen.q_value or 0.0, FDR_Q)
            self.assertIn("fdr", screen.rejected)
        self.assertEqual(family.accepted(), ())

    def test_a_loosening_is_judged_outside_the_discovery_family(self) -> None:
        cases, _ = _history(4, 0)
        gate = Gate(cases, now=WHEN)
        for handle, size in (("R-one", 4), ("R-two", 2), ("R-three", 1)):
            gate.consider(CONDITION, text=TEXT, evidence=tuple(cases[:size]), handle=handle, fired=cases[:size])
        gate.consider(CONDITION, text=TEXT, evidence=tuple(cases), handle="R-loose", family=False)
        screens = gate.screened()
        self.assertEqual(screens[0].q_value, 0.1875)
        self.assertIsNone(screens[3].q_value)
        self.assertNotIn("fdr", screens[3].rejected)
        self.assertEqual([screen.handle for screen in gate.accepted()], ["R-loose"])

    def test_text_that_restates_the_condition_passes(self) -> None:
        self.assertFalse(text_contradicts(TEXT, CONDITION))
        self.assertFalse(text_contradicts("skip when top10_holders_pct at least 70", CONDITION))
        self.assertFalse(text_contradicts("injected", CONDITION))
        self.assertFalse(text_contradicts("skip when top10_holders_pct is high", CONDITION))

    def test_text_that_states_another_threshold_is_rejected(self) -> None:
        self.assertTrue(text_contradicts("skip when top10_holders_pct >= 90", CONDITION))
        self.assertTrue(text_contradicts("skip when top10_holders_pct >= 69.5", CONDITION))
        self.assertTrue(text_contradicts("skip when liquidity_usd >= 20000", CONDITION))

    def test_a_text_contradiction_keeps_a_candidate_out_of_the_gate(self) -> None:
        cases, fired = _history(20, 40)
        gate = Gate(cases, now=WHEN)
        gate.consider(
            CONDITION,
            text="skip when top10_holders_pct >= 90",
            evidence=tuple(fired),
            handle="R-said-90",
        )
        screen = gate.screened()[0]
        self.assertIn("text", screen.rejected)
        self.assertEqual(gate.accepted(), ())


class CorrectionTest(unittest.TestCase):
    """Benjamini-Hochberg across the discovery family, in the order it came in."""

    def test_the_step_up_holds_the_order_of_the_p_values(self) -> None:
        self.assertEqual(benjamini_hochberg_q([]), [])
        self.assertEqual(benjamini_hochberg_q([0.0625]), [0.0625])
        self.assertEqual(benjamini_hochberg_q([0.0625, 0.5, 0.5]), [0.1875, 0.5, 0.5])
        self.assertEqual(benjamini_hochberg_q([0.5, 0.0625, 0.5]), [0.5, 0.1875, 0.5])


if __name__ == "__main__":
    unittest.main()
