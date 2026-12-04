"""Knowledge-time partition. Timestamps are tracemind UTC values, not a second clock."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from prior.checklist.time import as_utc, format_utc, parse_utc

__all__ = ["ExcludedAsFuture", "VisibleAt", "as_utc", "format_utc", "parse_utc", "visible_at"]


@dataclass(frozen=True)
class ExcludedAsFuture:
    outcomes: int = 0
    rule_versions: int = 0
    cases: int = 0


@dataclass(frozen=True)
class VisibleAt:
    as_of: datetime
    cases: tuple[Any, ...]
    outcomes: tuple[Any, ...]
    rule_versions: tuple[Any, ...]
    subjects: tuple[Any, ...]
    pending_outcome_case_ids: frozenset[str]
    excluded_as_future: ExcludedAsFuture = field(default_factory=ExcludedAsFuture)
    closed_rule_versions: tuple[Any, ...] = ()


def visible_at(rows: dict[str, tuple[Any, ...]], t: datetime) -> VisibleAt:
    """Partition a full row snapshot at T. Callers do not pre-filter."""
    cutoff = as_utc(t)
    visible_cases: list[Any] = []
    future_cases = 0
    for case in rows["cases"]:
        if case.known_at <= cutoff and case.decided_at <= cutoff:
            visible_cases.append(case)
        elif case.known_at > cutoff or case.decided_at > cutoff:
            future_cases += 1

    visible_outcomes: list[Any] = []
    future_outcomes = 0
    by_case: dict[str, list[Any]] = {}
    for outcome in rows["outcomes"]:
        by_case.setdefault(outcome.case_id, []).append(outcome)
        if outcome.known_at <= cutoff and outcome.settled_at <= cutoff:
            visible_outcomes.append(outcome)
        elif outcome.known_at > cutoff or outcome.settled_at > cutoff:
            future_outcomes += 1

    visible_rules: list[Any] = []
    closed_rules: list[Any] = []
    future_rules = 0
    for rule in rows["rule_versions"]:
        if _rule_visible(rule, cutoff):
            visible_rules.append(rule)
        elif rule.known_at > cutoff or rule.valid_from > cutoff:
            future_rules += 1
        else:
            closed_rules.append(rule)

    latest: dict[str, Any] = {}
    for outcome in visible_outcomes:
        current = latest.get(outcome.case_id)
        if current is None or outcome.version > current.version:
            latest[outcome.case_id] = outcome

    pending = frozenset(case_id for case_id, versions in by_case.items() if case_id not in latest and versions)
    cased = []
    for case in visible_cases:
        outcome = latest.get(case.id)
        if outcome is not None:
            cased.append(case.model_copy(update={"outcome": outcome}))
        elif case.id in pending:
            cased.append(case.model_copy(update={"outcome": _pending(case.id)}))
        else:
            cased.append(case)

    return VisibleAt(
        as_of=cutoff,
        cases=tuple(cased),
        outcomes=tuple(latest.values()),
        rule_versions=tuple(visible_rules),
        subjects=tuple(subject for subject in rows["subjects"] if subject.known_at <= cutoff),
        pending_outcome_case_ids=pending,
        closed_rule_versions=tuple(closed_rules),
        excluded_as_future=ExcludedAsFuture(
            outcomes=future_outcomes,
            rule_versions=future_rules,
            cases=future_cases,
        ),
    )


def _rule_visible(rule: Any, cutoff: datetime) -> bool:
    if rule.known_at > cutoff or rule.valid_from > cutoff:
        return False
    if rule.valid_to is not None and not cutoff < rule.valid_to:
        return False
    return True


def _pending(case_id: str) -> Any:
    from prior.core.models import OutcomePending

    return OutcomePending(case_id=case_id)
