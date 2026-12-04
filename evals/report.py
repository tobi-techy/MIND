"""Read the frozen replay set through the walk-forward eval and write evals/report.json."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from evals.replay import build as rebuild
from evals.set import ReplaySet, load
from prior.core.models import Case, EvalSummary
from prior.core.time import as_utc, format_utc
from prior.sdk.time import utc_now
from prior.services.evals import BASELINE, TREATMENT, walk_forward
from prior.services.policy import excess
from prior.store import Store

from scripts.demo.audit import audit, leak
from scripts.demo.report import ATTRIBUTION, DELTA_METRIC as METRIC

PAIRED = f"{TREATMENT} - {BASELINE}"
PAIRED_LABEL = "paired mean weighted excess, % per case both arms took, pairs either arm could not price dropped"
START = "<!-- replay-set:start -->"
END = "<!-- replay-set:end -->"
REPORT_MARKERS = (START, END)
NO_DELTA = "no case carries a settled outcome on both arms, so there is nothing to pair"
HAS_DELTA = "paired per case over the pairs both arms took, 1000 block bootstrap resamples by decision day, 95%"


class ReportError(ValueError):
    """The report file is not something evals.report could have written."""


@dataclass(frozen=True, slots=True)
class ArmReads:
    name: str
    cases: int
    skip_count: int
    mean_excess_when_proceed: float | None


@dataclass(frozen=True, slots=True)
class DeltaReads:
    metric: str
    delta: float | None
    ci_low: float | None
    ci_high: float | None
    reason: str
    dropped_pair_count: int | None


@dataclass(frozen=True, slots=True)
class Change:
    """One decision the arms did not agree on, with the real outcome beside it."""

    case_id: str
    decided_at: datetime
    outcome: str | None
    excess_pct: float | None


@dataclass(frozen=True, slots=True)
class AgentReads:
    agent_id: str
    cases: int
    settled: int
    arms: tuple[ArmReads, ...]
    delta: DeltaReads
    changes: tuple[Change, ...]


@dataclass(frozen=True, slots=True)
class AuditReads:
    cases_audited: int
    violations: tuple[str, ...]
    passed: bool
    leak_passed: bool
    cutoffs_checked: int
    leak_violations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Report:
    name: str
    built_at: datetime
    as_of: datetime
    seed: int
    cases: int
    settled: int
    agents: tuple[AgentReads, ...]
    audit: AuditReads
    decision_sources: int
    outcome_sources: int
    attribution: str
    notes: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "built_at": _iso(self.built_at),
            "as_of": _iso(self.as_of),
            "seed": self.seed,
            "cases": self.cases,
            "settled": self.settled,
            "decision_sources": self.decision_sources,
            "outcome_sources": self.outcome_sources,
            "attribution": self.attribution,
            "notes": list(self.notes),
            "agents": [
                {
                    "agent_id": agent.agent_id,
                    "cases": agent.cases,
                    "settled": agent.settled,
                    "arms": [
                        {
                            "name": arm.name,
                            "cases": arm.cases,
                            "skip_count": arm.skip_count,
                            "mean_excess_when_proceed": arm.mean_excess_when_proceed,
                        }
                        for arm in agent.arms
                    ],
                    "delta": {
                        "metric": agent.delta.metric,
                        "delta": agent.delta.delta,
                        "ci_low": agent.delta.ci_low,
                        "ci_high": agent.delta.ci_high,
                        "reason": agent.delta.reason,
                        "dropped_pair_count": agent.delta.dropped_pair_count,
                    },
                    "changes": [
                        {
                            "case_id": change.case_id,
                            "decided_at": _iso(change.decided_at),
                            "outcome": change.outcome,
                            "excess_pct": change.excess_pct,
                        }
                        for change in agent.changes
                    ],
                }
                for agent in self.agents
            ],
            "audit": {
                "cases_audited": self.audit.cases_audited,
                "violations": list(self.audit.violations),
                "passed": self.audit.passed,
                "leak_passed": self.audit.leak_passed,
                "cutoffs_checked": self.audit.cutoffs_checked,
                "leak_violations": list(self.audit.leak_violations),
            },
        }

    def write(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.as_dict(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return target

    def table(self) -> str:
        return table(self)


def read(path: str | Path) -> Report:
    """Read a written report back, so the README block can be checked against the file."""

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    _check_report(raw)
    return Report(
        name=str(raw["name"]),
        built_at=as_utc(datetime.fromisoformat(str(raw["built_at"]).replace("Z", "+00:00"))),
        as_of=as_utc(datetime.fromisoformat(str(raw["as_of"]).replace("Z", "+00:00"))),
        seed=int(raw["seed"]),
        cases=int(raw["cases"]),
        settled=int(raw["settled"]),
        agents=tuple(
            AgentReads(
                agent_id=str(agent["agent_id"]),
                cases=int(agent["cases"]),
                settled=int(agent["settled"]),
                arms=tuple(
                    ArmReads(
                        name=str(arm["name"]),
                        cases=int(arm["cases"]),
                        skip_count=int(arm["skip_count"]),
                        mean_excess_when_proceed=_float(arm.get("mean_excess_when_proceed")),
                    )
                    for arm in agent["arms"]
                ),
                delta=DeltaReads(
                    metric=str(agent["delta"]["metric"]),
                    delta=_float(agent["delta"].get("delta")),
                    ci_low=_float(agent["delta"].get("ci_low")),
                    ci_high=_float(agent["delta"].get("ci_high")),
                    reason=str(agent["delta"]["reason"]),
                    dropped_pair_count=_int(agent["delta"].get("dropped_pair_count")),
                ),
                changes=tuple(
                    Change(
                        case_id=str(change["case_id"]),
                        decided_at=as_utc(
                            datetime.fromisoformat(str(change["decided_at"]).replace("Z", "+00:00"))
                        ),
                        outcome=None if change.get("outcome") is None else str(change["outcome"]),
                        excess_pct=_float(change.get("excess_pct")),
                    )
                    for change in agent.get("changes") or ()
                ),
            )
            for agent in raw["agents"]
        ),
        audit=AuditReads(
            cases_audited=int(raw["audit"]["cases_audited"]),
            violations=tuple(str(item) for item in raw["audit"]["violations"]),
            passed=bool(raw["audit"]["passed"]),
            leak_passed=bool(raw["audit"]["leak_passed"]),
            cutoffs_checked=int(raw["audit"]["cutoffs_checked"]),
            leak_violations=tuple(str(item) for item in raw["audit"]["leak_violations"]),
        ),
        decision_sources=int(raw["decision_sources"]),
        outcome_sources=int(raw["outcome_sources"]),
        attribution=str(raw["attribution"]),
        notes=tuple(str(note) for note in raw.get("notes") or ()),
    )


def as_dict(report: Report) -> dict[str, Any]:
    """The report as the file holds it."""

    return report.as_dict()


def _check_report(raw: Any) -> None:
    if not isinstance(raw, dict):
        raise ReportError("a report is a JSON object")
    for key in ("name", "built_at", "as_of", "seed", "cases", "settled", "attribution"):
        if key not in raw:
            raise ReportError(f"a report names {key}")
    if not isinstance(raw["agents"], list) or not raw["agents"]:
        raise ReportError("a report carries at least one agent")
    if not isinstance(raw["audit"], dict) or "cases_audited" not in raw["audit"]:
        raise ReportError("a report carries its replay audit")
    for agent in raw["agents"]:
        if not isinstance(agent, dict) or not agent.get("agent_id") or not isinstance(agent.get("delta"), dict):
            raise ReportError("every agent carries an id and a delta")
        if not isinstance(agent.get("arms"), list) or not agent["arms"]:
            raise ReportError(f"agent {agent.get('agent_id')} carries no arm")
        if not isinstance(agent.get("changes", []), list):
            raise ReportError(f"agent {agent.get('agent_id')} carries changes as a list")


def measure(dataset: str | Path, *, now: datetime | None = None, seed: int = 0) -> Report:
    """Rebuild the frozen set into a temp store, audit it, and read the five arms per agent."""

    frozen = load(dataset)
    clock = as_utc(now) if now is not None else max(utc_now(), newest(frozen))
    with tempfile.TemporaryDirectory(prefix="prior-replay-report-") as tmp:
        path = rebuild(frozen.items, Path(tmp) / "replay.db", force=True)
        replay = audit(path, frozen.case_ids)
        honesty = leak(path)
        store = Store(path)
        try:
            held = store.cases(clock)
            agents = tuple(_agent(store, agent_id, clock=clock, seed=seed) for agent_id in frozen.agents)
        finally:
            store.close()
    return Report(
        name=frozen.name,
        built_at=frozen.built_at,
        as_of=clock,
        seed=seed,
        cases=len(held),
        settled=sum(1 for case in held if _settled(case)),
        agents=agents,
        audit=AuditReads(
            cases_audited=len(replay.cases_audited),
            violations=replay.violations,
            passed=replay.passed,
            leak_passed=honesty.passed,
            cutoffs_checked=honesty.cutoffs_checked,
            leak_violations=honesty.violations,
        ),
        decision_sources=sum(1 for item in frozen.items for source in item.sources if source.used_for == "decision"),
        outcome_sources=sum(1 for item in frozen.items for source in item.sources if source.used_for == "outcome"),
        attribution=frozen.attribution or ATTRIBUTION,
        notes=frozen.notes,
    )


def _agent(store: Store, agent_id: str, *, clock: datetime, seed: int) -> AgentReads:
    summary = walk_forward(store, now=clock, agent_id=agent_id, seed=seed)
    mine = tuple(case for case in store.cases(clock) if case.agent_id == agent_id)
    held = {case.id: case for case in mine}
    changes = tuple(_change(held[case_id]) for case_id in summary.disagreements if case_id in held)
    return AgentReads(
        agent_id=agent_id,
        cases=len(mine),
        settled=sum(1 for case in mine if _settled(case)),
        arms=tuple(
            ArmReads(
                name=arm.name,
                cases=_int(arm.metrics.get("cases")),
                skip_count=_int(arm.metrics.get("skip_count")),
                mean_excess_when_proceed=_float(arm.metrics.get(METRIC)),
            )
            for arm in summary.arms
        ),
        delta=_delta(summary),
        changes=changes,
    )


def _change(case: Case) -> Change:
    settled = _settled(case)
    return Change(
        case_id=case.id,
        decided_at=as_utc(case.decided_at),
        outcome=str(case.outcome.label) if settled else None,
        excess_pct=excess(case) if settled else None,
    )


def _delta(summary: EvalSummary) -> DeltaReads:
    paired = summary.deltas.get(PAIRED) or {}
    delta = _float(paired.get("mean_excess_pct"))
    return DeltaReads(
        metric=PAIRED_LABEL,
        delta=delta,
        ci_low=_float(paired.get("ci_low")),
        ci_high=_float(paired.get("ci_high")),
        reason=NO_DELTA if delta is None else HAS_DELTA,
        dropped_pair_count=_int(paired.get("dropped_pair_count")),
    )


def table(report: Report) -> str:
    """The README block: every agent's five arms, then each delta with its interval."""

    lines = [
        f"{report.name}. {report.settled} of them settled, read as of {format_utc(report.as_of)}.",
        "",
        "| Agent | Arm | Cases | Skips | Mean excess when proceed (%) |",
        "|---|---|---|---|---|",
    ]
    for agent in report.agents:
        for arm in agent.arms:
            lines.append(
                f"| `{agent.agent_id}` | `{arm.name}` | {arm.cases} | {arm.skip_count} | {_number(arm.mean_excess_when_proceed)} |"
            )
    lines.extend(
        [
            "",
            f"| Agent | Metric | `{TREATMENT} - {BASELINE}` | Dropped pairs | 95% CI |",
            "|---|---|---|---|---|",
        ]
    )
    for agent in report.agents:
        lines.append(
            f"| `{agent.agent_id}` | {agent.delta.metric} | {_number(agent.delta.delta)}"
            f" | {_number(agent.delta.dropped_pair_count)}"
            f" | {_interval(agent.delta.ci_low, agent.delta.ci_high)} |"
        )
    lines.extend(
        [
            "",
            f"Replay audit over the full set: {report.audit.cases_audited} cases, "
            f"{len(report.audit.violations)} lookahead violations, passed {_flag(report.audit.passed)}. "
            f"Leak sweep: {report.audit.cutoffs_checked} cutoffs, {len(report.audit.leak_violations)} violations, "
            f"passed {_flag(report.audit.leak_passed)}.",
            "",
            f"The arms disagree on {_disagreements(report)} {_plural(_disagreements(report), 'decision')}; "
            f"`evals/report.json` lists each case id with its real outcome and excess beside it.",
            "",
            f"Every case names {report.decision_sources} decision-time sources and {report.outcome_sources} "
            f"outcome sources by public url and timestamp in `evals/dataset.json`. {report.attribution}.",
        ]
    )
    lines.append("")
    lines.extend(_reading(agent) for agent in report.agents)
    return "\n".join(lines)


def _reading(agent: AgentReads) -> str:
    """Read the delta out loud, so the block says what the number does and does not show."""

    if not agent.changes:
        return (
            f"`{agent.agent_id}`: the five arms take the same decision on all {agent.cases} cases, "
            f"so there is nothing to separate here."
        )
    if agent.delta.delta is None:
        return f"`{agent.agent_id}`: no delta to read, {agent.delta.reason}."
    return (
        f"`{agent.agent_id}`: `{TREATMENT}` is {_number(agent.delta.delta)} points per case against "
        f"`{BASELINE}`, interval {_interval(agent.delta.ci_low, agent.delta.ci_high)}, so {_verdict(agent.delta)}. "
        f"The arms disagree on {len(agent.changes)} of {agent.cases} decisions."
    )


def _verdict(delta: DeltaReads) -> str:
    if delta.ci_low is None or delta.ci_high is None:
        return "the interval is not read here"
    if delta.ci_low > 0:
        return "the interval stays above zero and this set favours the memory"
    if delta.ci_high < 0:
        return "the interval stays below zero and this set favours the fixed checklist"
    return "the interval spans zero and this set does not separate the two arms"


def splice(readme: str | Path, block: str) -> str:
    """Replace the block between the markers, and refuse a README that lost them."""

    text = Path(readme).read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise ValueError(f"{readme} has no {START} / {END} markers")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{START}\n{block}\n{END}{tail}"


def _disagreements(report: Report) -> int:
    return sum(len(agent.changes) for agent in report.agents)


def _settled(case: Any) -> bool:
    outcome = case.outcome
    return outcome is not None and getattr(outcome, "status", None) == "settled"


def newest(frozen: ReplaySet) -> datetime:
    """The frozen set's newest knowledge timestamp, so a read at it sees every fact."""

    times = [as_utc(frozen.built_at)]
    for item in frozen.items:
        times.extend(
            [as_utc(item.case.decided_at), as_utc(item.case.known_at), as_utc(item.case.recorded_at)]
        )
        times.extend(as_utc(reading.known_at) for reading in item.readings)
        times.extend(as_utc(source.observed_at) for source in item.sources)
    return max(times)


def _float(value: Any) -> float | None:
    return None if value is None else float(value)


def _int(value: Any) -> int:
    return 0 if value is None else int(value)


def _number(value: float | None) -> str:
    return "-" if value is None else format(value, ".6g")


def _interval(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return "-"
    return f"[{_number(low)}, {_number(high)}]"


def _plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"


def _flag(value: bool) -> str:
    return "true" if value else "false"


def _iso(value: datetime) -> str:
    return as_utc(value).isoformat().replace("+00:00", "Z")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    report = measure(args.dataset, seed=args.seed)
    path = report.write(args.out)
    print(f"wrote\t{path}")
    print(f"cases\t{report.cases}")
    print(f"settled\t{report.settled}")
    print(f"audit_violations\t{len(report.audit.violations)}")
    print(f"audit_passed\t{_flag(report.audit.passed)}")
    if args.readme:
        Path(args.readme).write_text(splice(args.readme, report.table()) + "\n", encoding="utf-8")
        print(f"table\t{args.readme}")
    if args.render:
        print(report.table())
    return 0 if report.audit.passed else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m evals.report",
        description="Read the frozen replay set through the walk-forward eval and write its report.",
    )
    parser.add_argument("--dataset", default="evals/dataset.json", help="frozen replay set to read")
    parser.add_argument("--out", default="evals/report.json", help="where to write the report")
    parser.add_argument("--readme", default=None, help="README whose replay table block is regenerated")
    parser.add_argument("--seed", type=int, default=0, help="the eval's own seed")
    parser.add_argument("--render", action="store_true", help="print the README table")
    return parser


if __name__ == "__main__":
    sys.exit(main())
