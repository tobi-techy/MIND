"""Rules: version stacks, evidence, stats, approve and pause."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from fastapi.responses import JSONResponse

from prior.core.errors import PriorError
from prior.core.models import Case, Outcome, RuleChange, RuleVersion

from prior.api.routes.common import (
    POSITIVE_LABELS,
    Context,
    as_of,
    change_view,
    format_utc,
    limit,
    memory_item,
    outcomes_by_case,
    page,
    saved_usd,
)


def list_rules(ctx: Context) -> JSONResponse:
    cutoff = as_of(ctx.query)
    lineages = _lineages(ctx.store.memory_versions(cutoff), ctx.agent_id)
    cases = ctx.store.cases(cutoff)
    outcomes = outcomes_by_case(ctx.store, cutoff)
    changes = _changes(ctx.store.rule_changes(cutoff))
    rows = [
        _rule_out(versions, cases, outcomes, changes)
        for versions in lineages.values()
        if _rule_matches(versions, ctx.query)
    ]
    rows.sort(key=lambda row: (row["handle"].lower(), row["rule_id"]))
    return page(rows, limit(ctx.query), ctx.query.get("cursor"))


def get_rule(ctx: Context, rule_id: str) -> JSONResponse:
    cutoff = as_of(ctx.query)
    lineages = _lineages(ctx.store.memory_versions(cutoff), ctx.agent_id)
    versions = _find(lineages, rule_id)
    if versions is None:
        raise PriorError("not_found", f"no rule {rule_id}")
    changes = _changes(ctx.store.rule_changes(cutoff))
    return JSONResponse(_rule_out(versions, ctx.store.cases(cutoff), outcomes_by_case(ctx.store, cutoff), changes))


def approve_rule(ctx: Context, rule_id: str) -> JSONResponse:
    now = datetime.now(timezone.utc)
    lineages = _lineages(ctx.store.memory_versions(now), ctx.agent_id)
    versions = _find(lineages, rule_id)
    if versions is None:
        raise PriorError("not_found", f"no rule {rule_id}")
    target = _newest(versions, status="proposed")
    if target is None:
        if any(version.status in {"replaced", "revoked"} for version in versions):
            raise PriorError("conflict", "a replaced or revoked version is not approved")
        raise PriorError("invalid_request", "only a proposed version is approved", "status")
    old_current = _newest(versions, status="current")
    promoted = _next_version(
        target,
        now,
        versions,
        status="current",
        suffix="approved",
        valid_to=None,
        inputs=target.inputs or target.evidence,
    )
    ctx.store.record_rule(promoted)
    for replaced in (old_current, target):
        if replaced is not None:
            ctx.store.record_rule_change(
                RuleChange(
                    id=f"rch_{promoted.id}_{replaced.id}",
                    rule_version_id=replaced.id,
                    change="replaced",
                    at=now,
                    known_at=now,
                    synthetic=replaced.synthetic,
                )
            )
    return JSONResponse(memory_item(promoted))


def pause_rule(ctx: Context, rule_id: str) -> JSONResponse:
    now = datetime.now(timezone.utc)
    lineages = _lineages(ctx.store.memory_versions(now), ctx.agent_id)
    versions = _find(lineages, rule_id)
    if versions is None:
        raise PriorError("not_found", f"no rule {rule_id}")
    target = _newest(versions, status="current")
    if target is None:
        raise PriorError("invalid_request", "only a current version is paused", "status")
    paused = _next_version(
        target,
        now,
        versions,
        status="paused",
        suffix="paused",
        valid_to=None,
        inputs=target.inputs or target.evidence,
    )
    ctx.store.record_rule(paused)
    ctx.store.record_rule_change(
        RuleChange(
            id=f"rch_{paused.id}",
            rule_version_id=target.id,
            change="replaced",
            at=now,
            known_at=now,
            synthetic=target.synthetic,
        )
    )
    return JSONResponse(memory_item(paused))


def _lineages(versions: tuple[RuleVersion, ...], agent_id: str) -> dict[str, list[RuleVersion]]:
    lineages: dict[str, list[RuleVersion]] = {}
    for version in versions:
        if version.agent_id == agent_id:
            lineages.setdefault(version.rule_id, []).append(version)
    for versions in lineages.values():
        versions.sort(key=lambda item: (item.version, item.known_at, item.id))
    return lineages


def _find(lineages: Mapping[str, list[RuleVersion]], rule_id: str) -> list[RuleVersion] | None:
    for versions in lineages.values():
        if any(version.id == rule_id for version in versions):
            return versions
        if any(version.rule_id == rule_id or version.handle == rule_id for version in versions):
            return versions
    return None


def _newest(versions: list[RuleVersion], *, status: str) -> RuleVersion | None:
    found = [version for version in versions if version.status == status]
    if not found:
        return None
    return max(found, key=lambda version: (version.version, version.known_at, version.id))


def _next_version(
    target: RuleVersion,
    now: datetime,
    versions: list[RuleVersion],
    *,
    status: str,
    suffix: str,
    valid_to: datetime | None,
    inputs: tuple[str, ...],
) -> RuleVersion:
    return RuleVersion(
        id=f"{target.id}_{suffix}_{now.strftime('%Y%m%dT%H%M%S%f')}",
        rule_id=target.rule_id,
        handle=target.handle,
        agent_id=target.agent_id,
        subject_id=target.subject_id,
        kind=target.kind,
        version=max(version.version for version in versions) + 1,
        condition=target.condition,
        effect=target.effect,
        text=target.text,
        evidence=target.evidence,
        valid_from=now,
        valid_to=valid_to,
        known_at=now,
        inputs=inputs,
        status=status,
        synthetic=target.synthetic,
    )


def _changes(changes: tuple[RuleChange, ...]) -> dict[str, RuleChange]:
    latest: dict[str, RuleChange] = {}
    for change in changes:
        found = latest.get(change.rule_version_id)
        if found is None or (change.at, change.id) > (found.at, found.id):
            latest[change.rule_version_id] = change
    return latest


def _rule_matches(versions: list[RuleVersion], query: Mapping[str, str]) -> bool:
    newest = versions[-1]
    if query.get("kind") and newest.kind != query.get("kind"):
        return False
    if query.get("status") and newest.status != query.get("status"):
        return False
    if query.get("subject") and newest.subject_id != query.get("subject"):
        return False
    if query.get("scope") == "agent" and newest.subject_id is not None:
        return False
    if query.get("scope") == "subject" and newest.subject_id is None:
        return False
    needle = query.get("q")
    if needle:
        text = f"{newest.handle} {newest.text}".lower()
        if needle.lower() not in text:
            return False
    return True


def _rule_out(
    versions: list[RuleVersion],
    cases: tuple[Case, ...],
    outcomes: Mapping[str, Outcome],
    changes: Mapping[str, RuleChange],
) -> dict[str, Any]:
    newest = versions[-1]
    version_ids = {version.id for version in versions}
    evidence = _evidence(versions)
    stats = _stats(versions, version_ids, cases, outcomes)
    return {
        "id": newest.rule_id,
        "rule_id": newest.rule_id,
        "handle": newest.handle,
        "agent_id": newest.agent_id,
        "subject_id": newest.subject_id,
        "kind": newest.kind,
        "status": newest.status,
        "version": newest.version,
        "text": newest.text,
        "condition": newest.condition,
        "effect": newest.effect.model_dump(mode="json"),
        "evidence": evidence,
        "evidence_count": len(evidence),
        "valid_from": format_utc(newest.valid_from),
        "valid_to": format_utc(newest.valid_to) if newest.valid_to else None,
        "known_at": format_utc(newest.known_at),
        "synthetic": newest.synthetic,
        "stats": stats,
        "versions": [
            {
                **memory_item(version),
                "change": change_view(changes[version.id]) if version.id in changes else None,
            }
            for version in versions
        ],
    }


def _evidence(versions: list[RuleVersion]) -> list[str]:
    seen: list[str] = []
    for version in versions:
        for case_id in version.evidence:
            if case_id not in seen:
                seen.append(case_id)
    return seen


def _stats(
    versions: list[RuleVersion],
    version_ids: set[str],
    cases: tuple[Case, ...],
    outcomes: Mapping[str, Outcome],
) -> dict[str, Any]:
    fired = 0
    saved = 0.0
    missed = 0.0
    dumps = 0
    runners = 0
    for case in cases:
        recalled = case.recalled
        if recalled is None:
            continue
        touched = [
            item
            for item in recalled.retrieved
            if item.type == "rule" and item.id in version_ids and item.matched is True
        ]
        if not touched:
            continue
        fired += 1
        outcome = outcomes.get(case.id)
        if outcome is None or outcome.status == "pending":
            continue
        if outcome.label == "dump_avoided":
            dumps += 1
            saved += saved_usd(outcome)
        elif outcome.label == "runner_missed":
            runners += 1
            missed += _missed(outcome)
    return {
        "fired": fired,
        "saved_usd": round(saved, 6),
        "missed_usd": round(missed, 6),
        "dumps_avoided": dumps,
        "runners_missed": runners,
        "hit_rate": round(saved / (saved + missed), 4) if saved + missed > 0 else 0.0,
    }


def _missed(outcome: Outcome) -> float:
    amount = outcome.counterfactual_pnl_usd
    if amount is None:
        amount = outcome.pnl_usd
    return max(0.0, amount or 0.0)


ROUTES = [
    ("/rules", "GET", "read", list_rules),
    ("/rules/{rule_id}", "GET", "read", get_rule),
    ("/rules/{rule_id}/approve", "POST", "admin", approve_rule),
    ("/rules/{rule_id}/pause", "POST", "admin", pause_rule),
]
