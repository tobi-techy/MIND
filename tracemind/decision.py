"""Deterministic checklist. Same function for an empty memory list and a later one.

Hard declines are not overridable. Thresholds below are pre-registered. They are not
tuned on a holdout. Baseline is `decide(context, [])`.
"""

from __future__ import annotations

import logging
from typing import Any, Sequence

from tracemind.filter import point_in_time_filter
from tracemind.models import Clause, Context, Decision, Skill
from tracemind.time import as_utc, parse_utc

log = logging.getLogger(__name__)

THIN_LIQUIDITY_USD = 15_000
TOO_NEW_HOURS = 48


def decide(context: Context, memories: Sequence[Any] | None = None) -> Decision:
    if context.decision_time is None:
        raise ValueError("context.decision_time is required")
    memories = list(memories or [])

    def decline(reason: str) -> Decision:
        return Decision(action="decline", reason=reason)

    if _is_true(context, "mint_authority_active"):
        return decline("mint_authority")
    if _is_true(context, "freeze_authority_active"):
        return decline("freeze_authority")
    if _is_true(context, "lp_removed"):
        return decline("lp_removed")

    skills, facts = _split_memories(memories, context)
    skills = _skills_valid_at(skills, context.decision_time)
    view = _view(context, facts)
    selected = [skill for skill in skills if _applies(skill, view)]
    for skill in selected:
        if skill.action == "decline":
            return decline(skill.id)

    soft: list[str] = []
    liquidity = _number(context, "liquidity_usd")
    if liquidity is not None and liquidity < THIN_LIQUIDITY_USD:
        soft.append("thin_liquidity")
    age = _number(context, "token_age_hours")
    if age is not None and age < TOO_NEW_HOURS:
        soft.append("too_new")

    covered = _covered(selected, soft)
    remaining = [reason for reason in soft if reason not in covered]
    if remaining:
        return decline(remaining[0])
    return Decision(action="accept", reason=None)


def _is_true(context: Context, name: str) -> bool:
    return context.has(name) and context.get(name) is True


def _number(context: Context, name: str) -> int | float | None:
    if not context.has(name):
        return None
    value = context.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _split_memories(memories: Sequence[Any], context: Context) -> tuple[list[Skill], dict[str, Any]]:
    skills: list[Skill] = []
    timed: list[Any] = []
    for item in memories:
        if _looks_like_skill(item):
            skills.append(_skill(item))
            continue
        timed.append(item)
    visible = point_in_time_filter(timed, context.decision_time)
    facts: dict[str, Any] = {}
    for item in visible:
        parsed = _memory_fact(item, context)
        if parsed is None:
            continue
        field, value = parsed
        if context.has(field):
            log.info("memory field %s not merged over current-token fact", field)
            continue
        facts[field] = value
    return skills, facts


def _looks_like_skill(item: Any) -> bool:
    if isinstance(item, Skill):
        return True
    if isinstance(item, dict):
        return "applies_when" in item and "action" in item
    return hasattr(item, "applies_when") and hasattr(item, "action") and hasattr(item, "id")


def _skill(item: Any) -> Skill:
    if isinstance(item, Skill):
        return item
    if isinstance(item, dict):
        return Skill.model_validate(item)
    return Skill.model_validate(
        {
            "id": item.id,
            "version": getattr(item, "version", 1),
            "valid_from": getattr(item, "valid_from", None),
            "action": item.action,
            "applies_when": item.applies_when,
            "overrides": getattr(item, "overrides", []),
        }
    )


def _skills_valid_at(skills: Sequence[Skill], decision_time) -> list[Skill]:
    eligible: list[Skill] = []
    for skill in skills:
        if skill.valid_from is None:
            log.info("skill %s v%s has no valid_from; not applied", skill.id, skill.version)
            continue
        if skill.valid_from > decision_time:
            log.info("skill %s v%s valid_from is after decision_time; not applied", skill.id, skill.version)
            continue
        eligible.append(skill)
    latest: dict[str, Skill] = {}
    for skill in eligible:
        current = latest.get(skill.id)
        if current is None or skill.version > current.version:
            latest[skill.id] = skill
    chosen: list[Skill] = []
    seen: set[str] = set()
    for skill in eligible:
        if skill.id in seen:
            continue
        seen.add(skill.id)
        chosen.append(latest[skill.id])
    return chosen


def _memory_fact(item: Any, context: Context) -> tuple[str, Any] | None:
    if isinstance(item, dict):
        field = item.get("field") or item.get("predicate")
        value = item.get("value")
        as_of = item.get("as_of")
    else:
        field = getattr(item, "field", None) or getattr(item, "predicate", None)
        value = getattr(item, "value", None)
        as_of = getattr(item, "as_of", None)
    if not _memory_scope_applies(item, context):
        return None
    if not isinstance(field, str) or not field or as_of is None:
        return None
    if isinstance(as_of, str):
        as_of = parse_utc(as_of)
    else:
        as_of = as_utc(as_of)
    if as_of > context.decision_time:
        return None
    return field, value


def _memory_scope_applies(item: Any, context: Context) -> bool:
    mint = _attr(item, "mint")
    pattern = _attr(item, "pattern")
    if isinstance(mint, str) and mint and mint != context.mint:
        log.info("memory for mint %s not applied to %s", mint, context.mint)
        return False
    if not (isinstance(mint, str) and mint) and not (isinstance(pattern, str) and pattern):
        log.info("memory has no mint or pattern; not applied")
        return False
    return True


def _attr(item: Any, name: str) -> Any:
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def _view(context: Context, facts: dict[str, Any]) -> dict[str, Any]:
    view = {name: context.get(name) for name in context.facts if context.has(name)}
    view.update(facts)
    return view


def _applies(skill: Skill, view: dict[str, Any]) -> bool:
    return all(_clause_matches(clause, view) for clause in skill.applies_when)


def _clause_matches(clause: Clause, view: dict[str, Any]) -> bool:
    if clause.field not in view:
        return False
    left = view[clause.field]
    if left is None:
        log.info("clause %s %s did not match; value is missing", clause.field, clause.op)
        return False
    right = clause.value
    op = clause.op
    try:
        if op == "eq":
            return left == right
        if op == "ne":
            return left != right
        if op == "lt":
            return left < right
        if op == "lte":
            return left <= right
        if op == "gt":
            return left > right
        if op == "gte":
            return left >= right
    except TypeError:
        log.info("clause %s %s did not match; value is not comparable", clause.field, clause.op)
        return False
    raise ValueError(f"unknown applies_when op: {op}")


def _covered(selected: Sequence[Skill], soft: Sequence[str]) -> set[str]:
    soft_set = set(soft)
    covered: set[str] = set()
    for skill in selected:
        if skill.action != "accept":
            continue
        overlap = set(skill.overrides) & soft_set
        if overlap:
            covered |= overlap
    return covered
