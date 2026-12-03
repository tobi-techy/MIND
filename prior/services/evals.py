"""Walk-forward eval. Arms differ by the memory they are allowed to see."""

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
        sorted(
            (
                case
                for case in store.cases(clock)
                if case.agent_id == agent_id and case.decided_at <= clock
            ),
            key=lambda case: (case.decided_at, case.id),
        )
    )
    counts = {arm: 0 for arm in ARMS}
    excess = {arm: [] for arm in ARMS}
    disagreements: list[str] = []
    pairing = _derangement([case.id for case in cases], seed)
    for case in cases:
        rules = tuple(
            rule
            for rule in store.memory_versions(case.decided_at)
            if rule.agent_id == agent_id and rule.status == "current"
        )
        similar = _similar(case, cases)
        shuffled = _similar_by_id(cases, pairing.get(case.id))
        decisions = {
            "no_memory": _checklist(case),
            "prior": _policy(case, rules, similar),
            "shuffled": _policy(case, rules, shuffled),
        }
        recorded_excess = _excess(case)
        for arm, action in decisions.items():
            if action == "skip":
                counts[arm] += 1
            if recorded_excess is not None and action == "proceed":
                excess[arm].append(recorded_excess)
        if len(set(decisions.values())) > 1:
            disagreements.append(case.id)
    report = EvalSummary(
        id=new_id("eval"),
        dataset=agent_id,
        mode="walk_forward",
        arms=tuple(
            ArmSummary(
                name=arm,
                metrics={
                    "skip_count": counts[arm],
                    "cases": len(cases),
                    "mean_excess_when_proceed": _mean(excess[arm]),
                },
            )
            for arm in ARMS
        ),
        disagreements=tuple(disagreements),
        known_at=clock,
        trace_id=new_id("tr"),
        synthetic=all(case.synthetic for case in cases) if cases else True,
    )
    return store.save_eval(report)


def _policy(case: Case, rules: tuple[RuleVersion, ...], similar: tuple[Case, ...]) -> str:
    cutoff = as_utc(case.decided_at)
    for rule in rules:
        if rule.known_at > cutoff or rule.valid_from > cutoff:
            continue
        if rule.valid_to is not None and not cutoff < rule.valid_to:
            continue
        if rule.effect.type == "skip" and matches(rule.condition, case.snapshot.facts, cutoff):
            return "skip"
    losses = [
        other
        for other in similar
        if other.id != case.id
        and other.outcome is not None
        and getattr(other.outcome, "status", None) == "settled"
        and getattr(other.outcome, "label", None) == "loss"
        and (_excess(other) or 0) < 0
        and other.outcome.known_at <= cutoff
    ]
    if losses and _shares_fact(case, losses[0]):
        return "skip"
    return "proceed"


def _checklist(case: Case) -> str:
    try:
        from prior.checklist.decision import decide
        from prior.checklist.models import Context, Fact

        facts = {
            key: Fact(value=value, as_of=case.decided_at)
            for key, value in case.snapshot.facts.items()
            if not isinstance(value, (dict, list))
        }
        context = Context(
            mint=case.instrument.mint,
            synthetic=case.synthetic,
            decision_time=case.decided_at,
            facts=facts,
        )
        result = decide(context, [])
    except (TypeError, ValueError):
        return "proceed"
    return "skip" if result.action == "decline" else "proceed"


def _similar(case: Case, cases: tuple[Case, ...]) -> tuple[Case, ...]:
    cutoff = as_utc(case.decided_at)
    return tuple(
        other
        for other in cases
        if other.id != case.id and other.decided_at <= cutoff and other.instrument.mint != case.instrument.mint
    )


def _similar_by_id(cases: tuple[Case, ...], other_id: str | None) -> tuple[Case, ...]:
    if other_id is None:
        return ()
    return tuple(case for case in cases if case.id == other_id)


def _shares_fact(case: Case, other: Case) -> bool:
    left = {key for key, value in case.snapshot.facts.items() if isinstance(value, (int, float)) and key not in {"price_usd", "sol_price_usd"}}
    right = {key for key, value in other.snapshot.facts.items() if isinstance(value, (int, float)) and key not in {"price_usd", "sol_price_usd"}}
    return bool(left & right)


def _derangement(ids: list[str], seed: int) -> dict[str, str]:
    if len(ids) < 2:
        return {}
    shift = (seed % (len(ids) - 1)) + 1
    return {case_id: ids[(index + shift) % len(ids)] for index, case_id in enumerate(ids)}


def _excess(case: Case) -> float | None:
    attribution = getattr(getattr(case, "outcome", None), "attribution", None)
    if attribution is None:
        return None
    return attribution.excess_return_pct


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)
