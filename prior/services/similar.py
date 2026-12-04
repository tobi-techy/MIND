"""Nearest settled cases by shared numeric facts. Pure: no clock, no store, no prices invented."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from prior.core.models import Case
from prior.core.time import as_utc, format_utc

SIMILARITY_FLOOR = 0.5


@dataclass(frozen=True)
class Neighbour:
    case: Case
    similarity: float


def is_price(fact: str) -> bool:
    return "price" in fact.lower()


def numeric_facts(facts: dict[str, Any]) -> frozenset[str]:
    """Keys that carry a number. Bools and prices do not count toward similarity."""
    return frozenset(
        key
        for key, value in facts.items()
        if not isinstance(value, bool) and isinstance(value, (int, float)) and not is_price(key)
    )


def shares_fact(case: Case, other: Case) -> bool:
    return bool(numeric_facts(case.snapshot.facts) & numeric_facts(other.snapshot.facts))


def similarity(facts: dict[str, Any], other: dict[str, Any]) -> float:
    """Jaccard over non-price numeric keys. Zero when either side has none."""
    left = numeric_facts(facts)
    right = numeric_facts(other)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def nearest(
    facts: dict[str, Any],
    cases: tuple[Case, ...],
    *,
    as_of: datetime,
    k: int = 3,
    mint: str | None = None,
    subject_id: str | None = None,
    exclude_ids: tuple[str, ...] = (),
) -> tuple[Neighbour, ...]:
    """Cases knowable at as_of that share enough of facts. Deterministic order."""
    cutoff = as_utc(as_of)
    excluded = set(exclude_ids)
    found: list[Neighbour] = []
    for case in cases:
        if case.id in excluded:
            continue
        if as_utc(case.decided_at) > cutoff or as_utc(case.known_at) > cutoff:
            continue
        outcome = case.outcome
        if outcome is not None and getattr(outcome, "known_at", None) is not None:
            if as_utc(outcome.known_at) > cutoff:
                continue
        if mint is not None and case.instrument.mint == mint:
            continue
        if subject_id is not None and case.subject_id not in (None, subject_id):
            continue
        score = similarity(facts, case.snapshot.facts)
        if score < SIMILARITY_FLOOR:
            continue
        found.append(Neighbour(case=case, similarity=score))
    found.sort(key=lambda item: (-item.similarity, item.case.id))
    return tuple(found[: max(k, 0)])


def summaries(neighbours: tuple[Neighbour, ...]) -> tuple[dict[str, Any], ...]:
    return tuple(_summary(item) for item in neighbours)


def _summary(neighbour: Neighbour) -> dict[str, Any]:
    case = neighbour.case
    outcome = case.outcome
    settled = outcome is not None and getattr(outcome, "status", None) == "settled"
    return {
        "id": case.id,
        "symbol": case.instrument.symbol,
        "label": getattr(outcome, "label", None) if settled else None,
        "pnl_pct": getattr(outcome, "pnl_pct", None) if settled else None,
        "similarity": neighbour.similarity,
        "known_at": format_utc(as_utc(getattr(outcome, "known_at", None) or case.known_at)),
    }
