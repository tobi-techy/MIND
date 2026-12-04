"""The recorded demo case set: what the recorder wrote, split into its two arms."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from prior.core.models import Case
from prior.core.time import as_utc

Arm = Literal["no_memory", "prior"]
ARMS: tuple[Arm, ...] = ("no_memory", "prior")

_ID_ARMS: tuple[tuple[str, Arm], ...] = (
    ("case_without_", "no_memory"),
    ("case_with_", "prior"),
)


class FixtureError(ValueError):
    """The fixture is not something the recorder could have written."""


@dataclass(frozen=True, slots=True)
class DemoAgent:
    id: str
    kind: str
    present: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Recorded:
    dataset: str
    cases: tuple[Case, ...]
    arms: dict[str, Arm] = field(default_factory=dict)
    agents: tuple[DemoAgent, ...] = ()
    provenance: dict[str, Any] = field(default_factory=dict)

    @property
    def case_ids(self) -> tuple[str, ...]:
        return tuple(case.id for case in self.cases)

    @property
    def known_at(self) -> datetime:
        """The newest knowledge in the fixture: what a rebuild of it can be read at."""
        times: list[datetime] = []
        for case in self.cases:
            times.extend((as_utc(case.known_at), as_utc(case.recorded_at)))
            if case.execution is not None:
                times.append(as_utc(case.execution.known_at))
        return max(times)

    @property
    def absent_agents(self) -> tuple[DemoAgent, ...]:
        return tuple(agent for agent in self.agents if not agent.present)

    def agent(self, agent_id: str) -> DemoAgent:
        for agent in self.agents:
            if agent.id == agent_id:
                return agent
        raise FixtureError(f"agent {agent_id} is not declared by the fixture")

    def arm_cases(self, agent_id: str, arm: Arm) -> tuple[Case, ...]:
        self.agent(agent_id)
        if arm not in ARMS:
            raise FixtureError(f"unknown arm {arm!r}; the demo has {ARMS}")
        return tuple(
            case
            for case in self.cases
            if case.agent_id == agent_id and self.arms[case.id] == arm
        )


def fixture_path(name: str = "memecoin-bb84.json") -> Path:
    return Path(__file__).with_name("fixtures") / name


def arm_from_id(case_id: str) -> Arm:
    for prefix, arm in _ID_ARMS:
        if case_id.startswith(prefix):
            return arm
    raise FixtureError(
        f"case {case_id} carries no arm prefix; the recorder writes case_without_ or case_with_"
    )


def load(path: str | Path) -> Recorded:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise FixtureError("the fixture must be a JSON object")
    dataset = payload.get("dataset")
    if not isinstance(dataset, str) or not dataset.strip():
        raise FixtureError("dataset is required")
    raw_agents = payload.get("agents")
    if not isinstance(raw_agents, list) or not raw_agents:
        raise FixtureError("agents must be a non-empty list")
    agents = tuple(_agent(entry) for entry in raw_agents)
    declared = {agent.id: agent for agent in agents}
    if len(declared) != len(agents):
        raise FixtureError("agents declares an id twice")
    raw_cases = payload.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise FixtureError("cases must be a non-empty list")
    cases: list[Case] = []
    arms: dict[str, Arm] = {}
    for entry in raw_cases:
        if not isinstance(entry, dict):
            raise FixtureError("each case entry must be an object with arm and case")
        arm = entry.get("arm")
        if arm not in ARMS:
            raise FixtureError(f"unknown arm {arm!r}; the demo has {ARMS}")
        try:
            case = Case.model_validate(entry.get("case"))
        except ValidationError as exc:
            raise FixtureError(f"case does not match the Case model: {exc}") from exc
        expected = arm_from_id(case.id)
        if expected != arm:
            raise FixtureError(
                f"case {case.id} is a {expected} id but is declared {arm}"
            )
        if case.id in arms:
            raise FixtureError(f"duplicate case id {case.id}")
        agent = declared.get(case.agent_id)
        if agent is None:
            raise FixtureError(
                f"case {case.id} names agent {case.agent_id}, which the fixture does not declare"
            )
        if not agent.present:
            raise FixtureError(
                f"case {case.id} belongs to agent {agent.id}, which the fixture declares absent"
            )
        if arm == "no_memory" and case.recalled is not None and case.recalled.retrieved:
            raise FixtureError(
                f"case {case.id} is the no_memory arm but carries retrieved memory"
            )
        arms[case.id] = arm
        cases.append(case)
    return Recorded(
        dataset=dataset,
        cases=tuple(cases),
        arms=arms,
        agents=agents,
        provenance=dict(payload.get("provenance") or {}),
    )


def _agent(entry: Any) -> DemoAgent:
    if not isinstance(entry, dict):
        raise FixtureError("each agent entry must be an object")
    agent_id = entry.get("id")
    kind = entry.get("kind")
    present = entry.get("present")
    reason = entry.get("reason")
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise FixtureError("agent id is required")
    if not isinstance(kind, str) or not kind.strip():
        raise FixtureError(f"agent {agent_id} needs a kind")
    if not isinstance(present, bool):
        raise FixtureError(f"agent {agent_id} needs present as true or false")
    if reason is not None and not isinstance(reason, str):
        raise FixtureError(f"agent {agent_id} carries a reason that is not text")
    if not present and not (reason or "").strip():
        raise FixtureError(f"agent {agent_id} is absent and needs a reason")
    return DemoAgent(id=agent_id, kind=kind, present=present, reason=reason)
