"""Audit a demo store: replay cases at their cutoff and read the store's honesty report."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from prior import Prior
from prior.sdk.spine import SpinePort

STATE_VERSION = 1


@dataclass(frozen=True, slots=True)
class ReplayAudit:
    cases_audited: tuple[str, ...]
    violations: tuple[str, ...]
    audited_this_run: int = field(default=0, compare=False)
    last_full_pass: str | None = field(default=None, compare=False)
    finished_at: str | None = field(default=None, compare=False)

    @property
    def passed(self) -> bool:
        return not self.violations


@dataclass(frozen=True, slots=True)
class LeakAudit:
    passed: bool
    cutoffs_checked: int
    violations: tuple[str, ...]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
    finished = _now()
    return ReplayAudit(
        cases_audited=tuple(audited),
        violations=tuple(violations),
        audited_this_run=len(audited),
        last_full_pass=finished,
        finished_at=finished,
    )


def revisions(path: str | Path, case_ids: Iterable[str]) -> dict[str, str]:
    """One hash per case over every stored row a replay could read for it."""
    ids = tuple(sorted(set(case_ids)))
    if not ids:
        return {}
    connection = sqlite3.connect(str(path))
    connection.execute("PRAGMA query_only = 1")
    try:
        return _revisions(connection, ids)
    finally:
        connection.close()


def _revisions(connection: sqlite3.Connection, ids: tuple[str, ...]) -> dict[str, str]:
    marks = ",".join("?" * len(ids))
    pieces: dict[str, list[str]] = {case_id: [] for case_id in ids}
    rows = connection.execute(
        f"select id, payload, decided_at, known_at from cases where id in ({marks})",
        ids,
    ).fetchall()
    for case_id, payload, decided_at, known_at in rows:
        pieces[case_id].append(f"case|{payload}|{decided_at}|{known_at}")
    for case_id, version, payload, settled_at, known_at in connection.execute(
        f"select case_id, version, payload, settled_at, known_at from outcomes"
        f" where case_id in ({marks})",
        ids,
    ):
        pieces[case_id].append(f"outcome|{version}|{payload}|{settled_at}|{known_at}")
    checkbacks: dict[str, list[str]] = {}
    for case_id, checkback_id, horizon, due_at, payload in connection.execute(
        f"select case_id, id, horizon, due_at, payload from checkbacks where case_id in ({marks})",
        ids,
    ):
        pieces[case_id].append(f"checkback|{checkback_id}|{horizon}|{due_at}|{payload}")
        checkbacks.setdefault(case_id, []).append(checkback_id)
    reading_ids = [item for group in checkbacks.values() for item in group]
    if reading_ids:
        readings: dict[str, list[str]] = {}
        for checkback_id, reading_id, known_at, payload in connection.execute(
            f"select checkback_id, id, known_at, payload from checkback_readings"
            f" where checkback_id in ({','.join('?' * len(reading_ids))})",
            reading_ids,
        ):
            readings.setdefault(checkback_id, []).append(f"{reading_id}|{known_at}|{payload}")
        for case_id, owned in checkbacks.items():
            for checkback_id in owned:
                for reading in sorted(readings.get(checkback_id, ())):
                    pieces[case_id].append(f"reading|{checkback_id}|{reading}")
    for case_id, stored_id, stage, known_at, payload in connection.execute(
        f"select case_id, id, stage, known_at, payload from case_warnings"
        f" where case_id in ({marks})",
        ids,
    ):
        if stage == "replay":
            continue
        pieces[case_id].append(f"warning|{stored_id}|{stage}|{known_at}|{payload}")
    return {
        case_id: hashlib.sha256("\n".join(sorted(parts)).encode("utf-8")).hexdigest()
        for case_id, parts in pieces.items()
        if parts
    }


def load_state(path: str | Path) -> dict[str, Any]:
    """Read the audit state, treating an unreadable file as no coverage at all."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"revisions": {}, "violations": {}, "last_full_pass": None}
    if not isinstance(payload, dict) or payload.get("version") != STATE_VERSION:
        return {"revisions": {}, "violations": {}, "last_full_pass": None}
    revisions_seen = payload.get("revisions")
    violations_seen = payload.get("violations")
    if not isinstance(revisions_seen, dict) or not isinstance(violations_seen, dict):
        return {"revisions": {}, "violations": {}, "last_full_pass": None}
    return {
        "revisions": {str(key): str(value) for key, value in revisions_seen.items()},
        "violations": {
            str(key): [str(item) for item in value] for key, value in violations_seen.items()
        },
        "last_full_pass": payload.get("last_full_pass"),
    }


def save_state(path: str | Path, state: dict[str, Any]) -> None:
    """Write the state beside its caller, replacing it in one step."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": STATE_VERSION,
        "revisions": dict(sorted(state["revisions"].items())),
        "violations": {key: value for key, value in sorted(state["violations"].items()) if value},
        "last_full_pass": state.get("last_full_pass"),
    }
    temporary = target.with_suffix(target.suffix + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, target)


def audit_incremental(
    path: str | Path,
    case_ids: Iterable[str],
    state_path: str | Path,
    full: bool = False,
) -> ReplayAudit:
    """Replay only the cases whose stored rows changed since the last audit at this state."""
    ids = tuple(sorted(set(case_ids)))
    state = load_state(state_path)
    seen = revisions(path, ids)
    unreadable = [case_id for case_id in ids if case_id not in seen]
    due = unreadable + [
        case_id
        for case_id in ids
        if case_id in seen and seen[case_id] != state["revisions"].get(case_id)
    ]
    if full:
        due = list(ids)
    readable = [case_id for case_id in due if case_id in seen]
    replay = audit(path, readable) if readable else ReplayAudit(cases_audited=(), violations=())
    violations_by_case = {
        case_id: list(items) for case_id, items in state["violations"].items() if seen.get(case_id)
    }
    for case_id in readable:
        violations_by_case[case_id] = [
            item.split(": ", 1)[1] for item in replay.violations if item.startswith(f"{case_id}: ")
        ]
    for case_id in unreadable:
        violations_by_case[case_id] = [f"case {case_id} is not in the store"]
    finished = _now()
    covered_everything = bool(ids) and set(due) >= set(ids)
    last_full_pass = finished if (full or covered_everything) else state.get("last_full_pass")
    audited = {case_id: seen[case_id] for case_id in ids if case_id in seen}
    if unreadable:
        audited.update({case_id: "" for case_id in unreadable})
    save_state(
        state_path,
        {"revisions": audited, "violations": violations_by_case, "last_full_pass": last_full_pass},
    )
    violations = tuple(
        f"{case_id}: {item}"
        for case_id in sorted(violations_by_case)
        for item in violations_by_case[case_id]
    )
    if not audited:
        violations = ("no cases to audit",) + violations
    return ReplayAudit(
        cases_audited=tuple(sorted(audited)),
        violations=violations,
        audited_this_run=len(due),
        last_full_pass=last_full_pass,
        finished_at=finished,
    )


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


def case_ids(path: str | Path) -> tuple[str, ...]:
    """Every case id the store holds, read without touching it."""
    connection = sqlite3.connect(str(path))
    connection.execute("PRAGMA query_only = 1")
    try:
        return tuple(row[0] for row in connection.execute("select id from cases order by id"))
    finally:
        connection.close()


def summary(audit_report: ReplayAudit, leak_report: LeakAudit, seconds: dict[str, float]) -> dict[str, Any]:
    """The fields the tick row and the audit file both carry."""
    return {
        "audit": {
            "cases": len(audit_report.cases_audited),
            "violations": len(audit_report.violations),
            "passed": audit_report.passed,
            "audited_this_run": audit_report.audited_this_run,
            "last_full_pass": audit_report.last_full_pass,
            "finished_at": audit_report.finished_at,
            "violation_text": list(audit_report.violations),
        },
        "leak": {
            "passed": leak_report.passed,
            "cutoffs_checked": leak_report.cutoffs_checked,
            "violations": len(leak_report.violations),
            "violation_text": list(leak_report.violations),
        },
        "seconds": seconds,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit a demo store, incrementally by default.")
    parser.add_argument("--store", required=True)
    parser.add_argument("--state", default=None)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    ids = case_ids(args.store)
    state = args.state or str(Path(args.store).with_name("audit-state.json"))
    started = time.monotonic()
    report = audit_incremental(args.store, ids, state, full=args.full)
    audited_seconds = time.monotonic() - started
    started = time.monotonic()
    leak_report = leak(args.store)
    payload = summary(
        report, leak_report, {"audit": audited_seconds, "leak": time.monotonic() - started}
    )
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"audit\tcases\t{len(report.cases_audited)}\tviolations\t{len(report.violations)}"
            f"\tpassed\t{'true' if report.passed else 'false'}"
            f"\taudited_this_tick\t{report.audited_this_run}"
            f"\tlast_full_pass\t{report.last_full_pass or 'never'}"
        )
        print(
            f"leak\tpassed\t{'true' if leak_report.passed else 'false'}"
            f"\tcutoffs_checked\t{leak_report.cutoffs_checked}"
            f"\tviolations\t{len(leak_report.violations)}"
        )
        for item in report.violations:
            print(f"violation\t{item}")
        for item in leak_report.violations:
            print(f"leak_violation\t{item}")
        print(
            f"seconds\taudit\t{audited_seconds:.1f}\tleak\t{payload['seconds']['leak']:.1f}"
        )
    return 0 if report.passed and leak_report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
