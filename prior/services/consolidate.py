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
from prior.store.ports import CaseStore

MIN_EVIDENCE = 8
FDR_Q = 0.1
_PRICE_FACTS = frozenset({"price_usd", "sol_price_usd"})
Draft = Callable[[dict[str, Any], tuple[Case, ...]], str]


@dataclass(frozen=True)
class ConsolidationResult:
    considered: tuple[Case, ...]
    proposed: tuple[RuleVersion, ...]
    known_at: datetime
    candidates_tried: int


def promotable(condition: dict[str, Any], as_of: datetime) -> bool:
    """False when the condition would skip every token that has a price."""

    priced = ({"price_usd": price} for price in (0.01, 1.0, 100.0))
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
    losses = [case for case in considered if _label(case) == "loss" and _excess(case) is not None and _excess(case) < 0]
    condition = _condition_from(losses)
    if condition is not None and len(losses) >= min_evidence and promotable(condition, clock):
        candidates += 1
        if _passes_fdr(len(losses)):
            proposed.append(_write(store, losses, condition, clock, agent_id, writer, handle="R-evidence"))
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
    shared -= _PRICE_FACTS
    for fact in sorted(shared):
        values = [_number(case.snapshot.facts.get(fact)) for case in cases]
        if any(value is None for value in values):
            continue
        numbers = [value for value in values if value is not None]
        threshold = min(numbers)
        condition = {"all": [{"fact": fact, "op": ">=", "value": threshold}]}
        if all(matches(condition, case.snapshot.facts, case.decided_at) for case in cases):
            return condition
    return None


def _too_cautious(rule: RuleVersion, cases: tuple[Case, ...], clock: datetime) -> dict[str, Any] | None:
    missed = saved = 0
    for case in cases:
        if case.action != "skip" or case.recalled is None:
            continue
        if not any(item.id == rule.id and item.matched for item in case.recalled.retrieved):
            continue
        if _label(case) == "runner_missed":
            missed += 1
        elif _label(case) == "dump_avoided":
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


def _leaf(condition: dict[str, Any]) -> dict[str, Any] | None:
    parts = condition.get("all")
    if isinstance(parts, list) and parts and isinstance(parts[0], dict) and "fact" in parts[0]:
        return dict(parts[0])
    if "fact" in condition:
        return dict(condition)
    return None


def _passes_fdr(n_negative: int) -> bool:
    if n_negative < 1:
        return False
    p_value = 0.5 ** n_negative
    return benjamini_hochberg_q([p_value])[0] <= FDR_Q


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
