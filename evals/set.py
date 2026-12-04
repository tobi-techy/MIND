"""The frozen replay set: a case, its paper execution, its readings, and where each number came from."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from prior.core.models import Case, CheckBackReading, Execution
from prior.core.time import as_utc, parse_utc
from prior.services.checkback import DEFAULT_HORIZONS, TIMED_HORIZONS, checkback_id

SourceUse = Literal["decision", "outcome"]


class ReplaySetError(ValueError):
    """The replay set is not something the public-history builder could have written."""


@dataclass(frozen=True, slots=True)
class Source:
    """One public document a case's numbers rest on, and when that document said it."""

    kind: str
    url: str
    fetched_at: datetime
    observed_at: datetime
    used_for: SourceUse

    def as_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "url": self.url,
            "fetched_at": _iso(self.fetched_at),
            "observed_at": _iso(self.observed_at),
            "used_for": self.used_for,
        }


@dataclass(frozen=True, slots=True)
class ReplayItem:
    case: Case
    execution: Execution | None
    readings: tuple[CheckBackReading, ...]
    sources: tuple[Source, ...] = ()


@dataclass(frozen=True, slots=True)
class ReplaySet:
    name: str
    items: tuple[ReplayItem, ...]
    built_at: datetime
    attribution: str
    notes: tuple[str, ...] = ()

    @property
    def case_ids(self) -> tuple[str, ...]:
        return tuple(item.case.id for item in self.items)

    @property
    def agents(self) -> tuple[str, ...]:
        return tuple(sorted({item.case.agent_id for item in self.items}))

    def by_agent(self, agent_id: str) -> tuple[ReplayItem, ...]:
        return tuple(item for item in self.items if item.case.agent_id == agent_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "built_at": _iso(self.built_at),
            "attribution": self.attribution,
            "notes": list(self.notes),
            "items": [
                {
                    "case": json.loads(item.case.model_dump_json()),
                    "execution": None if item.execution is None else json.loads(item.execution.model_dump_json()),
                    "readings": [json.loads(reading.model_dump_json()) for reading in item.readings],
                    "sources": [source.as_dict() for source in item.sources],
                }
                for item in self.items
            ],
        }

    def write(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.as_dict(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return target


def load(path: str | Path) -> ReplaySet:
    """Read a replay set and check every claim the benchmark makes about it."""

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ReplaySetError("a replay set is a JSON object")
    name = raw.get("name")
    if not isinstance(name, str) or not name.startswith("Prior replay set"):
        raise ReplaySetError("a replay set is named 'Prior replay set, N cases, <window>'")
    items = raw.get("items")
    if not isinstance(items, list) or not items:
        raise ReplaySetError("a replay set holds at least one item")
    built_at = _time(raw.get("built_at"), "built_at")
    attribution = raw.get("attribution")
    if not isinstance(attribution, str) or not attribution:
        raise ReplaySetError("a replay set names its data attribution")
    notes = raw.get("notes") or []
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        raise ReplaySetError("notes are a list of strings")
    parsed = tuple(_item(entry, index) for index, entry in enumerate(items))
    seen: set[str] = set()
    for item in parsed:
        if item.case.id in seen:
            raise ReplaySetError(f"case {item.case.id} appears twice")
        seen.add(item.case.id)
        if as_utc(item.case.recorded_at) > as_utc(built_at):
            raise ReplaySetError(f"{item.case.id} is recorded after the set was built")
    return ReplaySet(
        name=name,
        items=parsed,
        built_at=built_at,
        attribution=attribution,
        notes=tuple(notes),
    )


def _item(entry: Any, index: int) -> ReplayItem:
    if not isinstance(entry, dict):
        raise ReplaySetError(f"item {index} is not an object")
    try:
        case = Case.model_validate(entry.get("case"))
    except ValidationError as exc:
        raise ReplaySetError(f"item {index} case is invalid: {exc.errors()[0]['msg']}") from exc
    execution = _execution(entry.get("execution"), case)
    _check_case(case)
    readings = _readings(entry.get("readings"), case)
    sources = _sources(entry.get("sources"), case, readings)
    return ReplayItem(
        case=case.model_copy(update={"execution": execution}),
        execution=execution,
        readings=readings,
        sources=sources,
    )


def _execution(raw: Any, case: Case) -> Execution | None:
    if raw is None:
        return None
    try:
        execution = Execution.model_validate(raw)
    except ValidationError as exc:
        raise ReplaySetError(f"{case.id} execution is invalid: {exc.errors()[0]['msg']}") from exc
    if execution.case_id != case.id:
        raise ReplaySetError(f"{case.id} execution names case {execution.case_id}")
    if case.execution is not None and case.execution != execution:
        raise ReplaySetError(f"{case.id} carries two different executions")
    if as_utc(execution.known_at) < as_utc(case.decided_at):
        raise ReplaySetError(f"{case.id} execution is known before the decision")
    if as_utc(execution.known_at) > as_utc(case.recorded_at):
        raise ReplaySetError(f"{case.id} execution is known after the case was recorded")
    return execution


def _readings(raw: Any, case: Case) -> tuple[CheckBackReading, ...]:
    horizon_due = _horizon_due(case)
    rows: list[CheckBackReading] = []
    for entry in raw or ():
        try:
            reading = CheckBackReading.model_validate(entry)
        except ValidationError as exc:
            raise ReplaySetError(f"{case.id} reading is invalid: {exc.errors()[0]['msg']}") from exc
        if reading.case_id != case.id:
            raise ReplaySetError(f"{case.id} reading names case {reading.case_id}")
        if reading.horizon not in horizon_due:
            raise ReplaySetError(f"{case.id} has no {reading.horizon} check-back")
        if reading.checkback_id != checkback_id(case.id, reading.horizon):
            raise ReplaySetError(f"{case.id} {reading.horizon} reading is not on its own check-back")
        if as_utc(reading.due_at) != horizon_due[reading.horizon]:
            raise ReplaySetError(f"{case.id} {reading.horizon} reading is read at the wrong time")
        if as_utc(reading.known_at) < as_utc(reading.due_at):
            raise ReplaySetError(f"{case.id} {reading.horizon} reading is known before it is due")
        if as_utc(reading.known_at) <= as_utc(case.decided_at):
            raise ReplaySetError(f"{case.id} {reading.horizon} reading is known at decision time")
        rows.append(reading)
    if not rows:
        raise ReplaySetError(f"{case.id} has no readings, so it cannot settle")
    if len({row.id for row in rows}) != len(rows):
        raise ReplaySetError(f"{case.id} has two readings with one id")
    return tuple(sorted(rows, key=lambda row: (as_utc(row.due_at), row.horizon)))


def _sources(raw: Any, case: Case, readings: tuple[CheckBackReading, ...]) -> tuple[Source, ...]:
    entries = raw or ()
    if not isinstance(entries, list) or not entries:
        raise ReplaySetError(f"{case.id} names no public source")
    sources: list[Source] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ReplaySetError(f"{case.id} source is not an object")
        kind = entry.get("kind")
        url = entry.get("url")
        used_for = entry.get("used_for")
        if not isinstance(kind, str) or not kind:
            raise ReplaySetError(f"{case.id} source has no kind")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise ReplaySetError(f"{case.id} source {kind} has no public url")
        if used_for not in ("decision", "outcome"):
            raise ReplaySetError(f"{case.id} source {kind} is not marked decision or outcome")
        source = Source(
            kind=kind,
            url=url,
            fetched_at=_time(entry.get("fetched_at"), f"{case.id} source {kind} fetched_at"),
            observed_at=_time(entry.get("observed_at"), f"{case.id} source {kind} observed_at"),
            used_for=used_for,
        )
        if source.used_for == "decision" and as_utc(source.observed_at) > as_utc(case.decided_at):
            raise ReplaySetError(f"{case.id} source {kind} is observed after the decision")
        if source.used_for == "outcome" and as_utc(source.observed_at) <= as_utc(case.decided_at):
            raise ReplaySetError(f"{case.id} source {kind} is observed at or before the decision")
        sources.append(source)
    if not any(source.used_for == "decision" for source in sources):
        raise ReplaySetError(f"{case.id} names no decision-time source")
    if not any(source.used_for == "outcome" for source in sources):
        raise ReplaySetError(f"{case.id} names no outcome source")
    settled_at = max(as_utc(row.known_at) for row in readings)
    if max(as_utc(s.observed_at) for s in sources if s.used_for == "outcome") > settled_at:
        raise ReplaySetError(f"{case.id} settles before its outcome source was published")
    return tuple(sources)


def _check_case(case: Case) -> None:
    if case.arm is not None:
        raise ReplaySetError(f"{case.id} carries an arm; the eval arms belong to the walk-forward")
    if case.recalled is None:
        raise ReplaySetError(f"{case.id} was never recalled at its cutoff")
    if as_utc(case.recalled.cutoff) != as_utc(case.decided_at):
        raise ReplaySetError(f"{case.id} is recalled at a cutoff that is not its decision time")
    if case.check_backs or case.outcome is not None or case.warnings:
        raise ReplaySetError(f"{case.id} carries state the store schedules on its own")
    if as_utc(case.snapshot.seen_at) > as_utc(case.decided_at):
        raise ReplaySetError(f"{case.id} snapshot is seen after the decision")
    if as_utc(case.known_at) < as_utc(case.decided_at):
        raise ReplaySetError(f"{case.id} is known before it is decided")


def _horizon_due(case: Case) -> dict[str, datetime]:
    decided = as_utc(case.decided_at)
    due: dict[str, datetime] = {}
    for horizon in DEFAULT_HORIZONS[case.kind]:
        due[horizon] = decided + TIMED_HORIZONS[horizon] if horizon in TIMED_HORIZONS else decided
    return due


def _time(raw: Any, label: str) -> datetime:
    if isinstance(raw, datetime):
        return as_utc(raw)
    if not isinstance(raw, str) or not raw:
        raise ReplaySetError(f"{label} is not a timestamp")
    try:
        return parse_utc(raw)
    except ValueError as exc:
        raise ReplaySetError(f"{label} is not a timestamp: {raw}") from exc


def _iso(value: datetime) -> str:
    return as_utc(value).isoformat().replace("+00:00", "Z")
