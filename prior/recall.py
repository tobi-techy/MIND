"""Advisory recall. A matched skip rule hints skip. Otherwise proceed."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from prior.core.conditions import matches
from prior.core.errors import PriorError
from prior.core.models import RecallResult, RetrievedItem, RuleVersion, Snapshot
from prior.core.time import VisibleAt, as_utc


def recall(
    visible: VisibleAt,
    snapshot: Snapshot,
    as_of: datetime,
    *,
    agent_id: str,
    subject_id: str | None = None,
    trace_id: str | None = None,
) -> RecallResult:
    cutoff = as_utc(as_of)
    if snapshot.seen_at > cutoff:
        raise PriorError(
            "time_order_violation",
            "snapshot.seen_at must be at or before the recall cutoff",
            field="snapshot.seen_at",
        )
    if visible.as_of != cutoff:
        raise ValueError("recall must use the visible_at result for the same cutoff")
    rules: list[dict[str, object]] = []
    playbooks: list[dict[str, object]] = []
    retrieved: list[RetrievedItem] = []
    skip = False
    for version in visible.rule_versions:
        if not _in_scope(version, agent_id, subject_id) or version.status != "current":
            continue
        matched = matches(version.condition, snapshot.facts, cutoff)
        retrieved.append(
            RetrievedItem(
                type="playbook" if version.kind == "playbook" else "rule",
                id=version.id,
                known_at=version.known_at,
                matched=matched,
                score=None,
            )
        )
        view = {
            "id": version.id,
            "handle": version.handle,
            "version": version.version,
            "kind": version.kind,
            "effect": version.effect.model_dump(mode="json"),
            "text": version.text,
            "matched": matched,
            "known_at": version.known_at,
            "subject_id": version.subject_id,
        }
        if version.kind == "playbook":
            playbooks.append(view)
        else:
            rules.append(view)
            if matched and version.effect.type == "skip":
                skip = True
    retrieved.sort(key=lambda item: (item.type, item.id))
    known = [item.known_at for item in retrieved]
    return RecallResult(
        trace_id=trace_id or f"tr_{uuid4().hex}",
        as_of=cutoff,
        decision_hint="skip" if skip else "proceed",
        rules=tuple(rules),
        playbooks=tuple(playbooks),
        similar_cases=(),
        retrieved=tuple(retrieved),
        max_known_at=max(known) if known else None,
    )


def _in_scope(version: RuleVersion, agent_id: str, subject_id: str | None) -> bool:
    if version.agent_id != agent_id:
        return False
    return version.subject_id is None or version.subject_id == subject_id
