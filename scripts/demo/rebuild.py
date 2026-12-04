"""Rebuild the demo store from the fixture at a path, and fingerprint what it holds."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from pathlib import Path

from prior.core.time import as_utc
from prior.store import Store

from scripts.demo.recorded import Recorded

SIDECARS = ("", "-wal", "-shm", ".spill.jsonl")


class RebuildError(RuntimeError):
    """The rebuild refused to write."""


def rebuild(recorded: Recorded, path: str | Path, *, force: bool = False) -> Path:
    """Write the recorded cases, in decision order, into a store at path.

    The SDK's Prior exposes no record_execution, so the rebuild writes through
    Store, the handle Prior.local wraps, and records each execution beside its case.
    """
    target = Path(path)
    if target.exists() and not force:
        raise RebuildError(f"{target} already exists; pass force to rebuild it")
    for suffix in SIDECARS:
        sidecar = Path(f"{target}{suffix}")
        if sidecar.exists():
            sidecar.unlink()
    store = Store(target)
    try:
        for case in sorted(recorded.cases, key=lambda item: (item.decided_at, item.id)):
            store.record_case(case)
            if case.execution is not None:
                store.record_execution(case.execution)
    finally:
        store.close()
    return target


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
