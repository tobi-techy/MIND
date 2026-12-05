"""The loosening: a rule that refused winners, the version the gate widened it to, and what that admits.

One command, one run, one sequence. A skip rule adopted at a cutoff refuses trades that would have
won; the gate's miss-versus-save test sees those refusals and proposes a loosened version of the same
rule with its threshold raised, citing the cases the parent refused; the loosened condition admits
trades the parent refused, and their realized returns are the paired delta against a parent arm that
skipped them.

When no cutoff supplies that sequence the gate refused the rule instead, so the run prints the
refusal: the candidate the guard alone turns down, nearest its ceiling, its condition in plain words,
the share of considered cases it fires on beside the ceiling the guard enforces, the settled cases
after the cutoff whose facts satisfy it and what they returned, and the guard's own verdict. That is
a finished answer on the current gate and the command exits zero for it.

Every figure printed is read from the run it just made: the rule handles, thresholds, evidence ids,
admitted case ids and their returns come from the gate's records and from the replay's settlements.
Nothing is typed in. A field the run cannot supply is named as missing, and only then does the
command exit non-zero, so a change in the gate shows up as a missing field rather than as a stale
number.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random
from statistics import median
from typing import Any, Callable, Sequence

from evals.set import ReplayItem, load as load_set
from prior.core.conditions import matches
from prior.core.models import Case, Outcome, Recalled, RuleVersion
from prior.core.time import as_utc, format_utc, parse_utc, visible_at
from prior.recall import recall
from prior.services.checkback import refusal_for
from prior.services.consolidate import ConsolidationResult, consolidate
from prior.services.gate_stats import BLANKET_FRACTION, SKIPPED, stats as fired_stats
from prior.services.policy import SKIP, decide
from prior.services.settle import settle_from_readings
from prior.services.similar import nearest

from scripts.demo.report import ATTRIBUTION

DEFAULT_SET = Path("evals/dataset.json")
DEFAULT_AGENT = "ag_replay_spot"
LOOSE_SUFFIX = "-loose"
RESAMPLES = 1000
CONFIDENCE = 0.95
SEED = 0
METRIC = (
    f"paired decision return, % per admitted trade: the loosened arm takes, the parent arm skipped at 0; "
    f"{RESAMPLES} block resamples by decision day, {CONFIDENCE:.0%}"
)


class Missing(Exception):
    """The run does not hold a figure the sequence prints."""

    def __init__(self, fields: Sequence[str]) -> None:
        self.fields = tuple(fields)
        super().__init__("; ".join(self.fields))


@dataclass(slots=True)
class Memory:
    """What one arm knows as it walks the set: the cases it decided, their settlements, its rules."""

    _cases: list[Case] = field(default_factory=list)
    _outcomes: list[Outcome] = field(default_factory=list)
    _rules: list[RuleVersion] = field(default_factory=list)

    def cases(self, clock: datetime) -> tuple[Case, ...]:
        cutoff = as_utc(clock)
        return tuple(
            case
            for case in self._cases
            if as_utc(case.decided_at) <= cutoff and as_utc(case.known_at) <= cutoff
        )

    def rule_versions(self, clock: datetime) -> tuple[RuleVersion, ...]:
        cutoff = as_utc(clock)
        return tuple(rule for rule in self._rules if as_utc(rule.known_at) <= cutoff)

    def record_rule(self, rule: RuleVersion) -> RuleVersion:
        self._rules.append(rule)
        return rule

    def visible(self, clock: datetime):
        return visible_at(
            {
                "cases": tuple(self._cases),
                "outcomes": tuple(self._outcomes),
                "rule_versions": tuple(self._rules),
                "subjects": (),
            },
            clock,
        )

    def settled_by(self) -> datetime | None:
        return max((as_utc(outcome.known_at) for outcome in self._outcomes), default=None)


@dataclass(frozen=True, slots=True)
class Stats:
    n: int
    mean: float | None
    median: float | None
    positive: int
    negative: int

    @classmethod
    def of(cls, values: Sequence[float | None]) -> Stats:
        known = [float(value) for value in values if value is not None]
        if not known:
            return cls(0, None, None, 0, 0)
        return cls(
            n=len(known),
            mean=sum(known) / len(known),
            median=median(known),
            positive=sum(1 for value in known if value > 0),
            negative=sum(1 for value in known if value < 0),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "n": self.n,
            "mean": self.mean,
            "median": self.median,
            "positive": self.positive,
            "negative": self.negative,
        }


@dataclass(frozen=True, slots=True)
class Delta:
    value: float | None
    low: float | None
    high: float | None
    n: int
    days: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "low": self.low, "high": self.high, "n": self.n, "days": self.days}


@dataclass(frozen=True, slots=True)
class Loosening:
    parent: RuleVersion
    loosened: RuleVersion
    at: datetime
    refused: tuple[Case, ...]
    admitted: tuple[Case, ...]
    still: tuple[Case, ...]
    delta: Delta

    @property
    def threshold(self) -> float | None:
        return _leaf_value(self.loosened.condition)

    @property
    def parent_threshold(self) -> float | None:
        return _leaf_value(self.parent.condition)

    def as_dict(self) -> dict[str, Any]:
        return {
            "parent": _rule(self.parent),
            "loosened": _rule(self.loosened),
            "at": format_utc(self.at),
            "parent_threshold": self.parent_threshold,
            "threshold": self.threshold,
            "refused": _cases(self.refused),
            "admitted": _cases(self.admitted),
            "still_refused": _cases(self.still),
            "delta": self.delta.as_dict(),
            "metric": METRIC,
        }


@dataclass(frozen=True, slots=True)
class Refusal:
    """The candidate the blanket guard refused, and what its condition would have refused had it been live."""

    handle: str
    condition: dict[str, Any]
    rejected: tuple[str, ...]
    fired: int
    considered: int
    ceiling: float
    refused: tuple[Case, ...]
    stats: Stats

    @property
    def share(self) -> float:
        return self.fired / self.considered if self.considered else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "handle": self.handle,
            "condition": self.condition,
            "rejected": list(self.rejected),
            "fired": self.fired,
            "considered": self.considered,
            "share": self.share,
            "ceiling": self.ceiling,
            "refused": _cases(self.refused),
            "stats": self.stats.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class Attempt:
    """One cutoff taken through train, forward and gate, and what it could or could not supply."""

    adopt_at: datetime
    adopted: tuple[RuleVersion, ...]
    loosening: Loosening | None
    missing: tuple[str, ...]
    refusal: Refusal | None = None

    @property
    def held(self) -> bool:
        return self.loosening is not None and not self.missing

    def as_dict(self) -> dict[str, Any]:
        return {
            "adopt_at": format_utc(self.adopt_at),
            "adopted": [_rule(rule) for rule in self.adopted],
            "loosening": None if self.loosening is None else self.loosening.as_dict(),
            "refusal": None if self.refusal is None else self.refusal.as_dict(),
            "missing": list(self.missing),
        }


@dataclass(frozen=True, slots=True)
class Findings:
    set_name: str
    built_at: datetime
    cases: int
    agent_id: str
    instant: datetime
    commit: str
    branch: str
    tried: tuple[Attempt, ...]

    @property
    def chosen(self) -> Attempt:
        for attempt in self.tried:
            if attempt.held:
                return attempt
        raise Missing(tuple(reason for attempt in self.tried for reason in attempt.missing) or ("no cutoff tried",))

    @property
    def loosening(self) -> Loosening:
        found = self.chosen.loosening
        if found is None:
            raise Missing(self.chosen.missing)
        return found

    @property
    def refused_by_guard(self) -> Attempt:
        """The cutoff whose refused candidate sits closest to the guard's ceiling; the one the screen shows."""

        made = [attempt for attempt in self.tried if attempt.refusal is not None]
        if not made:
            raise Missing(tuple(reason for attempt in self.tried for reason in attempt.missing) or ("no cutoff tried",))
        return min(
            made,
            key=lambda attempt: (
                len(attempt.refusal.rejected) > 1 if attempt.refusal else True,
                attempt.refusal.share if attempt.refusal else 1.0,
            ),
        )

    @property
    def refusal(self) -> Refusal:
        found = self.refused_by_guard.refusal
        if found is None:
            raise Missing(self.refused_by_guard.missing)
        return found

    def as_dict(self) -> dict[str, Any]:
        shown = next((attempt for attempt in self.tried if attempt.held), None) or self.refused_by_guard
        body: dict[str, Any] = {
            "set": self.set_name,
            "built_at": format_utc(self.built_at),
            "cases": self.cases,
            "agent": self.agent_id,
            "read_at": format_utc(self.instant),
            "commit": self.commit,
            "branch": self.branch,
            "tried": [attempt.as_dict() for attempt in self.tried],
            "chosen": format_utc(shown.adopt_at),
            "attribution": ATTRIBUTION,
        }
        if shown.refusal is not None:
            body["refusal"] = shown.refusal.as_dict()
        return body


def cutoffs(items: Sequence[ReplayItem]) -> tuple[datetime, ...]:
    """Every Monday between the set's first and last decision, the grid the gate can be run on."""

    days = sorted(as_utc(item.case.decided_at) for item in items)
    if not days:
        return ()
    day = days[0].replace(hour=0, minute=0, second=0, microsecond=0)
    grid: list[datetime] = []
    while day <= days[-1]:
        if day.weekday() == 0 and day > days[0]:
            grid.append(day)
        day += timedelta(days=1)
    return tuple(grid)


def decide_set(
    items: Sequence[ReplayItem],
    memory: Memory,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
) -> None:
    """Walk the set in decision order, deciding each case on what its memory can see, then settling it."""

    for item in items:
        clock = as_utc(item.case.decided_at)
        if since is not None and clock < since:
            continue
        if until is not None and clock >= until:
            continue
        _decide_one(item, memory, clock)


def _decide_one(item: ReplayItem, memory: Memory, clock: datetime) -> None:
    case = item.case
    visible = memory.visible(clock)
    pool = tuple(other for other in visible.cases if other.id != case.id)
    neighbours = nearest(
        case.snapshot.facts,
        pool,
        as_of=clock,
        mint=case.instrument.mint,
        subject_id=case.subject_id,
    )
    hint, _ = decide(case.snapshot.facts, rules=memory.rule_versions(clock), neighbours=neighbours, cutoff=clock)
    found = recall(visible, case.snapshot, clock, agent_id=case.agent_id, subject_id=case.subject_id)
    recorded = case.model_copy(
        update={
            "action": SKIP if hint == SKIP else case.action,
            "recalled": Recalled(
                trace_id=found.trace_id,
                cutoff=clock,
                retrieved=found.retrieved,
                max_known_at=found.max_known_at,
            ),
        }
    )
    outcome = settle_from_readings(
        recorded,
        item.readings,
        previous=None,
        refusal=refusal_for(recorded, memory.visible(clock)),
    )
    memory._cases.append(recorded.model_copy(update={"outcome": outcome}))
    if outcome is not None:
        memory._outcomes.append(outcome)


def attempt(
    items: Sequence[ReplayItem],
    *,
    adopt_at: datetime,
    agent_id: str,
    window: datetime | None = None,
    gate: Callable[..., ConsolidationResult] = consolidate,
    seed: int = SEED,
) -> Attempt:
    """Train up to `adopt_at`, adopt what the gate accepted there, walk forward, read the loosening."""

    at = as_utc(adopt_at)
    memory = Memory()
    decide_set(items, memory, until=at)
    trained = gate(memory, now=at, agent_id=agent_id)
    adopted = tuple(
        version.model_copy(update={"status": "current"})
        for version in trained.proposed
        if not version.handle.endswith(LOOSE_SUFFIX)
    )
    if not adopted:
        refused = _blanket_refusal(trained.screened)
        if refused is None:
            return Attempt(at, (), None, (_no_rule(trained),))
        screen, fired, considered = refused
        decide_set(items, memory, since=at, until=None if window is None else as_utc(window))
        end = max(memory.settled_by() or at, at) + timedelta(days=1)
        settled = tuple(
            case
            for case in memory.cases(end)
            if as_utc(case.decided_at) >= at and matches(screen.condition, case.snapshot.facts, case.decided_at)
        )
        if not settled:
            return Attempt(at, (), None, (_no_rule(trained), "no settled case after the cutoff satisfies the refused condition"))
        found = Refusal(
            handle=screen.handle,
            condition=screen.condition,
            rejected=tuple(screen.rejected),
            fired=fired,
            considered=considered,
            ceiling=BLANKET_FRACTION,
            refused=settled,
            stats=Stats.of([_realized(case) for case in settled]),
        )
        return Attempt(at, (), None, (_no_rule(trained),), refusal=found)
    for version in adopted:
        memory.record_rule(version)
    decide_set(items, memory, since=at, until=None if window is None else as_utc(window))
    end = max(memory.settled_by() or at, at) + timedelta(days=1)
    final = gate(memory, now=end, agent_id=agent_id)
    proposed = tuple(version for version in final.proposed if version.handle.endswith(LOOSE_SUFFIX))
    if not proposed:
        return Attempt(at, adopted, None, (_why_not(final),))
    found, problems = _read(memory, adopted, proposed[0], at=at, seed=seed)
    return Attempt(at, adopted, found, problems)


def _no_rule(result: ConsolidationResult) -> str:
    """Why the gate accepted nothing here, in its own words for each candidate it screened."""

    head = "the gate accepted no rule at this cutoff, so no rule refused a trade and none can loosen"
    reasons = [f"{screen.handle} rejected: {', '.join(screen.rejected)}" for screen in result.screened if screen.rejected]
    return f"{head}; {len(result.screened)} candidates screened: " + "; ".join(reasons) if reasons else head


def _blanket_refusal(screens: Sequence[Any]) -> tuple[Any, int, int] | None:
    """The candidate the guard refused on its own, nearest its ceiling.

    A screen the guard alone turns down is the one the refusal can be read from: every other reason
    is another test's opinion of the candidate, and the share of the book is then the guard's alone.
    Only when no screen is turned down by the guard alone does any blanket rejection answer.
    """

    best: tuple[bool, float, Any, int, int] | None = None
    for screen in screens:
        if not isinstance(getattr(screen, "condition", None), dict):
            continue
        reasons = tuple(getattr(screen, "rejected", ()))
        for reason in reasons:
            counts = _blanket(reason)
            if counts is None:
                continue
            fired, considered = counts
            share = fired / considered if considered else 0.0
            if best is None or (len(reasons) == 1, -share) > (best[0], -best[1]):
                best = (len(reasons) == 1, share, screen, fired, considered)
    return None if best is None else (best[2], best[3], best[4])


def _blanket(reason: str) -> tuple[int, int] | None:
    """The guard's own ratio, `blanket:412/414`, as its two counts."""

    if not reason.startswith("blanket:"):
        return None
    fired, _, considered = reason[len("blanket:") :].partition("/")
    try:
        return int(fired), int(considered)
    except ValueError:
        return None


def _words(condition: dict[str, Any]) -> str:
    """A condition in plain words: one fact, one comparison, one threshold."""

    clauses = condition.get("all")
    clause = clauses[0] if isinstance(clauses, list) and len(clauses) == 1 else None
    operators = {">=": "at least", "<=": "at most", ">": "over", "<": "under", "==": "exactly"}
    if not isinstance(clause, dict) or set(clause) != {"fact", "op", "value"} or clause["op"] not in operators:
        return json.dumps(condition, sort_keys=True)
    fact = str(clause["fact"]).replace("_", " ")
    return f"{fact} {operators[clause['op']]} {clause['value']}"


def _why_not(result: ConsolidationResult) -> str:
    for screen in result.screened:
        if screen.handle.endswith(LOOSE_SUFFIX):
            rejected = ", ".join(screen.rejected) or "no reason recorded"
            return f"the gate refused the loosening: {rejected}"
    return (
        f"the gate proposed no loosening among {len(result.screened)} candidates screened: no current skip "
        "rule refused more trades that would have won than it saved"
    )


def _read(
    memory: Memory,
    adopted: Sequence[RuleVersion],
    loosened: RuleVersion,
    *,
    at: datetime,
    seed: int,
) -> tuple[Loosening | None, tuple[str, ...]]:
    parent = next((rule for rule in adopted if f"{rule.handle}{LOOSE_SUFFIX}" == loosened.handle), None)
    if parent is None:
        return None, (f"the gate loosened {loosened.handle} but no adopted version {loosened.handle} names a parent",)
    refused = tuple(
        case
        for case in memory.cases(loosened.known_at)
        if as_utc(case.decided_at) >= at and case.action == "skip" and _blamed(case, parent)
    )
    admitted = tuple(
        case for case in refused if matches(loosened.condition, case.snapshot.facts, case.decided_at)
    )
    still = tuple(case for case in refused if case not in admitted)
    found = Loosening(
        parent=parent,
        loosened=loosened,
        at=as_utc(loosened.known_at),
        refused=refused,
        admitted=admitted,
        still=still,
        delta=delta(admitted, seed=seed),
    )
    return found, _need(found)


def _need(found: Loosening) -> tuple[str, ...]:
    problems: list[str] = []
    if not found.refused:
        problems.append("no settled case the parent rule refused in the window")
    if not found.parent.evidence:
        problems.append("the parent rule cites no evidence ids")
    if not found.loosened.evidence:
        problems.append("the loosened version cites no evidence ids")
    if found.parent_threshold is None:
        problems.append("the parent rule states no threshold")
    if found.threshold is None:
        problems.append("the loosened condition states no threshold")
    if not found.admitted:
        problems.append("the loosened rule admits no trade the parent refused")
    elif any(_realized(case) is None for case in found.admitted):
        problems.append("an admitted trade has no realized return")
    if found.delta.n < 2:
        problems.append("the paired delta has no interval below two admitted trades")
    return tuple(problems)


def delta(admitted: Sequence[Case], *, seed: int = SEED) -> Delta:
    """The parent arm skipped these at zero; the loosened arm takes them at their realized return."""

    pairs = [(case, 0.0, float(_realized(case))) for case in admitted if _realized(case) is not None]
    values = [treat - base for _, base, treat in pairs]
    if not values:
        return Delta(None, None, None, 0)
    mean = sum(values) / len(values)
    days = len({as_utc(case.decided_at).date() for case, _, _ in pairs})
    if len(values) < 2 or days < 2:
        return Delta(mean, None, None, len(values), days)
    low, high = _bootstrap(pairs, seed=seed)
    return Delta(mean, low, high, len(values), days)


def _bootstrap(pairs: Sequence[tuple[Case, float, float]], *, seed: int) -> tuple[float, float]:
    blocks: dict[Any, list[tuple[float, float]]] = {}
    for case, base, treat in pairs:
        blocks.setdefault(as_utc(case.decided_at).date(), []).append((base, treat))
    groups = list(blocks.values())
    rng = Random(seed)
    samples: list[float] = []
    for _ in range(RESAMPLES):
        picked = [groups[rng.randrange(len(groups))] for _ in groups]
        base = [value for group in picked for value, _ in group]
        treat = [value for group in picked for _, value in group]
        samples.append(sum(treat) / len(treat) - sum(base) / len(base))
    samples.sort()
    edge = (1.0 - CONFIDENCE) / 2.0
    return _quantile(samples, edge), _quantile(samples, 1.0 - edge)


def _quantile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    position = q * (len(values) - 1)
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def _attribution(case: Case):
    return getattr(case.outcome, "attribution", None)


def _realized(case: Case) -> float | None:
    return getattr(_attribution(case), "decision_return_pct", None)


def _benchmark(case: Case) -> float | None:
    return getattr(_attribution(case), "benchmark_return_pct", None)


def _over(case: Case) -> float | None:
    taken, benchmark = _realized(case), _benchmark(case)
    if taken is None or benchmark is None:
        return None
    return taken - benchmark


def _blamed(case: Case, rule: RuleVersion) -> bool:
    """Whether this skip's refusal is on the rule, by the settlement's blame or its retrieval log."""

    if getattr(_attribution(case), "refused_by", None) == f"rule:{rule.handle}":
        return True
    names = {rule.handle, rule.id, rule.rule_id}
    return case.recalled is not None and any(
        item.matched and item.type == "rule" and item.id in names for item in case.recalled.retrieved
    )


def _leaf_value(condition: dict[str, Any]) -> float | None:
    clauses = condition.get("all")
    leaf = clauses[0] if isinstance(clauses, list) and clauses and isinstance(clauses[0], dict) else condition
    value = leaf.get("value") if isinstance(leaf, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _rule(rule: RuleVersion) -> dict[str, Any]:
    return {
        "id": rule.id,
        "handle": rule.handle,
        "condition": rule.condition,
        "status": rule.status,
        "evidence": list(rule.evidence),
        "valid_from": format_utc(rule.valid_from),
        "known_at": format_utc(rule.known_at),
    }


def _cases(cases: Sequence[Case]) -> list[dict[str, Any]]:
    return [
        {
            "case_id": case.id,
            "symbol": case.instrument.symbol,
            "decided_at": format_utc(case.decided_at),
            "action": case.action,
            "status": _status(case),
            "decision_return_pct": _realized(case),
            "benchmark_return_pct": _benchmark(case),
            "over_benchmark_pct": _over(case),
            "skipped_excess_pct": getattr(_attribution(case), "excess_return_pct", None),
        }
        for case in cases
    ]


def find(
    items: Sequence[ReplayItem],
    *,
    agent_id: str = DEFAULT_AGENT,
    cutoff: datetime | None = None,
    gate: Callable[..., ConsolidationResult] = consolidate,
    seed: int = SEED,
) -> tuple[Attempt, ...]:
    """Every cutoff tried, in order, stopping at the first that supplies the whole sequence.

    With `cutoff` pinned the grid is that one cutoff and the forward window closes at the end of its
    decision day, so the refusals read are one cohort.
    """

    if cutoff is not None:
        at = as_utc(cutoff)
        return (attempt(items, adopt_at=at, agent_id=agent_id, window=_day_end(at), gate=gate, seed=seed),)
    tried: list[Attempt] = []
    for at in cutoffs(items):
        made = attempt(items, adopt_at=at, agent_id=agent_id, gate=gate, seed=seed)
        tried.append(made)
        if made.held:
            break
    return tuple(tried)


def _day_end(at: datetime) -> datetime:
    return as_utc(at).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


def as_dict(findings: Findings) -> dict[str, Any]:
    return findings.as_dict()


def render(findings: Findings, *, limit: int = 5) -> str:
    chosen = findings.chosen
    found = findings.loosening
    lines = [
        f"read at\t{format_utc(findings.instant)}",
        f"commit\t{findings.commit}\tbranch\t{findings.branch}",
        f"set\t{findings.set_name}\tbuilt\t{format_utc(findings.built_at)}\tcases\t{findings.cases}",
        f"agent\t{findings.agent_id}",
        f"adopt at\t{format_utc(chosen.adopt_at)}\tcutoffs tried\t{len(findings.tried)}",
        _window_line(found.refused),
        "legend\ttaking it % is the check-back's counterfactual for a skip, the return the trade would"
        " have made; skipped excess % is the gate's own statistic, that skip scored as holding nothing"
        " against the benchmark",
        "",
        f"The rule refused winners: {found.parent.handle}, adopted {format_utc(found.parent.valid_from)}",
        f"condition\t{json.dumps(found.parent.condition, sort_keys=True)}",
        f"cited\t{len(found.parent.evidence)}\t{_ids(found.parent.evidence, limit)}",
        *_taking_line("refused", found.refused),
        _gate_line(found.refused),
        "",
        f"The gate loosened it: {found.loosened.handle} at {format_utc(found.at)}",
        f"threshold\t{_number(found.threshold)}\tfrom\t{_number(found.parent_threshold)}",
        f"condition\t{json.dumps(found.loosened.condition, sort_keys=True)}",
        f"cited\t{len(found.loosened.evidence)}\t{_ids(found.loosened.evidence, limit)}",
        *_taking_line("admitted", found.admitted),
        (
            f"paired delta\t{_number(found.delta.value)}\tlow\t{_number(found.delta.low)}"
            f"\thigh\t{_number(found.delta.high)}\tn\t{found.delta.n}\tmetric\t{METRIC}"
        ),
        *_interval_note(found.delta),
        _benchmark_line(found.admitted),
        *_taking_line("still refused", found.still),
        "",
        "Trades the parent refused and the loosened version takes, best first",
        "case\tsymbol\tdecided_at\tstatus\ttaking it %\tbenchmark %\tover benchmark %",
    ]
    rows = sorted(
        (case for case in found.admitted if _realized(case) is not None),
        key=lambda case: (-float(_realized(case) or 0.0), case.id),
    )
    for case in rows[:limit]:
        lines.append(
            f"{case.id}\t{case.instrument.symbol}\t{format_utc(case.decided_at)}"
            f"\t{_status(case)}\t{_number(_realized(case))}\t{_number(_benchmark(case))}"
            f"\t{_number(_over(case))}"
        )
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more, pass --limit {len(rows)} or --json")
    lines.extend(["", f"attribution\t{ATTRIBUTION}"])
    return "\n".join(lines)


def render_refusal(findings: Findings) -> str:
    attempt = findings.refused_by_guard
    found = findings.refusal
    reason = next(reason for reason in found.rejected if reason.startswith("blanket:"))
    lines = [
        f"read at\t{format_utc(findings.instant)}",
        f"commit\t{findings.commit}\tbranch\t{findings.branch}",
        f"set\t{findings.set_name}\tbuilt\t{format_utc(findings.built_at)}\tcases\t{findings.cases}",
        f"agent\t{findings.agent_id}",
        f"deciding at\t{format_utc(attempt.adopt_at)}\tcutoffs tried\t{len(findings.tried)}",
        "",
        f"The gate is deciding about: {found.handle}",
        f"condition\t{json.dumps(found.condition, sort_keys=True)}",
        f"in words\t{_words(found.condition)}",
        (
            f"fires\t{found.fired} of {found.considered} considered cases\t{found.share:.1%}"
            f"\tceiling\t{found.ceiling:.0%}"
        ),
        "",
        f"What it would have refused had it been live: settled cases from {format_utc(attempt.adopt_at)}"
        " whose facts satisfy its condition",
        "legend\ttaking it % is the check-back's counterfactual for a skip, the return the trade would have made",
        (
            f"refused\t{len(found.refused)}\twinners\t{found.stats.positive}\tmean taking it %"
            f"\t{_number(found.stats.mean)}\tmedian\t{_number(found.stats.median)}"
            f"\tup\t{found.stats.positive}\tdown\t{found.stats.negative}"
        ),
        "",
        f"Verdict: the gate rejects it, {reason}, so no rule is adopted at {format_utc(attempt.adopt_at)}"
        " and nothing is refused.",
        "",
        f"attribution\t{ATTRIBUTION}",
    ]
    return "\n".join(lines)


def _window_line(cases: Sequence[Case]) -> str:
    days = sorted({format_utc(case.decided_at)[:10] for case in cases})
    shown = ", ".join(days[:3]) + (f", ... {len(days) - 3} more" if len(days) > 3 else "")
    count = "decision day" if len(days) == 1 else "decision days"
    return f"window\t{len(days)} {count} after the cutoff\t{shown}"


def _interval_note(found: Delta) -> list[str]:
    if found.low is not None or found.days >= 2:
        return []
    return [
        f"note\t{found.n} admitted trades on {found.days} decision day, so the pair is bootstrapped over "
        "one block and no interval is printed rather than a zero-width one"
    ]


def _taking_line(name: str, cases: Sequence[Case]) -> list[str]:
    stats = Stats.of([_realized(case) for case in cases])
    return [
        f"{name}\t{stats.n}\tmean taking it %\t{_number(stats.mean)}\tmedian\t{_number(stats.median)}"
        f"\tup\t{stats.positive}\tdown\t{stats.negative}"
    ]


def _gate_line(cases: Sequence[Case]) -> str:
    found = fired_stats(cases, statistic=SKIPPED)
    interval = "-" if found.ci_low is None else f"[{_number(found.ci_low)}, {_number(found.ci_high)}]"
    return (
        f"gate counted it as\tsaved\t{found.saved}\tmissed\t{found.missed}"
        f"\tmean skipped excess %\t{_number(found.mean_edge)}\tinterval\t{interval}"
        f"\teffective\t{found.n_effective:.1f}"
    )


def _benchmark_line(cases: Sequence[Case]) -> str:
    benchmark = [_benchmark(case) for case in cases if _benchmark(case) is not None]
    over = [_over(case) for case in cases if _over(case) is not None]
    mean = None if not benchmark else sum(benchmark) / len(benchmark)
    mean_over = None if not over else sum(over) / len(over)
    return (
        f"against the benchmark\tmean benchmark return %\t{_number(mean)}\tn\t{len(benchmark)}"
        f"\tmean over benchmark %\t{_number(mean_over)}\tn\t{len(over)}"
    )


def _status(case: Case) -> str:
    return str(getattr(case.outcome, "status", None) or "unsettled")


def _ids(values: Sequence[str], limit: int) -> str:
    shown = ", ".join(values[:limit]) or "-"
    return f"{shown}{f' ... {len(values) - limit} more' if len(values) > limit else ''}"


def _number(value: float | None) -> str:
    return "-" if value is None else f"{value:.4f}"


def _provenance(root: Path) -> tuple[str, str]:
    def read(*args: str) -> str:
        try:
            found = subprocess.run(
                ["git", *args],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return "unknown"
        return found.stdout.strip() or "unknown"

    return read("rev-parse", "--short", "HEAD"), read("rev-parse", "--abbrev-ref", "HEAD")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    loaded = load_set(args.dataset)
    items = sorted(loaded.items, key=lambda item: (as_utc(item.case.decided_at), item.case.id))
    tried = find(
        items,
        agent_id=args.agent,
        cutoff=None if args.cutoff is None else _instant(args.cutoff),
        seed=args.seed,
    )
    commit, branch = _provenance(Path(__file__).resolve().parents[2])
    findings = Findings(
        set_name=loaded.name,
        built_at=loaded.built_at,
        cases=len(items),
        agent_id=args.agent,
        instant=datetime.now(timezone.utc),
        commit=commit,
        branch=branch,
        tried=tried,
    )
    if any(attempt.held for attempt in tried):
        if args.json:
            print(json.dumps(findings.as_dict(), sort_keys=True, indent=2))
        else:
            print(render(findings, limit=args.limit))
        return 0
    if any(attempt.refusal is not None for attempt in tried):
        if args.json:
            print(json.dumps(findings.as_dict(), sort_keys=True, indent=2))
        else:
            print(render_refusal(findings))
        return 0
    for made in tried:
        print(f"cutoff\t{format_utc(made.adopt_at)}\tmissing\t{'; '.join(made.missing)}")
    print(
        "no loosening and no guard refusal on this run: no cutoff supplied every field either screen prints, "
        "listed above. Nothing is substituted for a missing figure.",
        file=sys.stderr,
    )
    return 1


def _instant(text: str) -> datetime:
    """An ISO-8601 instant, or a bare date read as UTC midnight."""

    try:
        return parse_utc(text)
    except ValueError:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.demo.loosening",
        description=__doc__.splitlines()[0],
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_SET, help="the frozen replay set to walk")
    parser.add_argument("--agent", default=DEFAULT_AGENT, help="the agent whose memory the run learns in")
    parser.add_argument(
        "--cutoff",
        default=None,
        help="pin one cutoff, ISO-8601: adopt there and read only its decision day, one cohort; "
        "default tries the Monday grid and reads every decision day after the cutoff it adopts at",
    )
    parser.add_argument("--limit", type=int, default=5, help="admitted trades to print")
    parser.add_argument("--seed", type=int, default=SEED, help="bootstrap seed")
    parser.add_argument("--json", action="store_true", help="print every figure as JSON")
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
