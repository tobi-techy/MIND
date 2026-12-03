"""Append-only SQLite. Public reads are slices of `visible_at`."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from prior.core.errors import PriorError
from prior.core.models import Case, Outcome, RuleVersion, Subject
from prior.core.time import VisibleAt, as_utc, visible_at

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    known_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
    case_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    settled_at TEXT NOT NULL,
    known_at TEXT NOT NULL,
    PRIMARY KEY (case_id, version)
);
CREATE TABLE IF NOT EXISTS rule_versions (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    known_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subjects (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    known_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cases_seen (id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outcomes_seen (
    case_id TEXT NOT NULL,
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS rule_versions_seen (id TEXT NOT NULL);
"""

_APPEND_ONLY = (
    ("cases_no_update", "cases", "UPDATE"),
    ("cases_no_delete", "cases", "DELETE"),
    ("outcomes_no_update", "outcomes", "UPDATE"),
    ("outcomes_no_delete", "outcomes", "DELETE"),
    ("rule_versions_no_update", "rule_versions", "UPDATE"),
    ("rule_versions_no_delete", "rule_versions", "DELETE"),
)


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA recursive_triggers = ON")
        self._conn.executescript(_SCHEMA)
        for name, table, action in _APPEND_ONLY:
            self._conn.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS {name}
                BEFORE {action} ON {table}
                BEGIN
                    SELECT RAISE(ABORT, 'append_only: {table}');
                END
                """
            )
        self._conn.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS cases_seen_insert
            AFTER INSERT ON cases
            BEGIN
                INSERT INTO cases_seen (id) VALUES (NEW.id);
            END;
            CREATE TRIGGER IF NOT EXISTS cases_no_reinsert
            BEFORE INSERT ON cases
            WHEN EXISTS (SELECT 1 FROM cases_seen WHERE id = NEW.id)
            BEGIN
                SELECT RAISE(ABORT, 'append_only: cases');
            END;
            CREATE TRIGGER IF NOT EXISTS outcomes_seen_insert
            AFTER INSERT ON outcomes
            BEGIN
                INSERT INTO outcomes_seen (case_id, version) VALUES (NEW.case_id, NEW.version);
            END;
            CREATE TRIGGER IF NOT EXISTS outcomes_no_reinsert
            BEFORE INSERT ON outcomes
            WHEN EXISTS (
                SELECT 1 FROM outcomes_seen
                WHERE case_id = NEW.case_id AND version = NEW.version
            )
            BEGIN
                SELECT RAISE(ABORT, 'append_only: outcomes');
            END;
            CREATE TRIGGER IF NOT EXISTS rule_versions_seen_insert
            AFTER INSERT ON rule_versions
            BEGIN
                INSERT INTO rule_versions_seen (id) VALUES (NEW.id);
            END;
            CREATE TRIGGER IF NOT EXISTS rule_versions_no_reinsert
            BEFORE INSERT ON rule_versions
            WHEN EXISTS (SELECT 1 FROM rule_versions_seen WHERE id = NEW.id)
            BEGIN
                SELECT RAISE(ABORT, 'append_only: rule_versions');
            END;
            """
        )
        for table in ("cases_seen", "outcomes_seen", "rule_versions_seen"):
            for action in ("UPDATE", "DELETE"):
                self._conn.execute(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()}
                    BEFORE {action} ON {table}
                    BEGIN
                        SELECT RAISE(ABORT, 'append_only: {table}');
                    END
                    """
                )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def visible_at(self, t: datetime) -> VisibleAt:
        cutoff = as_utc(t)
        return visible_at(
            {
                "cases": self._load_cases(),
                "outcomes": self._load_outcomes(),
                "rule_versions": self._load_rules(),
                "subjects": self._load_subjects(),
            },
            cutoff,
        )

    def cases(self, as_of: datetime) -> tuple[Case, ...]:
        return self.visible_at(as_of).cases

    def outcomes(self, as_of: datetime) -> tuple[Outcome, ...]:
        return self.visible_at(as_of).outcomes

    def rule_versions(self, as_of: datetime) -> tuple[RuleVersion, ...]:
        return self.visible_at(as_of).rule_versions

    def subjects(self, as_of: datetime) -> tuple[Subject, ...]:
        return self.visible_at(as_of).subjects

    def get_case(self, case_id: str, as_of: datetime) -> Case | None:
        for case in self.cases(as_of):
            if case.id == case_id:
                return case
        return None

    def decision_record(self, case_id: str) -> Case:
        row = self._conn.execute("SELECT payload FROM cases WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            raise PriorError("not_found", f"no case {case_id}", field="case_id")
        return Case.model_validate_json(row["payload"])

    def known_at(self, object_id: str) -> datetime | None:
        for obj in (*self._load_cases(), *self._load_rules(), *self._load_subjects()):
            if obj.id == object_id:
                return obj.known_at
        return None

    def record_case(self, case: Case) -> Case:
        if case.snapshot.seen_at > case.decided_at:
            raise PriorError(
                "time_order_violation",
                "snapshot.seen_at must be at or before decided_at",
                field="snapshot.seen_at",
            )
        if case.decided_at > case.recorded_at:
            raise PriorError(
                "time_order_violation",
                "decided_at must be at or before recorded_at",
                field="decided_at",
            )
        if case.known_at < case.decided_at:
            raise PriorError(
                "lineage_violation",
                "known_at cannot be earlier than decided_at",
                field="known_at",
            )
        self._bound(case.known_at, self._input_times(case.inputs))
        if self._conn.execute("SELECT 1 FROM cases WHERE id = ?", (case.id,)).fetchone():
            raise PriorError("conflict", f"case {case.id} already exists", field="id")
        stored = case.model_copy(update={"outcome": None})
        self._conn.execute(
            "INSERT INTO cases (id, payload, decided_at, recorded_at, known_at) VALUES (?, ?, ?, ?, ?)",
            (
                stored.id,
                stored.model_dump_json(),
                stored.decided_at.isoformat(),
                stored.recorded_at.isoformat(),
                stored.known_at.isoformat(),
            ),
        )
        self._conn.commit()
        return stored

    def record_outcome(self, outcome: Outcome) -> Outcome:
        case = self._require_case(outcome.case_id)
        if outcome.known_at < outcome.settled_at:
            raise PriorError(
                "lineage_violation",
                "outcome known_at cannot be earlier than settled_at",
                field="known_at",
            )
        self._bound(outcome.known_at, [case.known_at, *self._input_times(outcome.inputs or (outcome.case_id,))])
        try:
            self._conn.execute(
                "INSERT INTO outcomes (case_id, version, payload, settled_at, known_at) VALUES (?, ?, ?, ?, ?)",
                (
                    outcome.case_id,
                    outcome.version,
                    outcome.model_dump_json(),
                    outcome.settled_at.isoformat(),
                    outcome.known_at.isoformat(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise PriorError("conflict", f"outcome {outcome.case_id} v{outcome.version} exists") from exc
        self._conn.commit()
        return outcome

    def record_rule(self, version: RuleVersion) -> RuleVersion:
        if not version.evidence:
            raise PriorError("invalid_request", "a rule version needs evidence case ids", field="evidence")
        times = self._evidence_times(version.evidence)
        times.extend(self._input_times(version.inputs))
        self._bound(version.known_at, times)
        try:
            self._conn.execute(
                "INSERT INTO rule_versions (id, payload, valid_from, valid_to, known_at) VALUES (?, ?, ?, ?, ?)",
                (
                    version.id,
                    version.model_dump_json(),
                    version.valid_from.isoformat(),
                    None if version.valid_to is None else version.valid_to.isoformat(),
                    version.known_at.isoformat(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise PriorError("conflict", f"rule version {version.id} exists") from exc
        self._conn.commit()
        return version

    def record_subject(self, subject: Subject) -> Subject:
        if self._conn.execute("SELECT 1 FROM subjects WHERE id = ?", (subject.id,)).fetchone():
            raise PriorError("conflict", f"subject {subject.id} already exists", field="id")
        self._conn.execute(
            "INSERT INTO subjects (id, payload, known_at) VALUES (?, ?, ?)",
            (subject.id, subject.model_dump_json(), subject.known_at.isoformat()),
        )
        self._conn.commit()
        return subject

    def _bound(self, known_at: datetime, input_times: list[datetime]) -> None:
        if input_times and known_at < max(input_times):
            raise PriorError(
                "lineage_violation",
                "known_at cannot be earlier than any input's known_at",
                field="known_at",
            )

    def _evidence_times(self, evidence: tuple[str, ...]) -> list[datetime]:
        times: list[datetime] = []
        for case_id in evidence:
            case = self._require_case(case_id)
            times.append(case.known_at)
            times.extend(outcome.known_at for outcome in self._load_outcomes() if outcome.case_id == case_id)
        return times

    def _input_times(self, inputs: tuple[str, ...]) -> list[datetime]:
        times: list[datetime] = []
        for object_id in inputs:
            known = self.known_at(object_id)
            if known is None:
                raise PriorError("lineage_violation", f"unknown input {object_id}", field="inputs")
            times.append(known)
        return times

    def _require_case(self, case_id: str) -> Case:
        row = self._conn.execute("SELECT payload FROM cases WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            raise PriorError("not_found", f"no case {case_id}", field="case_id")
        return Case.model_validate_json(row["payload"])

    def _load_cases(self) -> tuple[Case, ...]:
        rows = self._conn.execute("SELECT payload FROM cases").fetchall()
        return tuple(Case.model_validate_json(row["payload"]) for row in rows)

    def _load_outcomes(self) -> tuple[Outcome, ...]:
        rows = self._conn.execute("SELECT payload FROM outcomes").fetchall()
        return tuple(Outcome.model_validate_json(row["payload"]) for row in rows)

    def _load_rules(self) -> tuple[RuleVersion, ...]:
        rows = self._conn.execute("SELECT payload FROM rule_versions").fetchall()
        return tuple(RuleVersion.model_validate_json(row["payload"]) for row in rows)

    def _load_subjects(self) -> tuple[Subject, ...]:
        rows = self._conn.execute("SELECT payload FROM subjects").fetchall()
        return tuple(Subject.model_validate_json(row["payload"]) for row in rows)
