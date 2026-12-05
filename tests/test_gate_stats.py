"""Spec 5.2 gate statistics hold a proposal to samples, clusters, and its family."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from prior.core.models import (
    Attribution,
    Case,
    Outcome,
    Recalled,
    RetrievedItem,
    RuleEffect,
    RuleVersion,
)
from prior.services.consolidate import MIN_EVIDENCE, consolidate
from prior.services.gate_stats import (
    BLANKET_FRACTION,
    FDR_Q,
    HOLDOUT_FRACTION,
    HOLDOUT_MIN_EFFECTIVE,
    MIN_EFFECTIVE,
    REALIZED,
    SKIPPED,
    Gate,
    Screen,
    benjamini_hochberg_q,
    split,
    stats,
    text_contradicts,
)
from prior.store.sqlite import Store
from tests.prior_factory import AGENT, case, utc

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
            decision_return_pct=excess,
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
    """Gap one: a case's own id fixes its side, so a settled history never reshuffles."""

    def test_the_same_cases_split_the_same_way_twice(self) -> None:
        cases, _ = _history(60, 0)
        first_train, first_holdout = split(cases)
        second_train, second_holdout = split(list(reversed(cases)))
        self.assertEqual([item.id for item in first_train], [item.id for item in second_train])
        self.assertEqual([item.id for item in first_holdout], [item.id for item in second_holdout])

    def test_the_split_does_not_read_the_decision_time(self) -> None:
        cases, _ = _history(60, 0)
        decided_backwards = [
            item.model_copy(update={"decided_at": WHEN + timedelta(days=59 - index)})
            for index, item in enumerate(cases)
        ]
        train, holdout = split(cases)
        moved_train, moved_holdout = split(decided_backwards)
        self.assertEqual([item.id for item in moved_train], [item.id for item in train])
        self.assertEqual([item.id for item in moved_holdout], [item.id for item in holdout])

    def test_one_new_case_joins_one_side_and_moves_nothing(self) -> None:
        cases, _ = _history(60, 0)
        train, holdout = split(cases)
        before = {item.id: "train" for item in train} | {item.id: "holdout" for item in holdout}
        arrival = _case("case_arrival", slot=60, known_day=60)
        grown_train, grown_holdout = split([*cases, arrival])
        after = {item.id: "train" for item in grown_train} | {item.id: "holdout" for item in grown_holdout}
        self.assertEqual({case_id: after[case_id] for case_id in before}, before)
        self.assertIn(arrival.id, after)

    def test_the_holdout_is_a_fixed_fraction_of_the_ids(self) -> None:
        cases, _ = _history(400, 0)
        train, holdout = split(cases)
        self.assertFalse({item.id for item in train} & {item.id for item in holdout})
        self.assertAlmostEqual(len(holdout) / len(cases), HOLDOUT_FRACTION, delta=0.03)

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
        cases, fired = _history(60, 20)
        gate = Gate(cases, now=WHEN)
        self.assertGreaterEqual(len(gate.holdout), HOLDOUT_MIN_EFFECTIVE)
        self.assertLessEqual(len(fired), BLANKET_FRACTION * len(cases))
        gate.consider(CONDITION, text=TEXT, evidence=tuple(fired), handle="R-wide", fired=fired)
        screen = gate.screened()[0]
        self.assertEqual(screen.rejected, ())
        self.assertEqual(screen.stats.n_effective, 60)
        self.assertEqual(gate.accepted(), (screen,))

    def test_a_candidate_with_no_holdout_coverage_is_rejected(self) -> None:
        cases, _ = _history(60, 0)
        _, holdout = split(cases)
        held = {item.id for item in holdout}
        restated = [
            item.model_copy(
                update={
                    "snapshot": item.snapshot.model_copy(
                        update={"facts": {**item.snapshot.facts, "top10_holders_pct": 30}}
                    )
                }
            )
            if item.id in held
            else item
            for item in cases
        ]
        fired = [item for item in restated if item.id not in held]
        gate = Gate(restated, now=WHEN)
        gate.consider(CONDITION, text=TEXT, evidence=tuple(fired), handle="R-inside", fired=fired)
        screen = gate.screened()[0]
        self.assertIn("holdout_coverage", screen.rejected)
        self.assertEqual(gate.accepted(), ())

    def test_a_candidate_with_no_holdout_at_all_cannot_be_promoted(self) -> None:
        repeats = [_case(f"case_repeat_{index}", excess=-30, known_day=index) for index in range(10)]
        twins = [_case(f"case_twin_{index}", slot=1, excess=-30, known_day=10 + index) for index in range(10)]
        cases = [*repeats, *twins]
        gate = Gate(cases, now=WHEN)
        self.assertEqual(gate.holdout, ())
        gate.consider(CONDITION, text=TEXT, evidence=tuple(cases), handle="R-probe", fired=cases)
        screen = gate.screened()[0]
        self.assertAlmostEqual(screen.stats.n_effective, 2.0)
        self.assertIn("no_holdout", screen.rejected)
        self.assertEqual(gate.accepted(), ())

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
        cases, _ = _history(60, 0)
        alone = Gate(cases, now=WHEN)
        alone.consider(CONDITION, text=TEXT, evidence=tuple(cases[:4]), handle="R-one", fired=cases[:4])
        screen = alone.screened()[0]
        self.assertAlmostEqual(screen.p_value or 0.0, 0.0625)
        self.assertAlmostEqual(screen.q_value or 0.0, 0.0625)
        self.assertLessEqual(screen.q_value or 1.0, FDR_Q)
        self.assertNotIn("fdr", screen.rejected)

        family = Gate(cases, now=WHEN)
        for handle, size in (("R-one", 4), ("R-two", 2), ("R-three", 1)):
            family.consider(CONDITION, text=TEXT, evidence=tuple(cases[:size]), handle=handle, fired=cases[:size])
        screens = family.screened()
        self.assertEqual([screen.handle for screen in screens], ["R-one", "R-two", "R-three"])
        self.assertEqual([screen.p_value for screen in screens], [0.0625, 0.25, 0.5])
        self.assertEqual([screen.q_value for screen in screens], [0.1875, 0.375, 0.5])
        self.assertGreater(screens[0].q_value or 0.0, screen.q_value or 0.0)
        for screen in screens:
            self.assertGreater(screen.q_value or 0.0, FDR_Q)
            self.assertIn("fdr", screen.rejected)
        self.assertEqual(family.accepted(), ())

    def test_a_loosening_is_judged_outside_the_discovery_family(self) -> None:
        cases, _ = _history(16, 4)
        gate = Gate(cases, now=WHEN)
        for handle, size in (("R-one", 4), ("R-two", 2), ("R-three", 1)):
            gate.consider(CONDITION, text=TEXT, evidence=tuple(cases[:size]), handle=handle, fired=cases[:size])
        gate.consider(CONDITION, text=TEXT, evidence=tuple(cases), handle="R-loose", fired=cases[:16], family=False)
        screens = gate.screened()
        self.assertEqual(screens[0].q_value, 0.1875)
        self.assertIsNone(screens[3].q_value)
        self.assertNotIn("fdr", screens[3].rejected)
        self.assertEqual([screen.handle for screen in gate.accepted()], ["R-loose"])

    def test_text_that_restates_the_condition_passes(self) -> None:
        self.assertFalse(text_contradicts(TEXT, CONDITION))
        self.assertFalse(text_contradicts("skip when top10_holders_pct at least 70", CONDITION))
        self.assertFalse(text_contradicts("skip when top10_holders_pct is at least 70", CONDITION))
        self.assertFalse(text_contradicts("skip when top10_holders_pct is >= 70", CONDITION))
        self.assertFalse(text_contradicts("injected", CONDITION))
        self.assertFalse(text_contradicts("skip when top10_holders_pct is high", CONDITION))

    def test_a_copula_does_not_hide_a_stated_threshold(self) -> None:
        self.assertFalse(text_contradicts("skip when top10_holders_pct is at least 70", CONDITION))
        self.assertTrue(text_contradicts("skip when top10_holders_pct is >= 90", CONDITION))
        self.assertTrue(text_contradicts("skip when top10_holders_pct is at least 69.5", CONDITION))
        self.assertTrue(text_contradicts("skip when top10_holders_pct is greater than 80", CONDITION))
        self.assertTrue(text_contradicts("skip when top10_holders_pct>=90", CONDITION))
        self.assertFalse(text_contradicts("skip when top10_holders_pct>=70", CONDITION))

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


class BlanketTest(unittest.TestCase):
    """A candidate that fires most of the book is not a hypothesis about it."""

    def _book(self, fired_count: int) -> Screen:
        cases = [_case(f"case_blanket_{index}", slot=index, excess=-5.0, known_day=index) for index in range(100)]
        gate = Gate(cases, now=WHEN, resamples=200)
        fired = tuple(cases[:fired_count])
        gate.consider(CONDITION, text=TEXT, evidence=fired, handle="R-wide", fired=fired)
        return gate.screened()[0]

    def test_a_candidate_that_fires_four_fifths_of_the_book_still_passes(self) -> None:
        screen = self._book(80)
        self.assertEqual(screen.stats.fired, 80)
        self.assertEqual(tuple(reason for reason in screen.rejected if reason.startswith("blanket:")), ())

    def test_a_candidate_that_fires_just_past_four_fifths_is_refused_as_blanket(self) -> None:
        screen = self._book(81)
        self.assertEqual(screen.stats.fired, 81)
        self.assertEqual(screen.rejected[0], "blanket:81/100")

    def test_the_guard_is_a_share_of_the_book_and_not_a_count(self) -> None:
        under = self._book(79)
        self.assertEqual(tuple(reason for reason in under.rejected if reason.startswith("blanket:")), ())

    def test_a_skipped_book_cannot_pad_the_share_a_candidate_covers(self) -> None:
        cases = [
            _case(f"case_skip_{index}", slot=index, excess=-5.0, known_day=index).model_copy(update={"action": "skip"})
            if index % 2
            else _case(f"case_take_{index}", slot=index, excess=-5.0, known_day=index)
            for index in range(100)
        ]
        gate = Gate(cases, now=WHEN, resamples=200)
        observations = tuple(item for item in cases if item.action != "skip")
        gate.consider(CONDITION, text=TEXT, evidence=observations, handle="R-wide", fired=observations)
        screen = gate.screened()[0]
        self.assertEqual(screen.stats.fired, 50)
        self.assertEqual(screen.rejected[0], "blanket:50/50")


class SkipStatisticTest(unittest.TestCase):
    """A skip candidate is judged on what a skip in place of its fired cases earns."""

    def _favourite(self, index: int) -> Case:
        """A favourite bet that lost: the decision took the benchmark's side."""

        item = case(
            f"case_favourite_{index}",
            WHEN,
            facts={"top10_holders_pct": 70, "liquidity_usd": _slot(index), "price_usd": 1},
        )
        return item.model_copy(
            update={
                "outcome": Outcome(
                    case_id=item.id,
                    version=1,
                    settled_at=WHEN + timedelta(days=index, hours=2),
                    settled_by="manual",
                    label="resolved_no",
                    known_at=WHEN + timedelta(days=index, hours=2),
                    attribution=Attribution(
                        benchmark="implied_probability",
                        benchmark_return_pct=-100.0,
                        excess_return_pct=0.0,
                        decision_return_pct=-100.0,
                        decision_quality=0.0,
                    ),
                    synthetic=True,
                    inputs=(item.id,),
                    status="settled",
                )
            }
        )

    def _screen(self, cases: list[Case], statistic: str):
        gate = Gate(cases, now=WHEN)
        gate.consider(CONDITION, text=TEXT, evidence=tuple(cases), handle="R-mirror", fired=cases, statistic=statistic)
        return gate.screened()[0]

    def test_a_mirrored_book_is_refused_on_its_excess_and_screened_on_its_skip(self) -> None:
        cases = [self._favourite(index) for index in range(30)]
        realized, skipped = self._screen(cases, REALIZED), self._screen(cases, SKIPPED)
        self.assertEqual(realized.stats.mean_edge, 0.0)
        self.assertIn("interval", realized.rejected)
        self.assertEqual(skipped.statistic, SKIPPED)
        self.assertEqual(skipped.realized.mean_edge, 0.0)
        self.assertAlmostEqual(skipped.counterfactual.mean_edge, 100.0)
        self.assertNotIn("interval", skipped.rejected)


class FloorTest(unittest.TestCase):
    """The floors spec 5.2 names, pinned by value so none is lowered quietly."""

    def test_the_floors_are_the_ones_the_spec_names(self) -> None:
        self.assertEqual(MIN_EVIDENCE, 8)
        self.assertEqual(MIN_EFFECTIVE, 15)
        self.assertEqual(HOLDOUT_FRACTION, 0.25)
        self.assertEqual(HOLDOUT_MIN_EFFECTIVE, 10)
        self.assertEqual(FDR_Q, 0.1)


class CorrectionTest(unittest.TestCase):
    """Benjamini-Hochberg across the discovery family, in the order it came in."""

    def test_the_step_up_holds_the_order_of_the_p_values(self) -> None:
        self.assertEqual(benjamini_hochberg_q([]), [])
        self.assertEqual(benjamini_hochberg_q([0.0625]), [0.0625])
        self.assertEqual(benjamini_hochberg_q([0.0625, 0.5, 0.5]), [0.1875, 0.5, 0.5])
        self.assertEqual(benjamini_hochberg_q([0.5, 0.0625, 0.5]), [0.5, 0.1875, 0.5])


class LooseningPopulationTest(unittest.TestCase):
    """A loosening's p-value counts its own rule's record, not the run's misses."""

    def _store(self) -> Store:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(Path(directory.name) / "prior.db")
        self.addCleanup(store.close)
        return store

    def _too_cautious_rule(self, store: Store, rule_id: str, fact: str, value: float) -> RuleVersion:
        seed = case(f"case_seed_{rule_id}", WHEN, facts={fact: value})
        store.record_case(seed)
        version = RuleVersion(
            id=rule_id,
            rule_id=rule_id,
            handle=f"R-{rule_id}",
            agent_id=AGENT,
            condition={"all": [{"fact": fact, "op": ">=", "value": value}]},
            effect=RuleEffect(type="skip"),
            text="Synthetic skip rule.",
            evidence=(seed.id,),
            valid_from=WHEN,
            known_at=WHEN,
            status="current",
            synthetic=True,
        )
        store.record_rule(version)
        return version

    def _miss(self, store: Store, rule: RuleVersion, index: int, facts: dict) -> None:
        case_id = f"case_miss_{rule.id}_{index}"
        when = WHEN + timedelta(days=1 + index)
        recalled = Recalled(
            trace_id="tr_fixture",
            cutoff=when,
            retrieved=(RetrievedItem(type="rule", id=rule.id, known_at=WHEN, matched=True),),
            max_known_at=WHEN,
        )
        item = case(case_id, when, facts=facts, action="skip", recalled=recalled)
        settled = Outcome(
            case_id=case_id,
            version=1,
            settled_at=when + timedelta(hours=2),
            settled_by="manual",
            label="runner_missed",
            known_at=when + timedelta(hours=2),
            attribution=Attribution(
                benchmark="SOL",
                benchmark_return_pct=-1,
                excess_return_pct=-5.0,
                decision_return_pct=-5.0,
                decision_quality=-0.05,
            ),
            synthetic=True,
            inputs=(case_id,),
            status="settled",
        )
        store.record_case(item)
        store.record_outcome(settled)

    def _traded(self, store: Store, rule: RuleVersion, index: int, facts: dict) -> None:
        case_id = f"case_traded_{rule.id}_{index}"
        when = WHEN + timedelta(days=1 + index)
        recalled = Recalled(
            trace_id="tr_fixture",
            cutoff=when,
            retrieved=(RetrievedItem(type="rule", id=rule.id, known_at=WHEN, matched=True),),
            max_known_at=WHEN,
        )
        item = case(case_id, when, facts=facts, action="buy", recalled=recalled)
        settled = Outcome(
            case_id=case_id,
            version=1,
            settled_at=when + timedelta(hours=2),
            settled_by="manual",
            label="dump_avoided",
            known_at=when + timedelta(hours=2),
            attribution=Attribution(
                benchmark="SOL",
                benchmark_return_pct=-1,
                excess_return_pct=40.0,
                decision_return_pct=40.0,
                decision_quality=0.4,
            ),
            synthetic=True,
            inputs=(case_id,),
            status="settled",
        )
        store.record_case(item)
        store.record_outcome(settled)

    def test_a_traded_case_the_rule_matched_stays_out_of_the_loosening_population(self) -> None:
        store = self._store()
        rule = self._too_cautious_rule(store, "rv_a", "top10_holders_pct", 40)
        for index in range(5):
            self._miss(store, rule, index, {"top10_holders_pct": 70, "price_usd": 1})
        self._traded(store, rule, 0, {"top10_holders_pct": 70, "price_usd": 1})
        result = consolidate(store, now=utc(2026, 12, 5, 12, 0, 0), agent_id=AGENT, draft=lambda c, cases: TEXT)
        loosened = {screen.handle: screen for screen in result.screened if screen.handle.endswith("-loose")}
        screen = loosened["R-rv_a-loose"]
        self.assertEqual(screen.stats.n, 5)
        self.assertAlmostEqual(screen.p_value, 0.03125)
        self.assertEqual(
            {item.id for item in screen.evidence}, {f"case_miss_rv_a_{index}" for index in range(5)}
        )

    def test_each_loosening_is_priced_on_its_own_rule_s_record(self) -> None:
        store = self._store()
        first = self._too_cautious_rule(store, "rv_a", "top10_holders_pct", 40)
        second = self._too_cautious_rule(store, "rv_b", "liquidity_usd", 3000)
        for index in range(5):
            self._miss(store, first, index, {"top10_holders_pct": 70, "price_usd": 1})
            self._miss(store, second, index, {"liquidity_usd": 20000, "price_usd": 1})
        result = consolidate(store, now=utc(2026, 12, 5, 12, 0, 0), agent_id=AGENT, draft=lambda c, cases: TEXT)
        loosenings = [screen for screen in result.screened if screen.handle.endswith("-loose")]
        self.assertEqual(sorted(screen.handle for screen in loosenings), ["R-rv_a-loose", "R-rv_b-loose"])
        for screen in loosenings:
            self.assertEqual(screen.stats.n, 5)
            self.assertAlmostEqual(screen.p_value, 0.03125)

    def test_each_loosening_records_only_its_own_rule_s_evidence(self) -> None:
        store = self._store()
        first = self._too_cautious_rule(store, "rv_a", "top10_holders_pct", 40)
        second = self._too_cautious_rule(store, "rv_b", "liquidity_usd", 3000)
        for index in range(5):
            self._miss(store, first, index, {"top10_holders_pct": 70, "price_usd": 1})
            self._miss(store, second, index, {"liquidity_usd": 20000, "price_usd": 1})
        result = consolidate(store, now=utc(2026, 12, 5, 12, 0, 0), agent_id=AGENT, draft=lambda c, cases: TEXT)
        loosened = {screen.handle: screen for screen in result.screened if screen.handle.endswith("-loose")}
        self.assertEqual(sorted(loosened), ["R-rv_a-loose", "R-rv_b-loose"])
        for rule, handle in ((first, "R-rv_a-loose"), (second, "R-rv_b-loose")):
            own = {f"case_miss_{rule.id}_{index}" for index in range(5)}
            screen = loosened[handle]
            self.assertEqual({item.id for item in screen.evidence}, own)
            self.assertEqual(len(screen.evidence), screen.stats.n)


class ConditionSelectionTest(unittest.TestCase):
    """The facts on offer come from the losses the run learns on, never its holdout."""

    def _store(self) -> Store:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(Path(directory.name) / "prior.db")
        self.addCleanup(store.close)
        return store

    def _loss(self, store: Store, case_id: str, day: int, facts: dict, *, when=None) -> None:
        when = WHEN + timedelta(days=day) if when is None else when
        item = case(case_id, when, facts=facts)
        settled = Outcome(
            case_id=case_id,
            version=1,
            settled_at=when + timedelta(hours=2),
            settled_by="manual",
            label="loss",
            known_at=when + timedelta(hours=2),
            attribution=Attribution(
                benchmark="SOL",
                benchmark_return_pct=-1,
                excess_return_pct=-5.0,
                decision_return_pct=-5.0,
                decision_quality=-0.05,
            ),
            synthetic=True,
            inputs=(case_id,),
            status="settled",
        )
        store.record_case(item)
        store.record_outcome(settled)

    def _holders(self, case_id: str, index: int = 0) -> dict:
        top = 80 if case_id.startswith("case_high") else 20
        growth = 3 + int(case_id.rsplit("_", 1)[1]) if top == 80 else 40 + int(case_id.rsplit("_", 1)[1])
        return {"top10_holders_pct": top, "holder_count": 500, "fdv_usd": 10.0 ** growth, "price_usd": 1}

    def _side(self, facts: dict, prefix: str, side: str, count: int = 60):
        items = [
            case(f"{prefix}_{index}", WHEN + timedelta(hours=index), facts=facts(index)) for index in range(count)
        ]
        train, holdout = split(items)
        keep = {item.id for item in (holdout if side == "holdout" else train)}
        return [(item.id, item.decided_at) for item in items if item.id in keep]

    def test_the_holdout_cannot_pick_the_fact(self) -> None:
        """Thirty losses at one holders level learn; ten held losses sit far below.

        The threshold the condition carries is the lowest the losing train cases
        share, and the held-out losses at a much lower level neither lower it
        nor join the cases it fires on. The fdv fact the losses also share is
        priced beside it and refused as a blanket, so the family holds three.
        """

        store = self._store()
        high = self._side(lambda index: self._holders(f"case_high_{index}", index), "case_high", "train")
        low = self._side(lambda index: self._holders(f"case_low_{index}", index), "case_low", "holdout")
        for case_id, when in high + low:
            self._loss(store, case_id, 0, self._holders(case_id), when=when)
        result = consolidate(store, now=utc(2026, 12, 5, 12, 0, 0), agent_id=AGENT, draft=lambda c, cases: TEXT)
        self.assertEqual(result.family, 3)
        screen = {item.handle: item for item in result.screened}["R-top10_holders_pct-ge-80"]
        self.assertEqual(screen.condition["all"][0], {"fact": "top10_holders_pct", "op": ">=", "value": 80.0})
        self.assertEqual(
            screen.stats.fired,
            len([item for item in result.considered if item.snapshot.facts["top10_holders_pct"] == 80]),
        )
        self.assertLess(screen.stats.fired, len(result.considered))
        blanket = [item for item in result.screened if item.handle.startswith("R-fdv_usd")]
        self.assertEqual(len(blanket), 2)
        for item in blanket:
            self.assertTrue(item.rejected[0].startswith("blanket:"), item.rejected)

    def _win(self, store: Store, case_id: str, day: int, facts: dict) -> None:
        when = WHEN + timedelta(days=day)
        item = case(case_id, when, facts=facts)
        settled = Outcome(
            case_id=case_id,
            version=1,
            settled_at=when + timedelta(hours=2),
            settled_by="manual",
            label="win",
            known_at=when + timedelta(hours=2),
            attribution=Attribution(
                benchmark="SOL",
                benchmark_return_pct=-1,
                excess_return_pct=5.0,
                decision_return_pct=5.0,
                decision_quality=0.05,
            ),
            synthetic=True,
            inputs=(case_id,),
            status="settled",
        )
        store.record_case(item)
        store.record_outcome(settled)

    def _skip(self, store: Store, case_id: str, day: int, facts: dict) -> None:
        when = WHEN + timedelta(days=day)
        item = case(case_id, when, facts=facts, action="skip")
        settled = Outcome(
            case_id=case_id,
            version=1,
            settled_at=when + timedelta(hours=2),
            settled_by="manual",
            label="runner_missed",
            known_at=when + timedelta(hours=2),
            attribution=Attribution(
                benchmark="SOL",
                benchmark_return_pct=-1,
                excess_return_pct=-5.0,
                decision_return_pct=-5.0,
                decision_quality=-0.05,
            ),
            synthetic=True,
            inputs=(case_id,),
            status="settled",
        )
        store.record_case(item)
        store.record_outcome(settled)

    def test_the_skips_cannot_pick_the_fact(self) -> None:
        """Eight losses at one alpha and four winners at a lower one.

        The candidate the run builds cites the alpha the losses share. The beta
        both sides answer with is priced too and refused for firing the whole
        book. Five skipped cases arrive carrying a different beta: they add no
        candidate and leave the condition and its p-value exactly where they were.
        """

        store = self._store()
        for index in range(8):
            self._loss(store, f"case_loss_{index}", index, {"alpha_pct": 80, "beta_pct": 60, "price_usd": 1})
        for index in range(4):
            self._win(store, f"case_win_{index}", 8 + index, {"alpha_pct": 40, "beta_pct": 60, "price_usd": 1})
        result = consolidate(store, now=utc(2026, 12, 5, 12, 0, 0), agent_id=AGENT, draft=lambda c, cases: TEXT)
        self.assertEqual(result.family, 2)
        self.assertEqual(result.screened[0].condition["all"][0], {"fact": "alpha_pct", "op": ">=", "value": 80.0})
        self.assertTrue(result.screened[1].rejected[0].startswith("blanket:"), result.screened[1].rejected)
        for index in range(5):
            self._skip(store, f"case_skip_{index}", 11 + index, {"alpha_pct": 80, "beta_pct": 20, "price_usd": 1})
        skipped_book = consolidate(store, now=utc(2026, 12, 5, 12, 0, 0), agent_id=AGENT, draft=lambda c, cases: TEXT)
        after = {screen.condition["all"][0]["fact"]: screen for screen in skipped_book.screened}
        self.assertIn("alpha_pct", after)
        self.assertEqual(after["alpha_pct"].p_value, result.screened[0].p_value)
        self.assertEqual(after["alpha_pct"].evidence, result.screened[0].evidence)


if __name__ == "__main__":
    unittest.main()
