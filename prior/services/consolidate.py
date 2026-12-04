"""Propose rule versions from settled cases. Promotion is a separate write.

A proposal's condition is built from a fact the evidence shares. It is never
`price_usd > 0`, which matches every token. A condition that matches every
priced token cannot be promoted.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from prior.core.conditions import matches
from prior.core.models import Case, RuleEffect, RuleVersion
from prior.core.time import as_utc
from prior.services.gate_stats import FDR_Q, SKIPPED, Gate, Screen, benjamini_hochberg_q, fired_by
from prior.store.ports import CaseStore

__all__ = (
    "FDR_Q",
    "MIN_EVIDENCE",
    "ConsolidationResult",
    "benjamini_hochberg_q",
    "consolidate",
    "promotable",
)

MIN_EVIDENCE = 8
_PRICE_ORDINARY = (0.01, 0.5, 1.0, 100.0)
_FACT_ORDINARY = (0, 1, 10, 40, 70, 100)
Draft = Callable[[dict[str, Any], tuple[Case, ...]], str]


@dataclass(frozen=True)
class ConsolidationResult:
    considered: tuple[Case, ...]
    proposed: tuple[RuleVersion, ...]
    known_at: datetime
    candidates_tried: int
    screened: tuple[Screen, ...] = ()


def promotable(condition: dict[str, Any], as_of: datetime) -> bool:
    """False when every ordinary value of a cited fact matches.

    no_price_usd >= 0 is the same bug as price_usd > 0: any normal market
    that simply has the fact is skipped.
    """

    cited = _cited_facts(condition)
    if not cited:
        return False
    for fact in cited:
        ordinary = _PRICE_ORDINARY if _is_price(fact) else _FACT_ORDINARY
        if all(matches(condition, {fact: value}, as_of) for value in ordinary):
            return False
    priced = ({"price_usd": price} for price in _PRICE_ORDINARY)
    return not all(matches(condition, facts, as_of) for facts in priced)


def consolidate(
    store: CaseStore,
    *,
    now: datetime,
    agent_id: str,
    min_evidence: int = MIN_EVIDENCE,
    draft: Draft | None = None,
) -> ConsolidationResult:
    clock = as_utc(now)
    writer = draft or _draft
    considered = tuple(
        case
        for case in store.cases(clock)
        if case.agent_id == agent_id
        and case.outcome is not None
        and getattr(case.outcome, "status", None) == "settled"
        and getattr(case.outcome, "attribution", None) is not None
    )
    proposed: list[RuleVersion] = []
    gate = Gate(considered, now=clock)
    under = [case for case in gate.train if _lost_money(case)]
    observed = [
        case for case in gate.train if case.action != "skip" and _excess(case) is not None
    ]
    condition = _condition_from(under, observed)
    if condition is not None and len(under) >= min_evidence and promotable(condition, clock):
        under_ids = {case.id for case in under}
        evidence = tuple(case for case in considered if case.id in under_ids)
        fired = tuple(
            case
            for case in considered
            if case.action != "skip" and matches(condition, case.snapshot.facts, case.decided_at)
        )
        gate.consider(
            condition,
            text=writer(condition, evidence),
            evidence=evidence,
            handle="R-evidence",
            fired=fired,
            statistic=SKIPPED,
        )
    for rule in store.rule_versions(clock):
        if rule.agent_id != agent_id or rule.status != "current" or rule.effect.type != "skip":
            continue
        loosened = _too_cautious(rule, considered, clock)
        if loosened is None or not promotable(loosened, clock):
            continue
        fired_set = tuple(case for case in fired_by(rule, considered) if case.action == "skip")
        evidence = tuple(case for case in fired_set if _label(case) == "runner_missed")
        if not evidence:
            continue
        gate.consider(
            loosened,
            text=writer(loosened, evidence),
            evidence=evidence,
            handle=f"{rule.handle}-loose",
            fired=fired_set,
            undoings=len(evidence),
            family=False,
        )
    for screen in gate.accepted():
        proposed.append(_write(store, screen, clock, agent_id))
    return ConsolidationResult(
        considered=considered,
        proposed=tuple(proposed),
        known_at=clock,
        candidates_tried=gate.candidates_tried,
        screened=gate.screened(),
    )


def _write(store: CaseStore, screen: Screen, clock: datetime, agent_id: str) -> RuleVersion:
    evidence = tuple(case.id for case in screen.evidence)
    version = RuleVersion(
        id=f"rv_{screen.handle}_{clock.strftime('%Y%m%dT%H%M%S%f')}",
        rule_id=f"rule_{screen.handle}",
        handle=screen.handle,
        agent_id=agent_id,
        condition=screen.condition,
        effect=RuleEffect(type="skip"),
        text=screen.text,
        evidence=evidence,
        valid_from=clock,
        known_at=clock,
        status="proposed",
        inputs=evidence,
        synthetic=all(case.synthetic for case in screen.evidence),
    )
    store.record_rule(version)
    return version


def _condition_from(cases: list[Case], considered: tuple[Case, ...] = ()) -> dict[str, Any] | None:
    """The shared fact whose threshold excludes the most other considered cases.

    A fact every token has would fire the condition on the cases that did not
    lose, and the fired set would then carry the mean back over the benchmark.
    """

    if not cases:
        return None
    shared = set(cases[0].snapshot.facts)
    for case in cases[1:]:
        shared &= set(case.snapshot.facts)
    members = {case.id for case in cases}
    others = [case for case in considered if case.id not in members]
    best: tuple[float, bool, str] | None = None
    chosen: dict[str, Any] | None = None
    for fact in shared:
        numbers = [_number(case.snapshot.facts.get(fact)) for case in cases]
        if any(number is None for number in numbers):
            continue
        values = [number for number in numbers if number is not None]
        condition = {"all": [{"fact": fact, "op": ">=", "value": min(values)}]}
        when = cases[0].decided_at
        if not all(matches(condition, case.snapshot.facts, case.decided_at) for case in cases):
            continue
        if not promotable(condition, when):
            continue
        excluded = sum(
            1 for case in others if not matches(condition, case.snapshot.facts, case.decided_at)
        )
        rank = (-float(excluded), _is_price(fact), fact)
        if best is None or rank < best:
            best, chosen = rank, condition
    return chosen


def _too_cautious(rule: RuleVersion, cases: tuple[Case, ...], clock: datetime) -> dict[str, Any] | None:
    missed = saved = 0
    for case in cases:
        if case.action != "skip" or case.recalled is None:
            continue
        if not any(item.id == rule.id and item.matched for item in case.recalled.retrieved):
            continue
        excess = _excess(case)
        if _label(case) == "runner_missed":
            missed += 1
        elif _label(case) == "dump_avoided" and excess is not None and excess <= 0:
            saved += 1
    if missed <= saved:
        return None
    leaf = _leaf(rule.condition)
    if leaf is None or not isinstance(leaf.get("value"), (int, float)):
        return None
    loosened = dict(leaf)
    loosened["value"] = float(leaf["value"]) * 1.25
    condition = {"all": [loosened]}
    if matches(condition, {}, clock):
        return None
    return condition


def _is_price(fact: str) -> bool:
    return "price" in fact.lower()


def _cited_facts(condition: dict[str, Any]) -> tuple[str, ...]:
    found: list[str] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        fact = node.get("fact")
        if isinstance(fact, str):
            found.append(fact)
        for key in ("all", "any"):
            parts = node.get(key)
            if isinstance(parts, list):
                for part in parts:
                    walk(part)
        if isinstance(node.get("not"), dict):
            walk(node["not"])

    walk(condition)
    return tuple(dict.fromkeys(found))


def _leaf(condition: dict[str, Any]) -> dict[str, Any] | None:
    parts = condition.get("all")
    if isinstance(parts, list) and parts and isinstance(parts[0], dict) and "fact" in parts[0]:
        return dict(parts[0])
    if "fact" in condition:
        return dict(condition)
    return None


def _draft(condition: dict[str, Any], cases: tuple[Case, ...]) -> str:
    leaf = _leaf(condition) or {}
    return (
        f"Proposed skip when {leaf.get('fact')} {leaf.get('op')} {leaf.get('value')}. "
        f"Evidence: {len(cases)} settled cases. Not promoted."
    )


def _label(case: Case) -> str | None:
    outcome = case.outcome
    if outcome is None or getattr(outcome, "status", None) == "pending":
        return None
    return getattr(outcome, "label", None)


def _excess(case: Case) -> float | None:
    attribution = getattr(case.outcome, "attribution", None)
    if attribution is None:
        return None
    return attribution.excess_return_pct


def _lost_money(case: Case) -> bool:
    """True when the decision a settled case recorded lost money.

    Evidence is the realized return, not the excess. A favourite bet is priced
    at the benchmark's own price, so its excess is zero by construction, win or
    lose, and an excess filter hides every prediction case from proposal. The
    gate screens each candidate on what a skip in its fired cases would have
    earned, so admitting a case here can only add a hypothesis, never promote
    one. A skip is not a decision that lost: it takes no position, and its
    decision return is a counterfactual.
    """

    if case.action == "skip":
        return False
    attribution = getattr(case.outcome, "attribution", None)
    if attribution is None:
        return False
    realized = attribution.decision_return_pct
    return realized is not None and realized < 0


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
