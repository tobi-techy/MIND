"""Audit a demo store: replay every case at its cutoff and read the store's honesty report."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from prior import Prior
from prior.sdk.spine import SpinePort


@dataclass(frozen=True, slots=True)
class ReplayAudit:
    cases_audited: tuple[str, ...]
    violations: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.violations


@dataclass(frozen=True, slots=True)
class LeakAudit:
    passed: bool
    cutoffs_checked: int
    violations: tuple[str, ...]


def audit(path: str | Path, case_ids: Iterable[str]) -> ReplayAudit:
    """Replay each case and collect every lookahead violation as one list."""
    ids = tuple(sorted(set(case_ids)))
    if not ids:
        return ReplayAudit(cases_audited=(), violations=("no cases to audit",))
    audited: list[str] = []
    violations: list[str] = []
    prior = Prior.local(path)
    try:
        for case_id in ids:
            result = prior.replay(case_id)
            audited.append(result.case_id)
            violations.extend(f"{case_id}: {item}" for item in result.violations)
            if not result.replay_match:
                violations.append(f"{case_id}: replay_match is false")
    finally:
        prior.close()
    return ReplayAudit(cases_audited=tuple(audited), violations=tuple(violations))


def leak(path: str | Path) -> LeakAudit:
    """Read the store's own honesty report through the SDK port."""
    prior = Prior.local(path)
    try:
        report = SpinePort(prior).leak_test()
    finally:
        prior.close()
    violations = tuple(
        f"{item['kind']} {item['object_id']}: {item['detail']}"
        if isinstance(item, dict)
        else str(item)
        for item in report["violations"]
    )
    return LeakAudit(
        passed=bool(report["passed"]),
        cutoffs_checked=int(report["cutoffs_checked"]),
        violations=violations,
    )
