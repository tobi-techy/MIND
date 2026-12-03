"""Local Prior. Recall advises. It does not decide."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from prior.core.errors import PriorError
from prior.core.models import (
    Case,
    LookaheadAudit,
    Outcome,
    RecallResult,
    Recalled,
    RuleVersion,
    Snapshot,
    Subject,
)
from prior.core.time import VisibleAt
from prior.recall import recall as recall_at
from prior.replay import replay as replay_case
from prior.store import Store

__all__ = [
    "Case",
    "LookaheadAudit",
    "Outcome",
    "Prior",
    "PriorError",
    "RuleVersion",
    "Snapshot",
    "Subject",
]


class Prior:
    def __init__(self, store: Store) -> None:
        self._store = store

    @classmethod
    def local(cls, path: str | Path) -> Prior:
        return cls(Store(path))

    def record(self, case: Case) -> Case:
        if case.recalled is None:
            visible = self._store.visible_at(case.decided_at)
            result = recall_at(
                visible,
                case.snapshot,
                visible.as_of,
                agent_id=case.agent_id,
                subject_id=case.subject_id,
            )
            case = case.model_copy(
                update={
                    "recalled": Recalled(
                        trace_id=result.trace_id,
                        cutoff=visible.as_of,
                        retrieved=result.retrieved,
                        max_known_at=result.max_known_at,
                    )
                }
            )
        return self._store.record_case(case)

    def record_outcome(self, outcome: Outcome) -> Outcome:
        return self._store.record_outcome(outcome)

    def record_rule(self, version: RuleVersion) -> RuleVersion:
        return self._store.record_rule(version)

    def record_subject(self, subject: Subject) -> Subject:
        return self._store.record_subject(subject)

    def recall(
        self,
        snapshot: Snapshot,
        as_of: datetime,
        *,
        agent_id: str,
        subject_id: str | None = None,
    ) -> RecallResult:
        visible = self._store.visible_at(as_of)
        return recall_at(
            visible,
            snapshot,
            visible.as_of,
            agent_id=agent_id,
            subject_id=subject_id,
        )

    def replay(self, case_id: str) -> LookaheadAudit:
        return replay_case(self._store, case_id)

    def visible_at(self, as_of: datetime) -> VisibleAt:
        return self._store.visible_at(as_of)

    def cases(self, as_of: datetime) -> tuple[Case, ...]:
        return self.visible_at(as_of).cases

    def outcomes(self, as_of: datetime) -> tuple[Outcome, ...]:
        return self.visible_at(as_of).outcomes

    def rule_versions(self, as_of: datetime) -> tuple[RuleVersion, ...]:
        return self.visible_at(as_of).rule_versions

    def subjects(self, as_of: datetime) -> tuple[Subject, ...]:
        return self.visible_at(as_of).subjects

    def close(self) -> None:
        self._store.close()
