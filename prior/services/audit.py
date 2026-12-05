"""Replay audits kept as rows, so overview reads a count instead of replaying the store."""

from __future__ import annotations

from datetime import datetime, timezone

from prior.core.models import LookaheadAudit
from prior.replay import replay
from prior.store.sqlite import Store

AUDIT_BATCH = 50


def audit_case(store: Store, case_id: str, *, now: datetime | None = None) -> LookaheadAudit:
    audit = replay(store, case_id, now=now)
    store.record_replay_audit(
        case_id=case_id,
        passed=audit.passed,
        replay_match=audit.replay_match,
        violations=len(audit.violations),
        known_at=now or datetime.now(timezone.utc),
    )
    return audit


def audit_missing(store: Store, *, now: datetime, limit: int = AUDIT_BATCH) -> int:
    audited = 0
    for case_id in store.unaudited_case_ids(limit):
        audit_case(store, case_id, now=now)
        audited += 1
    return audited
