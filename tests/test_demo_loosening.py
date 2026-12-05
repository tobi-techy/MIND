"""The loosening demo: its arithmetic, its reading of the gate, and its refusal to print a hole."""

import json
from types import SimpleNamespace
from datetime import timedelta
import unittest

from prior.core.models import Attribution
from tests.prior_factory import case, outcome, rule, utc

from scripts.demo import loosening
from prior.services.gate_stats import BLANKET_FRACTION
from scripts.demo.loosening import (
    Attempt,
    Delta,
    Findings,
    Loosening,
    Memory,
    Missing,
    Refusal,
    Stats,
    _blanket,
    _blanket_refusal,
    _day_end,
    _instant,
    _leaf_value,
    _need,
    _read,
    _words,
    cutoffs,
    delta,
    render,
    render_refusal,
)


def blamed(
    case_id: str,
    when,
    *,
    taken: float | None,
    benchmark: float | None = None,
    handle: str | None = "R-1",
    points: float | None = None,
):
    settled = outcome(case_id, when).model_copy(
        update={
            "attribution": Attribution(
                decision_return_pct=taken,
                benchmark_return_pct=benchmark,
                excess_return_pct=None if benchmark is None else -benchmark,
                refused_by=None if handle is None else f"rule:{handle}",
            )
        }
    )
    facts = {} if points is None else {"history_points_7d": points}
    return case(case_id, when, facts=facts, action="skip").model_copy(update={"outcome": settled})


def held(memory: Memory, cases) -> Memory:
    memory._cases.extend(cases)
    memory._outcomes.extend(case.outcome for case in cases if case.outcome is not None)
    return memory


def parent_rule(when, handle: str = "R-1", facts: str = "history_points_7d", value: float = 131.0):
    return rule("rv_parent", when, ("case_a", "case_b"), fact=facts, value=value, handle=handle)


def loosened_rule(when, handle: str = "R-1-loose", facts: str = "history_points_7d", value: float = 163.75):
    return rule("rv_parent", when, ("case_a", "case_b"), fact=facts, value=value, handle=handle)


class CutoffsTest(unittest.TestCase):
    def test_mondays_after_the_first_decision_and_inside_the_set(self):
        first, last = utc(2026, 11, 4), utc(2026, 11, 24)
        items = [SimpleNamespace(case=case(f"c{index}", first + timedelta(days=index))) for index in range(21)]
        grid = cutoffs(items)
        self.assertEqual([day.date().isoformat() for day in grid], ["2026-11-09", "2026-11-16", "2026-11-23"])
        self.assertTrue(all(day.weekday() == 0 for day in grid))
        self.assertLessEqual(grid[-1], last)

    def test_an_empty_set_has_no_cutoff(self):
        self.assertEqual(cutoffs([]), ())


class MemoryTest(unittest.TestCase):
    def test_cases_decided_after_the_clock_are_hidden(self):
        memory = held(Memory(), [case("early", utc(2026, 11, 2)), case("late", utc(2026, 11, 20))])
        self.assertEqual([found.id for found in memory.cases(utc(2026, 11, 9))], ["early"])

    def test_rules_recorded_after_the_clock_are_hidden(self):
        memory = Memory()
        memory.record_rule(parent_rule(utc(2026, 11, 20)))
        self.assertEqual(memory.rule_versions(utc(2026, 11, 9)), ())
        self.assertEqual(len(memory.rule_versions(utc(2026, 11, 20))), 1)

    def test_a_recorded_rule_is_known_from_its_own_instant(self):
        memory = Memory()
        recorded = memory.record_rule(parent_rule(utc(2026, 11, 2)))
        self.assertIs(recorded, memory.rule_versions(utc(2026, 11, 2))[0])


class StatsTest(unittest.TestCase):
    def test_nothing_settled_is_no_numbers(self):
        self.assertEqual(Stats.of([]), Stats(0, None, None, 0, 0))
        self.assertEqual(Stats.of([None, None]), Stats(0, None, None, 0, 0))

    def test_up_and_down_count_signed_returns(self):
        found = Stats.of([2.0, -1.0, 4.0, None, 0.0])
        self.assertEqual(found.n, 4)
        self.assertAlmostEqual(found.mean or 0.0, 1.25)
        self.assertAlmostEqual(found.median or 0.0, 1.0)
        self.assertEqual((found.positive, found.negative), (2, 1))


class DeltaTest(unittest.TestCase):
    def test_no_admitted_trade_is_no_delta(self):
        self.assertEqual(delta([]), Delta(None, None, None, 0))

    def test_one_trade_states_no_interval(self):
        found = delta([blamed("one", utc(2026, 11, 23), taken=2.5)])
        self.assertEqual(found.n, 1)
        self.assertAlmostEqual(found.value or 0.0, 2.5)
        self.assertIsNone(found.low)
        self.assertIsNone(found.high)

    def test_the_interval_brackets_the_mean_over_decision_days(self):
        cases = [
            blamed(f"day{day}", utc(2026, 11, 23) + timedelta(days=day), taken=value)
            for day, value in enumerate([1.0, 2.0, 3.0, 4.0, 5.0])
        ]
        found = delta(cases, seed=0)
        self.assertEqual(found.n, 5)
        self.assertLessEqual(found.low or 0.0, found.value or 0.0)
        self.assertGreaterEqual(found.high or 0.0, found.value or 0.0)

    def test_a_single_decision_day_states_no_interval(self):
        cases = [blamed(f"c{index}", utc(2026, 11, 23), taken=float(index)) for index in range(4)]
        found = delta(cases, seed=0)
        self.assertEqual((found.n, found.days), (4, 1))
        self.assertIsNone(found.low)
        self.assertIsNone(found.high)

    def test_the_same_seed_gives_the_same_interval(self):
        cases = [blamed(f"c{index}", utc(2026, 11, 23) + timedelta(days=index), taken=float(index)) for index in range(6)]
        self.assertEqual(delta(cases, seed=3), delta(cases, seed=3))


class LeafValueTest(unittest.TestCase):
    def test_a_nested_condition_states_its_threshold(self):
        self.assertEqual(_leaf_value({"all": [{"fact": "f", "op": ">=", "value": 163.75}]}), 163.75)

    def test_a_flat_condition_states_its_threshold(self):
        self.assertEqual(_leaf_value({"value": 12}), 12.0)

    def test_a_condition_without_a_number_states_none(self):
        self.assertIsNone(_leaf_value({"any": [{"fact": "f", "op": "=", "value": "yes"}]}))


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.at = utc(2026, 11, 23)
        self.parent = parent_rule(self.at)
        self.loosened = loosened_rule(utc(2026, 12, 2))
        self.memory = held(
            Memory(),
            [
                blamed("over", self.at, taken=9.0, points=200.0),
                blamed("under", self.at, taken=1.5, points=150.0),
                blamed("elsewhere", self.at, taken=7.0, points=200.0, handle="R-9"),
            ],
        )

    def read(self, memory=None):
        return _read(memory or self.memory, (self.parent,), self.loosened, at=self.at, seed=0)

    def test_a_refused_trade_inside_the_loosened_condition_is_admitted(self):
        found, _ = self.read()
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual([case.id for case in found.admitted], ["over"])

    def test_a_refused_trade_outside_it_is_still_refused(self):
        found, _ = self.read()
        assert found is not None
        self.assertEqual([case.id for case in found.still], ["under"])

    def test_a_skip_blamed_on_another_rule_is_not_the_parents_refusal(self):
        other = blamed("other", self.at, taken=4.0, points=200.0, handle="R-9")
        memory = held(Memory(), [other])
        found, _ = self.read(memory)
        assert found is not None
        self.assertEqual(found.refused, ())

    def test_a_loosening_without_an_adopted_parent_is_named_missing(self):
        found, problems = _read(Memory(), (), self.loosened, at=self.at, seed=0)
        self.assertIsNone(found)
        self.assertTrue(any("names a parent" in problem for problem in problems))


class NeedTest(unittest.TestCase):
    def loosening(self, **changes):
        base = {
            "parent": parent_rule(utc(2026, 11, 23)),
            "loosened": loosened_rule(utc(2026, 12, 2)),
            "at": utc(2026, 12, 2),
            "refused": (blamed("c", utc(2026, 11, 23), taken=2.0, points=200.0),),
            "admitted": (blamed("c", utc(2026, 11, 23), taken=2.0, points=200.0),),
            "still": (),
            "delta": Delta(2.0, 1.0, 3.0, 2),
        }
        base.update(changes)
        return Loosening(**base)

    def test_a_complete_loosening_names_no_gap(self):
        self.assertEqual(_need(self.loosening()), ())

    def test_no_refusal_is_named(self):
        self.assertTrue(any("refused" in problem for problem in _need(self.loosening(refused=(), admitted=(), still=()))))

    def test_no_evidence_ids_are_named(self):
        bare_parent = self.loosening().parent.model_copy(update={"evidence": ()})
        self.assertTrue(any("parent rule cites no evidence" in problem for problem in _need(self.loosening(parent=bare_parent))))

    def test_no_admitted_trade_is_named(self):
        self.assertTrue(any("admits no trade" in problem for problem in _need(self.loosening(admitted=(), still=()))))

    def test_no_interval_is_named(self):
        self.assertTrue(any("no interval" in problem for problem in _need(self.loosening(delta=Delta(1.0, None, None, 1)))))

    def test_one_decision_day_without_an_interval_is_not_a_gap(self):
        found = self.loosening(delta=Delta(2.0, None, None, 2, 1))
        self.assertEqual(_need(found), ())

    def test_an_unpriced_admitted_trade_is_named(self):
        unpriced = blamed("c", utc(2026, 11, 23), taken=None, points=200.0)
        self.assertTrue(
            any("no realized return" in problem for problem in _need(self.loosening(admitted=(unpriced,))))
        )


class AttemptTest(unittest.TestCase):
    def test_a_cutoff_the_gate_accepts_nothing_at_is_stated_not_walked(self):
        class EmptyGate:
            def __call__(self, store, *, now, agent_id):
                return SimpleNamespace(proposed=(), screened=())

        made = loosening.attempt((), adopt_at=utc(2026, 11, 23), agent_id="ag_x", gate=EmptyGate())
        self.assertFalse(made.held)
        self.assertIsNone(made.loosening)
        self.assertIn("accepted no rule", made.missing[0])

    def test_the_gates_own_reasons_for_the_candidates_are_carried(self):
        class BlanketGate:
            def __call__(self, store, *, now, agent_id):
                screen = SimpleNamespace(handle="R-history_points_7d-ge-131", rejected=("blanket:412/414",))
                return SimpleNamespace(proposed=(), screened=(screen,))

        made = loosening.attempt((), adopt_at=utc(2026, 11, 23), agent_id="ag_x", gate=BlanketGate())
        self.assertIn("1 candidates screened", made.missing[0])
        self.assertIn("R-history_points_7d-ge-131 rejected: blanket:412/414", made.missing[0])


class BlanketTest(unittest.TestCase):
    def test_the_guards_ratio_reads_as_its_two_counts(self):
        self.assertEqual(_blanket("blanket:412/414"), (412, 414))
        self.assertIsNone(_blanket("interval"))
        self.assertIsNone(_blanket("blanket:412"))

    def test_the_screen_the_guard_alone_turns_down_is_the_refusal(self):
        def screen(handle, *rejected):
            return SimpleNamespace(
                handle=handle,
                condition={"all": [{"fact": "history_points_7d", "op": ">=", "value": 131.0}]},
                rejected=rejected,
            )

        found = _blanket_refusal(
            (
                screen("R-a", "blanket:90/112", "interval"),
                screen("R-b", "blanket:412/414"),
                screen("R-c", "blanket:413/414"),
                screen("R-d", "interval"),
            )
        )
        assert found is not None
        self.assertEqual((found[0].handle, found[1], found[2]), ("R-b", 412, 414))

    def test_with_no_screen_the_guard_alone_turns_down_the_nearest_one_answers(self):
        def screen(handle, rejected):
            return SimpleNamespace(
                handle=handle,
                condition={"all": [{"fact": "history_points_7d", "op": ">=", "value": 131.0}]},
                rejected=rejected,
            )

        found = _blanket_refusal(
            (
                screen("R-a", ("interval",)),
                screen("R-b", ("blanket:450/453", "interval")),
                screen("R-c", ("blanket:412/414", "interval")),
            )
        )
        assert found is not None
        self.assertEqual(found[0].handle, "R-b")

    def test_no_blanket_rejection_is_no_refusal(self):
        screens = (SimpleNamespace(handle="R-a", condition={"all": []}, rejected=("interval",)),)
        self.assertIsNone(_blanket_refusal(screens))

    def test_a_screen_without_a_condition_is_not_read(self):
        screens = (SimpleNamespace(handle="R-a", rejected=("blanket:412/414",)),)
        self.assertIsNone(_blanket_refusal(screens))

    def test_the_refused_counterfactual_is_recorded_or_the_attempt_says_what_it_lacks(self):
        class Gate:
            def __call__(self, store, *, now, agent_id):
                found = SimpleNamespace(
                    handle="R-history_points_7d-ge-131",
                    condition={"all": [{"fact": "history_points_7d", "op": ">=", "value": 131.0}]},
                    rejected=("blanket:412/414",),
                )
                return SimpleNamespace(proposed=(), screened=(found,))

        made = loosening.attempt((), adopt_at=utc(2026, 11, 23), agent_id="ag_x", gate=Gate())
        self.assertIsNone(made.refusal)
        self.assertFalse(made.held)
        self.assertIn("no settled case after the cutoff", made.missing[-1])


class WordsTest(unittest.TestCase):
    def test_one_clause_reads_in_words(self):
        condition = {"all": [{"fact": "history_points_7d", "op": ">=", "value": 131.0}]}
        self.assertEqual(_words(condition), "history points 7d at least 131.0")

    def test_another_shape_stays_json(self):
        condition = {"any": [{"fact": "history_points_7d", "op": ">=", "value": 131.0}]}
        self.assertEqual(json.loads(_words(condition)), condition)

    def test_an_unknown_operator_stays_json(self):
        condition = {"all": [{"fact": "f", "op": "in", "value": 1.0}]}
        self.assertEqual(json.loads(_words(condition)), condition)


class PinTest(unittest.TestCase):
    def test_a_bare_date_is_utc_midnight(self):
        self.assertEqual(_instant("2026-11-23"), utc(2026, 11, 23))
        self.assertEqual(_instant("2026-11-23T00:00:00Z"), utc(2026, 11, 23))

    def test_the_pinned_window_closes_at_the_end_of_the_cutoff_day(self):
        self.assertEqual(_day_end(utc(2026, 11, 23)), utc(2026, 11, 24))


class RenderTest(unittest.TestCase):
    def findings(self, loosening=None):
        return Findings(
            set_name="Prior replay set, fixture",
            built_at=utc(2026, 12, 1),
            cases=2,
            agent_id="ag_x",
            instant=utc(2026, 12, 5),
            commit="abc1234",
            branch="capy/fixture",
            tried=(Attempt(utc(2026, 11, 23), (), loosening, () if loosening else ("nothing to show",)),),
        )

    def found(self):
        parent = parent_rule(utc(2026, 11, 23))
        loosened = loosened_rule(utc(2026, 12, 2))
        return Loosening(
            parent=parent,
            loosened=loosened,
            at=utc(2026, 12, 2),
            refused=(blamed("over", utc(2026, 11, 23), taken=9.0, benchmark=1.5, points=200.0),),
            admitted=(blamed("over", utc(2026, 11, 23), taken=9.0, benchmark=1.5, points=200.0),),
            still=(blamed("under", utc(2026, 11, 23), taken=1.0, points=150.0),),
            delta=Delta(9.0, 8.0, 10.0, 1),
        )

    def test_the_header_names_the_run_it_was_read_from(self):
        text = render(self.findings(self.found()))
        self.assertIn("commit\tabc1234\tbranch\tcapy/fixture", text)
        self.assertIn("read at\t2026-12-05T00:00:00Z", text)
        self.assertIn("cases\t2", text)
        self.assertIn("attribution\tData by Coingecko API", text)

    def test_the_sequence_prints_both_handles_and_the_delta(self):
        text = render(self.findings(self.found()))
        self.assertIn("The rule refused winners: R-1", text)
        self.assertIn("R-1-loose at 2026-12-02T00:00:00Z", text)
        self.assertIn("threshold\t163.7500\tfrom\t131.0000", text)
        self.assertIn("paired delta\t9.0000\tlow\t8.0000\thigh\t10.0000\tn\t1", text)

    def test_the_window_line_counts_the_decision_days_the_refusals_span(self):
        one_day = render(self.findings(self.found()))
        self.assertIn("window\t1 decision day after the cutoff\t2026-11-23", one_day)
        two_days = self.found()
        later = blamed("later", utc(2026, 11, 30), taken=3.0, benchmark=1.0, points=200.0)
        both = Loosening(
            parent=two_days.parent,
            loosened=two_days.loosened,
            at=two_days.at,
            refused=two_days.refused + (later,),
            admitted=two_days.admitted + (later,),
            still=two_days.still,
            delta=Delta(9.0, 8.0, 10.0, 2, 2),
        )
        text = render(self.findings(both))
        self.assertIn("window\t2 decision days after the cutoff\t2026-11-23, 2026-11-30", text)

    def test_one_decision_day_prints_no_interval_and_says_why(self):
        found = self.found()
        single = Loosening(
            parent=found.parent,
            loosened=found.loosened,
            at=found.at,
            refused=found.refused,
            admitted=found.admitted,
            still=found.still,
            delta=Delta(9.0, None, None, 1, 1),
        )
        text = render(self.findings(single))
        self.assertIn("paired delta\t9.0000\tlow\t-\thigh\t-\tn\t1", text)
        self.assertIn("bootstrapped over one block and no interval is printed rather than a zero-width one", text)

    def test_a_run_without_a_loosening_is_refused(self):
        with self.assertRaises(Missing):
            render(self.findings(None))


class RefusalRenderTest(unittest.TestCase):
    def refusal(self, *, fired: int = 412, considered: int = 414, rejected=("blanket:412/414",)) -> Refusal:
        cases = (
            blamed("won", utc(2026, 11, 23), taken=9.0),
            blamed("lost", utc(2026, 11, 30), taken=-1.5),
        )
        return Refusal(
            handle="R-history_points_7d-ge-131",
            condition={"all": [{"fact": "history_points_7d", "op": ">=", "value": 131.0}]},
            rejected=rejected,
            fired=fired,
            considered=considered,
            ceiling=BLANKET_FRACTION,
            refused=cases,
            stats=Stats.of([9.0, -1.5]),
        )

    def findings(self, refusal: Refusal | None) -> Findings:
        return Findings(
            set_name="Prior replay set, fixture",
            built_at=utc(2026, 12, 1),
            cases=2,
            agent_id="ag_x",
            instant=utc(2026, 12, 5),
            commit="abc1234",
            branch="capy/fixture",
            tried=(Attempt(utc(2026, 11, 23), (), None, ("nothing to show",), refusal=refusal),),
        )

    def test_the_screen_names_the_candidate_and_its_condition_in_words(self):
        text = render_refusal(self.findings(self.refusal()))
        self.assertIn("The gate is deciding about: R-history_points_7d-ge-131", text)
        self.assertIn("in words\thistory points 7d at least 131.0", text)
        self.assertIn("deciding at\t2026-11-23T00:00:00Z\tcutoffs tried\t1", text)

    def test_the_share_is_printed_beside_the_ceiling(self):
        text = render_refusal(self.findings(self.refusal()))
        self.assertIn("fires\t412 of 414 considered cases\t99.5%\tceiling\t80%", text)

    def test_the_counterfactual_is_printed_from_the_cases(self):
        text = render_refusal(self.findings(self.refusal()))
        self.assertIn("refused\t2\twinners\t1\tmean taking it %\t3.7500\tmedian\t3.7500\tup\t1\tdown\t1", text)

    def test_the_verdict_quotes_the_guard_and_says_nothing_is_refused(self):
        text = render_refusal(self.findings(self.refusal()))
        self.assertIn(
            "Verdict: the gate rejects it, blanket:412/414, so no rule is adopted at 2026-11-23T00:00:00Z"
            " and nothing is refused.",
            text,
        )
        self.assertIn("attribution\tData by Coingecko API", text)

    def test_the_nearest_cutoff_to_the_ceiling_is_the_one_printed(self):
        near = self.refusal(fired=413, considered=414, rejected=("blanket:413/414",))
        far = self.refusal(fired=450, considered=453, rejected=("blanket:450/453", "interval"))
        shown = Findings(
            set_name="Prior replay set, fixture",
            built_at=utc(2026, 12, 1),
            cases=2,
            agent_id="ag_x",
            instant=utc(2026, 12, 5),
            commit="abc1234",
            branch="capy/fixture",
            tried=(
                Attempt(utc(2026, 11, 16), (), None, ("nothing to show",), refusal=far),
                Attempt(utc(2026, 11, 23), (), None, ("nothing to show",), refusal=near),
            ),
        )
        self.assertEqual(shown.refusal.fired, 413)
        self.assertIn("blanket:413/414", render_refusal(shown))

    def test_a_run_without_a_refusal_is_refused(self):
        with self.assertRaises(Missing):
            render_refusal(self.findings(None))


if __name__ == "__main__":
    unittest.main()
