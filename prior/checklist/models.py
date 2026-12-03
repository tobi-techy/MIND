"""Pydantic contract for context, decisions, skills, and episodes.

A fact with no as_of is absent. It is not current. `synthetic` is required so a
fixture cannot be stored as a cohort episode by omission.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, ValidationInfo, field_validator, model_validator
from pydantic.functional_validators import BeforeValidator

from prior.checklist.time import as_utc, format_utc, parse_utc

OUTCOME_LABELS = ("rug", "loss", "survivor", "pending")


def _ensure_utc(value: Any) -> datetime:
    if isinstance(value, str):
        return parse_utc(value)
    if isinstance(value, datetime):
        return as_utc(value)
    raise ValueError("timestamp must be a datetime or ISO-8601 string")


UtcDateTime = Annotated[
    datetime,
    BeforeValidator(_ensure_utc),
    PlainSerializer(format_utc, when_used="json"),
]


class TraceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fact(TraceModel):
    value: Any
    as_of: UtcDateTime | None = None
    source: str | None = None

    def visible_at(self, decision_time: datetime | None) -> bool:
        if self.as_of is None:
            return False
        if decision_time is None:
            return True
        return self.as_of <= as_utc(decision_time)


class Context(TraceModel):
    """Current-token facts only. Prior-episode patterns do not belong here."""

    mint: str = Field(min_length=1)
    synthetic: bool
    facts: dict[str, Fact]
    decision_time: UtcDateTime | None = None

    def has(self, name: str) -> bool:
        fact = self.facts.get(name)
        return fact is not None and fact.visible_at(self.decision_time)

    def get(self, name: str) -> Any:
        if not self.has(name):
            return None
        return self.facts[name].value


class Decision(TraceModel):
    action: Literal["accept", "decline"]
    reason: str | None = None

    @model_validator(mode="after")
    def _reason_matches_action(self) -> Decision:
        if self.action == "accept" and self.reason is not None:
            raise ValueError("accept has no reason")
        if self.action == "decline" and not self.reason:
            raise ValueError("decline requires a reason")
        return self


class Clause(TraceModel):
    field: str = Field(min_length=1)
    op: Literal["eq", "ne", "lt", "lte", "gt", "gte"]
    value: Any = None


class Skill(TraceModel):
    id: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    valid_from: UtcDateTime | None = None
    action: Literal["accept", "decline"]
    applies_when: list[Clause] = Field(min_length=1)
    overrides: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _decline_has_no_overrides(self) -> Skill:
        if self.action == "decline" and self.overrides:
            raise ValueError(f"skill {self.id} decline cannot carry overrides")
        return self


class RetrievalLog(TraceModel):
    """One retrieval. scores is empty until a ranker exists. Do not invent scores."""

    episode_id: str | None = None
    query: str
    candidates: list[str]
    scores: list[float] = Field(default_factory=list)
    selected: list[str]
    excluded_reasons: list[str]
    retrieval_ts: UtcDateTime


class RetrievalResult(TraceModel):
    """Kept items, in input order, plus the log for this call."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    items: list[Any]
    log: RetrievalLog


class MemoryFact(TraceModel):
    id: str = Field(min_length=1)
    field: str = Field(min_length=1)
    value: Any
    as_of: UtcDateTime
    outcome_known_time: UtcDateTime | None = None
    source: str | None = None
    mint: str | None = None
    pattern: str | None = None


class Episode(TraceModel):
    id: str
    run_id: str
    ts: UtcDateTime
    decision_time: UtcDateTime
    context_ref: str
    retrieved_ids: list[str]
    decision: Decision
    rationale: str = Field(min_length=1)
    outcome_label: Literal["rug", "loss", "survivor", "pending"]
    outcome_known_time: UtcDateTime | None
    synthetic: bool

    @field_validator("id", "run_id")
    @classmethod
    def _plain_id(cls, value: str, info: ValidationInfo) -> str:
        if not value or "/" in value or "\\" in value or value in (".", "..") or value.startswith("."):
            raise ValueError(f"{info.field_name} must be a plain id, not a path")
        return value

    @field_validator("context_ref")
    @classmethod
    def _relative_ref(cls, value: str) -> str:
        if not value or value.startswith("/") or "\\" in value:
            raise ValueError("context_ref must be a relative path")
        parts = value.split("/")
        if ".." in parts or "." in parts:
            raise ValueError("context_ref must not escape its tree")
        return value

    @field_validator("rationale")
    @classmethod
    def _rationale(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("rationale must be a non-empty string")
        return value

    @model_validator(mode="after")
    def _outcome_time(self) -> Episode:
        if self.outcome_label == "pending" and self.outcome_known_time is not None:
            raise ValueError("pending outcome has no outcome_known_time")
        if self.outcome_label != "pending" and self.outcome_known_time is None:
            raise ValueError(f"{self.outcome_label} outcome requires outcome_known_time")
        return self
