"""The decision layer. Deterministic given (context, retrieved memory): no clock, no LLM."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from prior.core.conditions import matches
from prior.core.models import Case, RuleVersion
from prior.core.time import as_utc
from prior.services.similar import Neighbour

DecisionHint = Literal["skip", "size_down", "proceed"]
SKIP: DecisionHint = "skip"
SIZE_DOWN: DecisionHint = "size_down"
PROCEED: DecisionHint = "proceed"


def excess(case: Case) -> float | None:
    attribution = getattr(getattr(case, "outcome", None), "attribution", None)
    if attribution is None:
        return None
    return attribution.excess_return_pct


def decide(
    facts: dict[str, Any],
    *,
    rules: tuple[RuleVersion, ...],
    neighbours: tuple[Neighbour, ...],
    cutoff: datetime,
) -> tuple[DecisionHint, float | None]:
    """Skip beats size down beats proceed. Neighbour losses are skip evidence.

    A playbook that prefers taking in this situation overrides the neighbour
    evidence, because its cases are the ones where a lookalike settled at a loss
    and the decision still paid. It never overrides an explicit skip rule: a
    rule names a situation a human or the learner refused, and what a playbook
    learned from the winners of an earlier book cannot revoke that.
    """

    clock = as_utc(cutoff)
    multiplier: float | None = None
    preferred = False
    for rule in rules:
        if not _usable(rule, clock) or not matches(rule.condition, facts, clock):
            continue
        if rule.effect.type == "skip":
            return SKIP, None
        if rule.effect.type == "prefer":
            preferred = True
        if rule.effect.type == "size_multiplier" and rule.effect.value is not None:
            value = min(max(float(rule.effect.value), 0.0), 1.0)
            multiplier = value if multiplier is None else min(multiplier, value)
    if not preferred and _lost(neighbours, clock):
        return SKIP, None
    if multiplier is not None and multiplier < 1.0:
        return SIZE_DOWN, multiplier
    return PROCEED, None


def _lost(neighbours: tuple[Neighbour, ...], clock: datetime) -> bool:
    for neighbour in neighbours:
        outcome = neighbour.case.outcome
        if outcome is None or getattr(outcome, "status", None) != "settled":
            continue
        if getattr(outcome, "label", None) != "loss":
            continue
        if as_utc(getattr(outcome, "known_at")) > clock:
            continue
        if (excess(neighbour.case) or 0.0) < 0:
            return True
    return False


def _usable(rule: RuleVersion, clock: datetime) -> bool:
    if rule.status != "current" or rule.known_at > clock or rule.valid_from > clock:
        return False
    return rule.valid_to is None or clock < rule.valid_to
