"""Propose rule versions from settled cases. Promotion is a separate write.

A proposal's condition is built from a fact the evidence shares. It is never
`price_usd > 0`, which matches every token. A condition that matches every
priced token cannot be promoted.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from math import comb
from typing import Any

from prior.core.conditions import matches
from prior.core.models import Case, RuleEffect, RuleVersion
from prior.core.time import as_utc
from prior.store.ports import CaseStore

MIN_EVIDENCE = 8
FDR_Q = 0.1
_PRICE_ORDINARY = (0.01, 0.5, 1.0, 100.0)
_FACT_ORDINARY = (0, 1, 10, 40, 70, 100)
Draft = Callable[[dict[str, Any], tuple[Case, ...]], str]


@dataclass(frozen=True)
class ConsolidationResult:
    considered: tuple[Case, ...]
    proposed: tuple[RuleVersion, ...]
    known_at: datetime
    candidates_tried: int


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
    candidates = 0
    under = [
        case
        for case in considered
        if case.action != "skip" and _excess(case) is not None and _excess(case) < 0
    ]
    condition = _condition_from(under)
    if condition is not None and len(under) >= min_evidence and promotable(condition, clock):
        candidates += 1
        matched = [
            case
            for case in considered
            if case.action != "skip"
            and _excess(case) is not None
            and matches(condition, case.snapshot.facts, case.decided_at)
        ]
        hits = sum(1 for case in matched if _excess(case) is not None and _excess(case) < 0)
        if _passes_fdr(hits, len(matched)):
            proposed.append(_write(store, under, condition, clock, agent_id, writer, handle="R-evidence"))
    for rule in store.rule_versions(clock):
        if rule.agent_id != agent_id or rule.status != "current" or rule.effect.type != "skip":
            continue
        loosened = _too_cautious(rule, considered, clock)
        if loosened is None or not promotable(loosened, clock):
            continue
        candidates += 1
        evidence = tuple(case.id for case in considered if _label(case) == "runner_missed")
        if len(evidence) < 1:
            continue
        proposed.append(
            _write(store, [case for case in considered if case.id in evidence], loosened, clock, agent_id, writer, handle=f"{rule.handle}-loose")
        )
    return ConsolidationResult(
        considered=considered,
        proposed=tuple(proposed),
        known_at=clock,
        candidates_tried=candidates,
    )


def _write(store, cases, condition, clock, agent_id, writer: Draft, *, handle: str) -> RuleVersion:
    evidence = tuple(case.id for case in cases)
    version = RuleVersion(
        id=f"rv_{handle}_{clock.strftime('%Y%m%dT%H%M%S%f')}",
        rule_id=f"rule_{handle}",
        handle=handle,
        agent_id=agent_id,
        condition=condition,
        effect=RuleEffect(type="skip"),
        text=writer(condition, tuple(cases)),
        evidence=evidence,
        valid_from=clock,
        known_at=clock,
        status="proposed",
        inputs=evidence,
        synthetic=all(case.synthetic for case in cases),
    )
    store.record_rule(version)
    return version


def _condition_from(cases: list[Case]) -> dict[str, Any] | None:
    if not cases:
        return None
    shared = set(cases[0].snapshot.facts)
    for case in cases[1:]:
        shared &= set(case.snapshot.facts)
    for fact in sorted(shared, key=lambda fact: (_is_price(fact), fact)):
        values = [_number(case.snapshot.facts.get(fact)) for case in cases]
        if any(value is None for value in values):
            continue
        numbers = [value for value in values if value is not None]
        threshold = min(numbers)
        condition = {"all": [{"fact": fact, "op": ">=", "value": threshold}]}
        when = cases[0].decided_at
        if not all(matches(condition, case.snapshot.facts, case.decided_at) for case in cases):
            continue
        if not promotable(condition, when):
            continue
        return condition
    return None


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


def _passes_fdr(hits: int, matched: int) -> bool:
    """Gate a candidate on the chance that its loss count is a coin flip.

    hits of matched cases losing is evidence only when a fair coin rarely
    produces that many; testing one candidate at a time makes the
    Benjamini-Hochberg q its own p-value. Both counts read only non-skip
    cases with a known excess: a skip carries the benchmark's return into
    the ledger rather than an observation of the rule, so a skip can neither
    induce a proposal nor help one pass its gate.
    """

    if hits < 1 or matched < hits:
        return False
    p_value = _binomial_tail(hits, matched)
    return benjamini_hochberg_q([p_value])[0] <= FDR_Q


def _binomial_tail(hits: int, matched: int) -> float:
    """P(X >= hits) for X ~ Binomial(matched, 0.5)."""

    return sum(comb(matched, k) for k in range(hits, matched + 1)) / 2**matched


def benjamini_hochberg_q(p_values: list[float]) -> list[float]:
    indexed = sorted(enumerate(p_values), key=lambda item: item[1])
    q_values = [1.0] * len(p_values)
    running = 1.0
    count = len(p_values)
    for rank, (index, p_value) in enumerate(reversed(indexed), start=1):
        position = count - rank + 1
        running = min(running, p_value * count / position)
        q_values[index] = running
    return q_values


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


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
