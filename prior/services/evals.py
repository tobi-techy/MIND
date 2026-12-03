"""Walk-forward eval. Arms differ only by which memory the policy sees."""

from __future__ import annotations

from datetime import datetime

from prior.core.conditions import matches
from prior.core.models import ArmSummary, Case, EvalSummary, RuleVersion
from prior.core.time import as_utc
from prior.sdk.models import new_id
from prior.store.ports import CaseStore

ARMS = ("no_memory", "prior", "shuffled")


def walk_forward(store: CaseStore, *, now: datetime, agent_id: str, seed: int = 0) -> EvalSummary:
    clock = as_utc(now)
    cases = tuple(
        case
        for case in store.cases(clock)
        if case.agent_id == agent_id and case.decided_at <= clock
    )
    rules = tuple(rule for rule in store.rule_versions(clock) if rule.agent_id == agent_id)
    ordered = tuple(sorted(cases, key=lambda case: (case.decided_at, case.id)))
    counts = {arm: 0 for arm in ARMS}
    disagreements: list[str] = []
    for case in ordered:
        visible_rules = _visible_rules(rules, case)
        decisions = {
            "no_memory": "proceed",
            "prior": _policy(case, visible_rules),
            "shuffled": _policy(case, _shuffled(visible_rules, seed, case.id)),
        }
        for arm, action in decisions.items():
            if action == "skip":
                counts[arm] += 1
        if len(set(decisions.values())) > 1:
            disagreements.append(case.id)
    report = EvalSummary(
        id=new_id("eval"),
        dataset=agent_id,
        mode="walk_forward",
        arms=tuple(
            ArmSummary(name=arm, metrics={"skip_count": counts[arm], "cases": len(ordered)})
            for arm in ARMS
        ),
        disagreements=tuple(disagreements),
        known_at=clock,
        trace_id=new_id("tr"),
        synthetic=all(case.synthetic for case in ordered) if ordered else True,
    )
    return store.save_eval(report)


def _visible_rules(rules: tuple[RuleVersion, ...], case: Case) -> tuple[RuleVersion, ...]:
    cutoff = as_utc(case.decided_at)
    return tuple(
        rule
        for rule in rules
        if rule.status == "current"
        and rule.known_at <= cutoff
        and rule.valid_from <= cutoff
        and (rule.valid_to is None or cutoff < rule.valid_to)
        and (rule.subject_id is None or rule.subject_id == case.subject_id)
    )


def _policy(case: Case, rules: tuple[RuleVersion, ...]) -> str:
    for rule in rules:
        if rule.effect.type == "skip" and matches(rule.condition, case.snapshot.facts, case.decided_at):
            return "skip"
    return "proceed"


def _shuffled(rules: tuple[RuleVersion, ...], seed: int, case_id: str) -> tuple[RuleVersion, ...]:
    if not rules:
        return ()
    offset = (seed + sum(ord(char) for char in case_id)) % len(rules)
    return rules[offset:] + rules[:offset]
