"""Rebuild the demo store from the fixture at a path, and fingerprint what it holds."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from prior.core.time import as_utc
from prior.store import Store

from scripts.demo.recorded import Recorded

SIDECARS = ("", "-wal", "-shm", ".spill.jsonl")

EVERY_RECORDED = datetime(9999, 1, 1, tzinfo=timezone.utc)


class RebuildError(RuntimeError):
    """The rebuild refused to write."""


def rebuild(
    recorded: Recorded, path: str | Path, *, force: bool = False, discard: bool = False
) -> Path:
    """Write the recorded cases, in decision order, into a store at path.

    record_case persists each case's execution and schedules its check-backs, so
    the rebuild hands the case over whole and writes nothing beside it. A store
    the fixture cannot reproduce is refused unless discard says to lose it.
    """
    target = Path(path)
    if target.exists() and not force:
        raise RebuildError(f"{target} already exists; pass force to rebuild it")
    if target.exists():
        _refuse_to_lose(target, recorded, discard=discard)
    for suffix in SIDECARS:
        sidecar = Path(f"{target}{suffix}")
        if sidecar.exists():
            sidecar.unlink()
    store = Store(target)
    try:
        for case in sorted(recorded.cases, key=lambda item: (item.decided_at, item.id)):
            store.record_case(case)
    finally:
        store.close()
    return target


def _refuse_to_lose(target: Path, recorded: Recorded, *, discard: bool) -> None:
    """A rebuild drops everything the store holds, so refuse one the fixture cannot restore."""
    store = Store(target)
    try:
        held = store.cases(EVERY_RECORDED)
        beyond = len({case.id for case in held} - set(recorded.case_ids))
        outcomes = len(store.outcomes(EVERY_RECORDED))
        rules = len(store.rule_versions(EVERY_RECORDED))
    finally:
        store.close()
    if discard or not (beyond or outcomes or rules):
        return
    lost = []
    if beyond:
        lost.append(f"{beyond} case{'' if beyond == 1 else 's'} the fixture does not hold")
    if outcomes:
        lost.append(f"{outcomes} outcome{'' if outcomes == 1 else 's'}")
    if rules:
        lost.append(f"{rules} rule version{'' if rules == 1 else 's'}")
    raise RebuildError(f"{target} holds {', '.join(lost)}; pass discard to replace it")


def fingerprint(path: str | Path, *, as_of: datetime) -> str:
    """Hash everything a store holds at as_of: cases, their check-backs, and outcomes."""
    clock = as_utc(as_of)
    store = Store(path)
    try:
        cases = sorted(store.cases(clock), key=lambda item: item.id)
        lines = [case.model_dump_json() for case in cases]
        for case in cases:
            lines.extend(item.model_dump_json() for item in store.case_checkbacks(case.id))
        lines.extend(
            outcome.model_dump_json()
            for outcome in sorted(store.outcomes(clock), key=lambda item: (item.case_id, item.version))
        )
    finally:
        store.close()
    return sha256("\n".join(lines).encode()).hexdigest()
