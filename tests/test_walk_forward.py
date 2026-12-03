import unittest
from datetime import datetime, timezone

from pydantic import ValidationError

from prior.services.evals import (
    ARMS,
    LOSS_LABELS,
    THIN_LIQUIDITY_USD,
    TOO_NEW_HOURS,
    DecisionContext,
    EvalReport,
    MemoryView,
    decide,
    walk_forward,
)

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


def at(day: int, hour: int = 0) -> str:
    return f"2026-01-{day:02d}T{hour:02d}:00:00Z"


def clean(**overrides: object) -> dict[str, object]:
    facts: dict[str, object] = {
        "mint_authority_active": False,
        "freeze_authority_active": False,
        "liquidity_usd": 20_000,
        "token_age_hours": 72,
    }
    facts.update(overrides)
    return facts


def case(
    case_id: str,
    day: int,
    *,
    facts: dict[str, object] | None = None,
    outcome_day: int | None = None,
    label: str | None = None,
    pattern: str | None = None,
    mint: str | None = "mint-a",
    action: str = "buy",
    subject_id: str | None = None,
    status: str | None = None,
    disputed: bool = False,
    pnl_usd: float | None = None,
    hour: int = 0,
    seen_hour: int | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": case_id,
        "decided_at": at(day, hour),
        "kind": "spot",
        "action": action,
        "instrument": {"chain": "solana", "mint": mint, "symbol": "SYN", "venue": "jupiter"},
        "snapshot": {
            "seen_at": at(day, hour if seen_hour is None else seen_hour),
            "facts": clean() if facts is None else facts,
        },
        "outcome": None,
        "subject_id": subject_id,
        "labels": {"pattern_key": pattern} if pattern else {},
    }
    if outcome_day is not None or label is not None or status is not None or disputed:
        outcome: dict[str, object] = {"case_id": case_id, "label": label, "pnl_usd": pnl_usd}
        if outcome_day is not None:
            outcome["known_at"] = at(outcome_day)
            outcome["settled_at"] = at(outcome_day)
        if status is not None:
            outcome["status"] = status
        if disputed:
            outcome["disputed"] = True
        payload["outcome"] = outcome
    return payload


def rule(
    rule_id: str,
    known_day: int,
    *,
    fact: str = "top10_holders_pct",
    op: str = ">",
    value: object = 60,
    effect: str = "skip",
    effect_value: object | None = None,
    evidence: list[str] | None = None,
    status: str = "current",
    valid_day: int | None = None,
    valid_to_day: int | None = None,
    scope: str = "agent",
    subject_id: str | None = None,
    kind: str = "rule",
    overrides: list[str] | None = None,
    hour: int = 0,
    omit_valid_from: bool = False,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": rule_id,
        "kind": kind,
        "known_at": at(known_day, hour),
        "status": status,
        "condition": {"all": [{"fact": fact, "op": op, "value": value}]},
        "effect": {"type": effect, "overrides": overrides or []},
        "evidence": [] if evidence is None else evidence,
        "scope": {"level": scope, "subject_id": subject_id},
        "handle": rule_id,
    }
    if effect_value is not None:
        effect_body = payload["effect"]
        assert isinstance(effect_body, dict)
        effect_body["value"] = effect_value
    if not omit_valid_from:
        payload["valid_from"] = at(valid_day if valid_day is not None else known_day, hour)
    if valid_to_day is not None:
        payload["valid_to"] = at(valid_to_day)
    return payload


def arm(report, case_id: str, name: str):
    step = next(item for item in report.steps if item.case_id == case_id)
    return next(item for item in step.arms if item.arm == name)


class WalkForwardTests(unittest.TestCase):
    def test_arm_cannot_see_outcome_known_after_decision(self) -> None:
        cases = [
            case("c1", 1, outcome_day=2, label="loss", pattern="heavy", mint="mint-1"),
            case("c2", 3, outcome_day=4, label="win", pattern="other", mint="mint-2"),
            case(
                "c3",
                5,
                outcome_day=8,
                label="rug",
                pattern="heavy",
                mint="mint-3",
                facts=clean(top10_holders_pct=70),
            ),
            case("c4", 7, pattern="heavy", mint="mint-4", facts=clean(top10_holders_pct=70)),
        ]
        holders = rule("rv_holders", 6, evidence=["c1"], valid_day=6)
        seen: list[tuple[str, str, tuple[MemoryView, ...]]] = []

        def spy(context: DecisionContext, memory: tuple[MemoryView, ...]):
            seen.append((context.case_id, "call", memory))
            return decide(context, memory)

        report = walk_forward(cases, [holders], seed=1, decision_fn=spy)
        by_id = {item["id"]: item for item in cases}
        for case_id, _, memory in seen:
            cutoff = datetime.fromisoformat(by_id[case_id]["decided_at"].replace("Z", "+00:00"))
            for item in memory:
                self.assertLessEqual(item.known_at, cutoff)
                if item.outcome_known_at is not None:
                    self.assertLessEqual(item.outcome_known_at, cutoff)
                self.assertNotEqual(item.outcome_case_id, case_id)
                self.assertNotEqual(item.source_case_id, case_id)
        c2_calls = [memory for case_id, _, memory in seen if case_id == "c2"]
        c4_calls = [memory for case_id, _, memory in seen if case_id == "c4"]
        self.assertEqual(len(c4_calls), 3)
        for memory in c2_calls + c4_calls:
            self.assertNotIn("c3", [item.outcome_case_id for item in memory])
            self.assertNotIn("c3", [item.source_case_id for item in memory])
        for memory in c2_calls:
            self.assertNotIn("rv_holders", [item.id for item in memory])
        prior = arm(report, "c4", "prior")
        shuffled = arm(report, "c4", "shuffled")
        no_memory = arm(report, "c4", "no_memory")
        self.assertIn("rv_holders", [item.id for item in prior.shown])
        self.assertEqual(no_memory.shown, ())
        self.assertTrue(all(item.kind == "case" for item in shuffled.shown))
        self.assertTrue(all(item.outcome_case_id != item.source_case_id for item in shuffled.shown))
        self.assertNotIn("c3", [item.outcome_case_id for item in shuffled.shown])
        self.assertLessEqual(prior.max_known_at, report.steps[-1].decided_at)

    def test_future_rule_does_not_change_an_earlier_decision(self) -> None:
        cases = [
            case("early", 2, mint="mint-1", facts=clean(top10_holders_pct=80)),
            case("late", 6, mint="mint-2", facts=clean(top10_holders_pct=80)),
        ]
        report = walk_forward(cases, [rule("rv_later", 5, evidence=[])])
        self.assertEqual(arm(report, "early", "prior").decision.action, "proceed")
        self.assertEqual(arm(report, "early", "no_memory").decision, arm(report, "early", "prior").decision)
        self.assertEqual(arm(report, "late", "prior").decision.reason, "rv_later")
        self.assertEqual([item.case_id for item in report.disagreements], ["late"])
        self.assertIsNone(report.disagreements[0].outcome_label)

    def test_known_at_equal_to_cutoff_stays_visible(self) -> None:
        cases = [case("later", 4, hour=0, mint="mint-2", facts=clean(top10_holders_pct=80))]
        visible = rule("rv_equal", 4, evidence=[], hour=0)
        report = walk_forward(cases, [visible])
        self.assertEqual(arm(report, "later", "prior").decision.reason, "rv_equal")

    def test_walk_forward_order_ignores_input_order(self) -> None:
        first = case("b", 3, mint="mint-b", outcome_day=4, label="loss", pattern="heavy")
        second = case("a", 1, mint="mint-a", outcome_day=2, label="win", pattern="other")
        seen: list[str] = []

        def spy(context: DecisionContext, memory):
            seen.append(context.case_id)
            return decide(context, memory)

        forward = walk_forward([first, second], seed=2, decision_fn=spy)
        seen.clear()
        backward = walk_forward([second, first], seed=2, decision_fn=spy)
        self.assertEqual([step.case_id for step in forward.steps], ["a", "b"])
        self.assertEqual(forward, backward)

    def test_no_memory_is_the_same_function_with_empty_memory(self) -> None:
        calls: list[tuple[str, tuple[str, ...]]] = []

        def spy(context: DecisionContext, memory):
            calls.append((context.case_id, tuple(item.id for item in memory)))
            return decide(context, memory)

        cases = [
            case("hard", 1, mint="mint-1", facts=clean(mint_authority_active=True, top10_holders_pct=90)),
            case("soft", 2, mint="mint-2", facts=clean(liquidity_usd=THIN_LIQUIDITY_USD - 1)),
            case("edge", 3, mint="mint-3", facts=clean(liquidity_usd=THIN_LIQUIDITY_USD, token_age_hours=TOO_NEW_HOURS)),
        ]
        report = walk_forward(cases, [rule("rv_skip", 1, evidence=[])], decision_fn=spy)
        no_memory_calls = [memory for case_id, memory in calls if case_id]
        self.assertEqual(calls[0], ("hard", ()))
        self.assertEqual([memory for case_id, memory in calls if case_id == "soft"][0], ())
        self.assertEqual([memory for case_id, memory in calls if case_id == "edge"][0], ())
        self.assertEqual(arm(report, "hard", "no_memory").decision.reason, "mint_authority")
        self.assertEqual(arm(report, "hard", "prior").decision.reason, "mint_authority")
        self.assertEqual(arm(report, "hard", "prior").decision.memory_ids, ())
        self.assertEqual(arm(report, "soft", "no_memory").decision.reason, "thin_liquidity")
        self.assertEqual(arm(report, "edge", "no_memory").decision.action, "proceed")
        self.assertEqual(no_memory_calls[0], ())

    def test_prefer_cannot_override_a_hard_decline(self) -> None:
        cases = [case("hard", 3, facts=clean(mint_authority_active=True, top10_holders_pct=10))]
        prefer = rule(
            "rv_prefer",
            2,
            effect="prefer",
            fact="liquidity_usd",
            op=">",
            value=0,
            overrides=["mint_authority", "thin_liquidity"],
        )
        report = walk_forward(cases, [prefer])
        self.assertEqual(arm(report, "hard", "prior").decision.reason, "mint_authority")
        self.assertEqual(report.disagreements, ())

    def test_prefer_can_cover_a_soft_decline_without_weakening_no_memory(self) -> None:
        cases = [case("thin", 3, facts=clean(liquidity_usd=1_000, top10_holders_pct=10))]
        prefer = rule(
            "rv_cover",
            2,
            effect="prefer",
            kind="playbook",
            fact="liquidity_usd",
            op="<",
            value=THIN_LIQUIDITY_USD,
            overrides=["thin_liquidity"],
        )
        report = walk_forward(cases, [prefer])
        self.assertEqual(arm(report, "thin", "no_memory").decision.reason, "thin_liquidity")
        self.assertEqual(arm(report, "thin", "prior").decision.action, "proceed")
        self.assertEqual(arm(report, "thin", "prior").decision.memory_ids, ("rv_cover",))

    def test_checklist_boundaries_match_the_preregistered_numbers(self) -> None:
        cases = [
            case("liq_under", 1, mint="m1", facts=clean(liquidity_usd=14_999)),
            case("liq_at", 1, mint="m2", facts=clean(liquidity_usd=15_000)),
            case("age_under", 1, mint="m3", facts=clean(token_age_hours=47)),
            case("age_at", 1, mint="m4", facts=clean(token_age_hours=48)),
            case("pool_under", 1, mint="m5", facts=clean(pool_age_min=TOO_NEW_HOURS * 60 - 1)),
            case("pool_at", 1, mint="m6", facts=clean(pool_age_min=TOO_NEW_HOURS * 60)),
            case("missing", 1, mint="m7", facts={"mint_authority_active": False, "freeze_authority_active": False}),
            case("bool_liq", 1, mint="m8", facts=clean(liquidity_usd=True)),
            case("freeze", 1, mint="m9", facts=clean(freeze_authority_active=True)),
            case("both", 1, mint="m10", facts=clean(mint_authority_active=True, freeze_authority_active=True)),
        ]
        report = walk_forward(cases, arms=("no_memory",))
        reasons = {step.case_id: step.arms[0].decision.reason for step in report.steps}
        self.assertEqual(reasons["liq_under"], "thin_liquidity")
        self.assertIsNone(reasons["liq_at"])
        self.assertEqual(reasons["age_under"], "too_new")
        self.assertIsNone(reasons["age_at"])
        self.assertEqual(reasons["pool_under"], "too_new")
        self.assertIsNone(reasons["pool_at"])
        self.assertIsNone(reasons["missing"])
        self.assertIsNone(reasons["bool_liq"])
        self.assertEqual(reasons["freeze"], "freeze_authority")
        self.assertEqual(reasons["both"], "mint_authority")

    def test_shuffled_withholds_the_real_outcome_and_unknown_donors(self) -> None:
        cases = [
            case("c1", 1, outcome_day=2, label="loss", pattern="p", mint="m1", pnl_usd=-1),
            case("c2", 3, outcome_day=4, label="win", pattern="p", mint="m2", pnl_usd=2),
            case("c3", 5, outcome_day=6, label="flat", pattern="p", mint="m3", pnl_usd=0),
            case("c4", 8, pattern="p", mint="m4"),
        ]
        labels = {"c1": "loss", "c2": "win", "c3": "flat"}
        report = walk_forward(cases, seed=4)
        shown = arm(report, "c4", "shuffled").shown
        self.assertEqual(len(shown), 3)
        for item in shown:
            self.assertNotEqual(item.outcome_case_id, item.source_case_id)
            self.assertEqual(item.label, labels[item.outcome_case_id])
            self.assertNotEqual(item.label, labels[item.source_case_id])
            self.assertLessEqual(item.outcome_known_at, report.steps[-1].decided_at)
        prior = arm(report, "c4", "prior").shown
        self.assertTrue(all(item.outcome_case_id == item.source_case_id for item in prior if item.kind == "case"))
        early = arm(report, "c2", "shuffled").shown
        self.assertEqual(early, ())

    def test_one_settled_case_cannot_be_deranged_into_its_own_outcome(self) -> None:
        cases = [
            case("only", 1, outcome_day=2, label="loss", pattern="p", mint="m1"),
            case("next", 3, pattern="p", mint="m2"),
        ]
        report = walk_forward(cases, seed=0)
        self.assertEqual(arm(report, "next", "shuffled").shown, ())
        self.assertEqual(arm(report, "next", "prior").shown[0].label, "loss")

    def test_shuffled_does_not_receive_rules(self) -> None:
        cases = [
            case("c1", 1, outcome_day=2, label="win", mint="m1"),
            case("c2", 4, facts=clean(top10_holders_pct=90), mint="m2"),
        ]
        report = walk_forward(cases, [rule("rv_skip", 3, evidence=["c1"])])
        self.assertEqual(arm(report, "c2", "prior").decision.reason, "rv_skip")
        self.assertTrue(all(item.kind == "case" for item in arm(report, "c2", "shuffled").shown))
        self.assertNotEqual(arm(report, "c2", "shuffled").decision.reason, "rv_skip")

    def test_same_mint_case_memory_is_excluded(self) -> None:
        cases = [
            case("old", 1, outcome_day=2, label="loss", pattern="p", mint="same"),
            case("again", 3, pattern="p", mint="same"),
            case("other", 3, pattern="p", mint="other"),
        ]
        report = walk_forward(cases)
        self.assertEqual(arm(report, "again", "prior").decision.action, "proceed")
        self.assertEqual(arm(report, "other", "prior").decision.reason, "case:old")

    def test_shuffled_does_not_attach_a_same_mint_outcome(self) -> None:
        cases = [
            case("old", 1, outcome_day=2, label="loss", pattern="p", mint="same"),
            case("other", 1, outcome_day=2, label="win", pattern="q", mint="other"),
            case("again", 4, pattern="p", mint="same"),
        ]
        for seed in range(8):
            shown = arm(walk_forward(cases, seed=seed), "again", "shuffled").shown
            self.assertNotIn("old", [item.outcome_case_id for item in shown])
            self.assertNotIn("old", [item.source_case_id for item in shown])

    def test_in_operator_matches_membership_not_a_substring(self) -> None:
        payload = rule("rv_in", 2, evidence=[])
        payload["condition"] = {"all": [{"fact": "symbol_bucket", "op": "in", "value": ["heavy", "mid"]}]}
        hit = walk_forward([case("hit", 3, facts=clean(symbol_bucket="heavy"))], [payload])
        self.assertEqual(arm(hit, "hit", "prior").decision.reason, "rv_in")
        miss = walk_forward([case("miss", 3, facts=clean(symbol_bucket="light"))], [payload])
        self.assertEqual(arm(miss, "miss", "prior").decision.action, "proceed")
        bad = rule("rv_bad_in", 2, evidence=[])
        bad["condition"] = {"all": [{"fact": "symbol_bucket", "op": "in", "value": "heavy"}]}
        with self.assertRaises(ValueError):
            walk_forward([case("bad", 3, facts=clean(symbol_bucket="heavy"))], [bad])

    def test_missing_fact_does_not_match_or_crash(self) -> None:
        cases = [case("bare", 3, facts=clean())]
        report = walk_forward(cases, [rule("rv_holders", 2, evidence=[])])
        self.assertEqual(arm(report, "bare", "prior").decision.action, "proceed")
        self.assertEqual(report.disagreements, ())

    def test_unknown_op_and_malformed_condition_raise(self) -> None:
        cases = [case("bare", 3, facts=clean(top10_holders_pct=80))]
        with self.assertRaises(ValueError):
            walk_forward(cases, [rule("rv_bad", 2, op="like", evidence=[])])
        broken = rule("rv_shape", 2, evidence=[])
        broken["condition"] = {"all": [], "fact": "x"}
        with self.assertRaises(ValueError):
            walk_forward(cases, [broken])

    def test_not_of_a_missing_fact_does_not_match(self) -> None:
        payload = rule("rv_not", 2, evidence=[])
        payload["condition"] = {"not": {"fact": "missing_fact", "op": "==", "value": 1}}
        report = walk_forward([case("bare", 3)], [payload])
        self.assertEqual(arm(report, "bare", "prior").decision.action, "proceed")

    def test_any_matches_when_one_comparison_is_true(self) -> None:
        payload = rule("rv_any", 2, evidence=[])
        payload["condition"] = {
            "any": [
                {"fact": "missing_fact", "op": "==", "value": 1},
                {"fact": "top10_holders_pct", "op": ">", "value": 60},
            ]
        }
        report = walk_forward([case("hit", 3, facts=clean(top10_holders_pct=61))], [payload])
        self.assertEqual(arm(report, "hit", "prior").decision.reason, "rv_any")

    def test_subject_scope_beats_agent_skip(self) -> None:
        cases = [case("sub", 4, subject_id="sub_a", facts=clean(top10_holders_pct=80))]
        agent_skip = rule("rv_agent", 2, evidence=[])
        subject_prefer = rule(
            "rv_subject",
            2,
            effect="prefer",
            scope="subject",
            subject_id="sub_a",
            fact="top10_holders_pct",
            op=">",
            value=60,
        )
        other = rule(
            "rv_other_subject",
            2,
            scope="subject",
            subject_id="sub_b",
            evidence=[],
        )
        report = walk_forward(cases, [agent_skip, subject_prefer, other])
        decision = arm(report, "sub", "prior").decision
        self.assertEqual(decision.action, "proceed")
        self.assertNotIn("rv_agent", decision.memory_ids)
        self.assertNotIn("rv_other_subject", [item.id for item in arm(report, "sub", "prior").shown])

    def test_stricter_skip_beats_prefer_inside_one_scope(self) -> None:
        cases = [case("c", 4, facts=clean(top10_holders_pct=80))]
        report = walk_forward(
            cases,
            [
                rule("rv_prefer", 2, effect="prefer", evidence=[]),
                rule("rv_skip", 2, evidence=[]),
            ],
        )
        self.assertEqual(arm(report, "c", "prior").decision.reason, "rv_skip")

    def test_smaller_size_and_leverage_win(self) -> None:
        cases = [case("c", 4, facts=clean(top10_holders_pct=10))]
        report = walk_forward(
            cases,
            [
                rule("rv_size_half", 2, effect="size_multiplier", effect_value=0.5, fact="liquidity_usd", op=">", value=0),
                rule("rv_size_quarter", 2, effect="size_multiplier", effect_value=0.25, fact="liquidity_usd", op=">", value=0),
                rule("rv_lev_3", 2, effect="max_leverage", effect_value=3, fact="liquidity_usd", op=">", value=0),
                rule("rv_lev_2", 2, effect="max_leverage", effect_value=2, fact="liquidity_usd", op=">", value=0),
            ],
        )
        decision = arm(report, "c", "prior").decision
        self.assertEqual(decision.size_multiplier, 0.25)
        self.assertEqual(decision.max_leverage, 2.0)
        self.assertEqual(decision.hint, "proceed")
        self.assertEqual(decision.action, "proceed")

    def test_half_size_and_three_times_leverage_use_the_spec_hints(self) -> None:
        half = walk_forward(
            [case("c", 3, facts=clean(top10_holders_pct=1))],
            [rule("rv_half", 2, effect="size_multiplier", effect_value=0.5, fact="liquidity_usd", op=">", value=0)],
        )
        self.assertEqual(arm(half, "c", "prior").decision.hint, "size_x0.5")
        lev = walk_forward(
            [case("c", 3, facts=clean(top10_holders_pct=1))],
            [rule("rv_lev", 2, effect="max_leverage", effect_value=3, fact="liquidity_usd", op=">", value=0)],
        )
        self.assertEqual(arm(lev, "c", "prior").decision.hint, "max_leverage_3")

    def test_rule_window_status_and_lineage(self) -> None:
        cases = [
            case("evidence", 1, outcome_day=3, label="loss", mint="m1"),
            case("at", 4, mint="m2", facts=clean(top10_holders_pct=80)),
        ]
        versions = {
            "id": "rule_holders",
            "handle": "R-14",
            "kind": "rule",
            "scope": {"level": "agent", "subject_id": None},
            "versions": [
                rule("rv_proposed", 2, status="proposed", evidence=["evidence"]),
                rule("rv_paused", 2, status="paused", evidence=["evidence"]),
                rule("rv_backdated", 2, evidence=["evidence"]),
                rule("rv_closed", 2, valid_to_day=4, evidence=["evidence"]),
                rule("rv_open", 2, evidence=["evidence"]),
            ],
        }
        versions["versions"][2]["known_at"] = at(2)
        versions["versions"][4]["known_at"] = at(3)
        versions["versions"][4]["valid_from"] = at(3)
        report = walk_forward(cases, [versions])
        shown = [item.id for item in arm(report, "at", "prior").shown]
        self.assertNotIn("rv_proposed", shown)
        self.assertNotIn("rv_paused", shown)
        self.assertNotIn("rv_backdated", shown)
        self.assertNotIn("rv_closed", shown)
        self.assertIn("rv_open", shown)
        missing_from = rule("rv_no_from", 2, evidence=[], omit_valid_from=True)
        hidden = walk_forward([case("late", 4, facts=clean(top10_holders_pct=80))], [missing_from])
        self.assertEqual(arm(hidden, "late", "prior").shown, ())

    def test_open_and_disputed_outcomes_are_not_memory(self) -> None:
        cases = [
            case("open", 1, label="loss", pattern="p", mint="m1", status="open", outcome_day=2),
            case("disputed", 1, label="loss", pattern="p", mint="m2", disputed=True, outcome_day=2),
            case("next", 4, pattern="p", mint="m3"),
        ]
        report = walk_forward(cases)
        self.assertEqual(arm(report, "next", "prior").decision.action, "proceed")
        self.assertEqual(arm(report, "next", "prior").shown, ())

    def test_pattern_loss_is_explicit_and_runner_missed_does_not_skip(self) -> None:
        skipped = walk_forward(
            [
                case("old", 1, outcome_day=2, label="dump_avoided", pattern="p", mint="m1"),
                case("new", 3, pattern="p", mint="m2"),
            ]
        )
        self.assertEqual(arm(skipped, "new", "prior").decision.reason, "case:old")
        missed = walk_forward(
            [
                case("old", 1, outcome_day=2, label="runner_missed", pattern="p", mint="m1"),
                case("new", 3, pattern="p", mint="m2"),
            ]
        )
        self.assertEqual(arm(missed, "new", "prior").decision.action, "proceed")
        unlabeled = walk_forward(
            [
                case("old", 1, outcome_day=2, label="loss", mint="m1"),
                case("new", 3, mint="m2"),
            ]
        )
        self.assertEqual(arm(unlabeled, "new", "prior").decision.action, "proceed")
        self.assertEqual(LOSS_LABELS, frozenset({"loss", "rug", "dump_avoided"}))

    def test_disagreements_carry_the_outcome_and_do_not_name_a_winner(self) -> None:
        cases = [
            case("old", 1, outcome_day=2, label="loss", pattern="p", mint="m1", action="buy"),
            case("new", 4, pattern="p", mint="m2", action="buy", outcome_day=6, label="win"),
        ]
        report = walk_forward(cases)
        self.assertEqual(len(report.disagreements), 1)
        disagreement = report.disagreements[0]
        self.assertEqual(disagreement.case_id, "new")
        self.assertEqual(disagreement.outcome_label, "win")
        self.assertEqual(disagreement.recorded_action, "buy")
        self.assertEqual(disagreement.outcome_known_at, datetime(2026, 1, 6, tzinfo=timezone.utc))
        actions = {item.arm: item.action for item in disagreement.arms}
        self.assertEqual(actions["no_memory"], "proceed")
        self.assertEqual(actions["prior"], "skip")
        self.assertNotIn("winner", EvalReport.model_fields)
        self.assertNotIn("improvement", EvalReport.model_fields)
        self.assertNotIn("delta", EvalReport.model_fields)
        with self.assertRaises(ValidationError):
            EvalReport.model_validate({**report.model_dump(), "winner": "prior"})
        self.assertEqual(ARMS, ("no_memory", "prior", "shuffled"))

    def test_decision_context_has_no_outcome(self) -> None:
        self.assertNotIn("outcome", DecisionContext.model_fields)
        self.assertNotIn("action", DecisionContext.model_fields)
        self.assertNotIn("pnl_usd", DecisionContext.model_fields)
        seen: list[DecisionContext] = []

        def spy(context: DecisionContext, memory):
            seen.append(context)
            return decide(context, memory)

        walk_forward(
            [case("c", 2, outcome_day=4, label="loss", action="sell")],
            decision_fn=spy,
        )
        self.assertEqual(seen[0].case_id, "c")
        self.assertFalse(hasattr(seen[0], "outcome"))

    def test_seed_is_deterministic_and_can_change_the_pairing(self) -> None:
        cases = [
            case("c1", 1, outcome_day=2, label="loss", pattern="p", mint="m1"),
            case("c2", 1, outcome_day=2, label="win", pattern="p", mint="m2"),
            case("c3", 1, outcome_day=2, label="flat", pattern="p", mint="m3"),
            case("c4", 4, pattern="p", mint="m4"),
        ]
        self.assertEqual(walk_forward(cases, seed=7), walk_forward(list(reversed(cases)), seed=7))
        pairings = set()
        for seed in range(30):
            shown = arm(walk_forward(cases, seed=seed), "c4", "shuffled").shown
            pairings.add(tuple(sorted((item.source_case_id, item.outcome_case_id) for item in shown)))
        self.assertGreater(len(pairings), 1)

    def test_offset_timestamp_is_compared_in_utc(self) -> None:
        payload = case("c", 2, facts=clean(top10_holders_pct=80))
        payload["decided_at"] = "2026-01-02T00:00:00Z"
        version = rule("rv_offset", 2, evidence=[])
        version["known_at"] = "2026-01-02T01:00:00+01:00"
        version["valid_from"] = "2026-01-02T01:00:00+01:00"
        report = walk_forward([payload], [version])
        self.assertEqual(arm(report, "c", "prior").decision.reason, "rv_offset")

    def test_rejects_lookahead_in_the_fixture_and_bad_inputs(self) -> None:
        with self.assertRaises(ValueError):
            walk_forward([case("leak", 4, outcome_day=4, label="loss")])
        with self.assertRaises(ValueError):
            walk_forward([case("leak", 4, outcome_day=3, label="loss")])
        early_seen = case("seen", 4)
        early_seen["snapshot"]["seen_at"] = at(5)
        with self.assertRaises(ValueError):
            walk_forward([early_seen])
        with self.assertRaises(ValueError):
            walk_forward([case("a", 1), case("a", 2)])
        with self.assertRaises(ValueError):
            walk_forward([case("a", 1)], arms=("oracle",))
        with self.assertRaises(ValueError):
            walk_forward([case("a", 1)], arms=())
        with self.assertRaises(ValidationError):
            walk_forward([{"id": "naive", "decided_at": "2026-01-01T00:00:00"}])
        self.assertEqual(walk_forward([]).steps, ())
        incomplete = rule("rv_size", 1, effect="size_multiplier", fact="liquidity_usd", op=">", value=0)
        with self.assertRaises(ValueError):
            walk_forward([case("c", 2, facts=clean())], [incomplete])

    def test_direct_decide_refuses_a_future_outcome(self) -> None:
        context = DecisionContext(
            case_id="c",
            decided_at=T,
            kind="spot",
            facts=clean(),
        )
        future = MemoryView(
            id="case:later",
            kind="case",
            known_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
            outcome_known_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
            label="loss",
            pattern_key="p",
            source_case_id="later",
            outcome_case_id="later",
        )
        with self.assertRaises(ValueError):
            decide(context, [future])
        self.assertEqual(decide(context, []).reason, None)
        self.assertEqual(decide(context, []).action, "proceed")

    def test_agent_scope_beats_org_library(self) -> None:
        cases = [case("c", 4, facts=clean(top10_holders_pct=80))]
        report = walk_forward(
            cases,
            [
                rule("rv_org", 2, scope="org_library", evidence=[]),
                rule("rv_agent", 2, effect="prefer", evidence=[]),
            ],
        )
        decision = arm(report, "c", "prior").decision
        self.assertEqual(decision.action, "proceed")
        self.assertNotIn("rv_org", decision.memory_ids)

    def test_evidence_outside_the_dataset_hides_the_rule(self) -> None:
        report = walk_forward(
            [case("c", 4, facts=clean(top10_holders_pct=80))],
            [rule("rv_foreign", 2, evidence=["case_missing"])],
        )
        self.assertEqual(arm(report, "c", "prior").shown, ())

    def test_exit_at_is_part_of_the_decision(self) -> None:
        report = walk_forward(
            [case("c", 3, facts=clean(top10_holders_pct=1))],
            [rule("rv_exit", 2, effect="exit_at", effect_value="24h", fact="liquidity_usd", op=">", value=0)],
        )
        decision = arm(report, "c", "prior").decision
        self.assertEqual(decision.action, "proceed")
        self.assertEqual(decision.exit_at, "24h")
        self.assertEqual(decision.memory_ids, ("rv_exit",))

    def test_spec_case_dump_round_trips(self) -> None:
        from prior.services.evals import Case

        raw = case("case_01", 2, outcome_day=3, label="loss", pattern="p")
        parsed = Case.model_validate(raw)
        report = walk_forward([parsed])
        self.assertEqual(report.steps[0].case_id, "case_01")
        self.assertEqual(report.steps[0].outcome_label, "loss")


if __name__ == "__main__":
    unittest.main()
