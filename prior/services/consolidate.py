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
from prior.services.gate_stats import (
    FDR_Q,
    MIN_EVIDENCE,
    SKIPPED,
    Gate,
    Screen,
    benjamini_hochberg_q,
    fired_by,
)
from prior.store.ports import CaseStore

__all__ = (
    "FDR_Q",
    "MIN_EVIDENCE",
    "ConsolidationResult",
    "benjamini_hochberg_q",
    "consolidate",
    "promotable",
)

_PRICE_ORDINARY = (0.01, 0.5, 1.0, 100.0)
_FACT_ORDINARY = (0, 1, 10, 40, 70, 100)
Draft = Callable[[dict[str, Any], tuple[Case, ...]], str]


@dataclass(frozen=True)
class ConsolidationResult:
    """What a run searched, and what survived the correction.

    `candidates_tried` counts every candidate the gate saw, a loosening
    included. `family` counts the discovery candidates alone, the family
    Benjamini-Hochberg prices: a report reads it as how many conditions the
    search paid for, which is what makes the run's one surviving condition
    mean something.
    """

    considered: tuple[Case, ...]
    proposed: tuple[RuleVersion, ...]
    known_at: datetime
    candidates_tried: int
    family: int = 0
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
    gate = Gate(considered, now=clock, min_evidence=min_evidence)
    under = tuple(case for case in gate.train if _lost_money(case))
    family = 0
    if len(under) >= min_evidence:
        for condition in _conditions(under, considered):
            if not promotable(condition, clock):
                continue
            evidence = tuple(
                case for case in under if matches(condition, case.snapshot.facts, case.decided_at)
            )
            family += 1
            gate.consider(
                condition,
                text=writer(condition, evidence),
                evidence=evidence,
                handle=_handle(condition),
                statistic=SKIPPED,
            )
    for rule in store.rule_versions(clock):
        if rule.agent_id != agent_id or rule.status != "current" or rule.effect.type != "skip":
            continue
        loosened = _too_cautious(rule, considered, clock)
        if loosened is None or not promotable(loosened, clock):
            continue
        fired_set = tuple(case for case in fired_by(rule, considered) if case.action == "skip")
        evidence = tuple(case for case in fired_set if _would_have_won(case))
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
        family=family,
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


def _conditions(under: tuple[Case, ...], considered: tuple[Case, ...]) -> tuple[dict[str, Any], ...]:
    """Every condition the derivation evaluates, one per fact the losses share.

    A candidate is the fact and the tightest threshold that still covers every
    losing case, which is the condition this module has always built: the
    threshold is not a free parameter, so the only choice the search makes is
    which fact to cite, and each fact's candidate is registered whether or not
    it screens. That is what puts the search inside the correction's family.

    A condition every settled case already answers is no hypothesis about this
    book, so it is not registered: a blanket skip is the one rule the module
    refuses to propose. Two facts that answer the same cases are one hypothesis
    about this book, so only the first of them is registered. Both counts are
    match counts over the settled cases, never outcomes.
    """

    if not under:
        return ()
    shared = set(under[0].snapshot.facts)
    for case in under[1:]:
        shared &= set(case.snapshot.facts)
    conditions: list[dict[str, Any]] = []
    fired_sets: set[frozenset[str]] = set()
    blanket = len(considered)
    for fact in sorted(shared):
        numbers = [_number(case.snapshot.facts.get(fact)) for case in under]
        if any(number is None for number in numbers):
            continue
        condition = {"all": [{"fact": fact, "op": ">=", "value": min(numbers)}]}
        if not all(matches(condition, case.snapshot.facts, case.decided_at) for case in under):
            continue
        fired = frozenset(
            case.id
            for case in considered
            if matches(condition, case.snapshot.facts, case.decided_at)
        )
        if len(fired) >= blanket or fired in fired_sets:
            continue
        fired_sets.add(fired)
        conditions.append(condition)
    return tuple(conditions)


def _handle(condition: dict[str, Any]) -> str:
    """A rule handle naming the condition, so a run's id says what it searched."""

    leaf = _leaf(condition) or {}
    fact = str(leaf.get("fact"))
    op = {"<=": "le", ">=": "ge", "==": "eq", "!=": "ne", "<": "lt", ">": "gt"}.get(str(leaf.get("op")), "op")
    value = leaf.get("value")
    shown = f"{value:.6g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)
    slug = "".join(character if character.isalnum() or character in "._-" else "_" for character in f"{fact}-{op}-{shown}")
    return f"R-{slug}"


def _would_have_won(case: Case) -> bool:
    """True when the trade a rule refused would have beaten the benchmark.

    A skip is scored as holding nothing, so its excess is the negative of the
    benchmark's own return: a negative excess is a trade that would have won.
    The label said the same thing only at its 2x and half-entry thresholds, which
    a refusal between them never reached.
    """

    excess = _excess(case)
    return excess is not None and excess < 0


def _refused_by(rule: RuleVersion, case: Case) -> bool:
    """True when this rule is the refuser the skip recorded, or the one it matched.

    A store written before the blame was kept carries no refuser, so the retrieval
    log is the fallback: the same match test the recall made at decision time.
    """

    attribution = getattr(case.outcome, "attribution", None)
    refused_by = getattr(attribution, "refused_by", None) if attribution is not None else None
    if refused_by is not None:
        return refused_by in {f"rule:{rule.handle}", f"rule:{rule.id}"}
    return case.recalled is not None and any(
        item.id == rule.id and item.matched for item in case.recalled.retrieved
    )


def _too_cautious(rule: RuleVersion, cases: tuple[Case, ...], clock: datetime) -> dict[str, Any] | None:
    missed = saved = 0
    for case in cases:
        if case.action != "skip" or not _refused_by(rule, case):
            continue
        excess = _excess(case)
        if excess is None:
            continue
        if excess < 0:
            missed += 1
        else:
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
