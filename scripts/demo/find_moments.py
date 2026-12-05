"""The demo's moments: a Prior skip beside a baseline take that settled a loss, and skips since loosened.

The live half pairs the two arms on one instant of one market: the treatment arm skipped, the
baseline arm took the trade, and that take settled in the red. The replay half reads the shipped
eval report and looks each change up in the frozen replay store, so a skip-loss moment can be
shown before the live store has settled one. A row carries the market, the instant, the refuser
when a store names one, the evidence ids behind it, and what the take lost.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from prior.core.errors import PriorError
from prior.core.models import Case, Outcome
from prior.core.time import as_utc, format_utc, parse_utc
from prior.services import checkback
from prior.store import Store

from scripts.demo.loop import DB_ENV, DEFAULT_DB
from scripts.demo.recorded import ARMS
from scripts.demo.report import ATTRIBUTION

BASELINE = "no_memory"
TREATMENT = "prior"
SKIP = "skip"
TAKES = ("buy", "bet_yes", "open_long")
LOSS_LABELS = ("loss", "rug")
BET_LOSSES = (("bet_yes", "resolved_no"), ("bet_no", "resolved_yes"))
LOOSE_SUFFIX = "-loose"
DEFAULT_REPORT = Path("evals/report.json")
DEFAULT_DATASET = Path("evals/dataset.json")
UNNAMED = "not recorded at decision time"
LIVE_REASON = "no stored refusal blame and no rule version visible at the skip"
REPLAY_REASON = "the shipped eval keeps the decision that skipped, not the rule behind it"


@dataclass(frozen=True, slots=True)
class Moment:
    source: str
    agent_id: str
    kind: str
    symbol: str
    market: str
    decided_at: datetime
    skip_case_id: str | None
    take_case_id: str
    take_action: str
    label: str
    take_pct: float | None
    excess_pct: float | None
    refuser: str | None
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Scan:
    source: str
    where: str
    skips: int
    takes: int
    losses: int
    moments: tuple[Moment, ...]
    unnamed: int
    reason: str | None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Missed:
    case_id: str
    symbol: str
    market: str
    decided_at: datetime
    label: str
    settled_pct: float | None


@dataclass(frozen=True, slots=True)
class Loosened:
    handle: str
    refuser: str
    rule_id: str
    agent_id: str
    valid_from: datetime
    condition: dict[str, Any]
    effect: dict[str, Any]
    evidence: tuple[str, ...]
    misses: tuple[Missed, ...]


@dataclass(frozen=True, slots=True)
class Findings:
    as_of: datetime
    live: tuple[Scan, ...]
    replay: tuple[Scan, ...]
    loosened: tuple[Loosened, ...]


def _market(case: Case) -> str:
    return case.instrument.market_id or case.instrument.mint


def _instant(case: Case) -> tuple[str, str, str, datetime]:
    return case.agent_id, case.kind, _market(case), as_utc(case.decided_at)


def _settled(store: Store, case: Case) -> Outcome | None:
    if isinstance(case.outcome, Outcome) and case.outcome.status == "settled":
        return case.outcome
    latest = store.latest_outcome(case.id)
    if latest is None or latest.status != "settled":
        return None
    return latest


def _took_a_loss(case: Case, outcome: Outcome | None) -> bool:
    if outcome is None:
        return False
    if outcome.label in LOSS_LABELS:
        return True
    return (case.action, outcome.label) in BET_LOSSES


def _take_pct(outcome: Outcome | None) -> float | None:
    if outcome is None:
        return None
    if outcome.attribution is not None and outcome.attribution.decision_return_pct is not None:
        return outcome.attribution.decision_return_pct
    return outcome.pnl_pct


def _excess_pct(outcome: Outcome | None) -> float | None:
    if outcome is None or outcome.attribution is None:
        return None
    return outcome.attribution.excess_return_pct


def _derived(store: Store, case: Case) -> tuple[str, tuple[str, ...]] | None:
    """The refusal the deciding layers re-derive for this case, when the checkback service names one."""
    refusal_at = getattr(checkback, "refusal_at", None)
    if refusal_at is None:
        return None
    refusal = refusal_at(store, case)
    if refusal is None:
        return None
    refuser = getattr(refusal, "refused_by", None)
    if not refuser:
        return None
    return str(refuser), tuple(getattr(refusal, "evidence", None) or ())


def _blame(store: Store, skip_case: Case) -> tuple[str | None, tuple[str, ...], str | None]:
    outcome = _settled(store, skip_case)
    attribution = outcome.attribution if outcome is not None else None
    stored = getattr(attribution, "refused_by", None)
    if stored:
        return str(stored), tuple(getattr(attribution, "refusal_evidence", None) or ()), None
    derived = _derived(store, skip_case)
    if derived is not None:
        return derived[0], derived[1], None
    return None, (), LIVE_REASON


def live_scan(store: Store, *, now: datetime, where: str | None = None) -> Scan:
    """Pair the arms on one instant of one market and keep the instants where Prior skipped and the baseline lost."""
    grouped: dict[tuple[str, str, str, datetime], dict[str, Case]] = {}
    for case in store.cases(now):
        if case.arm in ARMS:
            grouped.setdefault(_instant(case), {})[case.arm] = case
    moments: list[Moment] = []
    skips = takes = unnamed = 0
    reason: str | None = None
    for arms in grouped.values():
        skip_case = arms.get(TREATMENT)
        take_case = arms.get(BASELINE)
        if skip_case is None or take_case is None or skip_case.action != SKIP:
            continue
        skips += 1
        if take_case.action not in TAKES:
            continue
        takes += 1
        outcome = _settled(store, take_case)
        if not _took_a_loss(take_case, outcome):
            continue
        refuser, evidence, why = _blame(store, skip_case)
        if refuser is None:
            unnamed += 1
            reason = why
        moments.append(
            Moment(
                source="live",
                agent_id=skip_case.agent_id,
                kind=skip_case.kind,
                symbol=skip_case.instrument.symbol,
                market=_market(skip_case),
                decided_at=as_utc(skip_case.decided_at),
                skip_case_id=skip_case.id,
                take_case_id=take_case.id,
                take_action=take_case.action,
                label=outcome.label if outcome is not None else "open",
                take_pct=_take_pct(outcome),
                excess_pct=_excess_pct(outcome),
                refuser=refuser,
                evidence=evidence,
            )
        )
    return Scan(
        source="live",
        where=where or str(store.path),
        skips=skips,
        takes=takes,
        losses=len(moments),
        moments=_worst_first(moments),
        unnamed=unnamed,
        reason=reason,
    )


def _worst_first(moments: list[Moment]) -> tuple[Moment, ...]:
    return tuple(sorted(moments, key=lambda item: (item.take_pct is None, item.take_pct or 0.0)))


def _change_blame(change: dict[str, Any]) -> tuple[str | None, tuple[str, ...]]:
    """The refusal a re-rendered report carries per skipped case, flat or under its attribution."""
    named = change.get("refused_by")
    evidence = change.get("refusal_evidence") or change.get("evidence")
    attribution = change.get("attribution")
    if isinstance(attribution, dict):
        named = named or attribution.get("refused_by")
        evidence = evidence or attribution.get("refusal_evidence")
    if not named:
        return None, ()
    return str(named), tuple(str(item) for item in (evidence or ()))


def _arm_skips(agent: dict[str, Any], arm: str) -> int | None:
    for item in agent.get("arms") or []:
        if item.get("name") == arm:
            return int(item.get("skip_count") or 0)
    return None


def replay_scan(store: Store, report: dict[str, Any], *, where: str) -> Scan:
    """Read the shipped eval's changes as skips only when the set-level skip counts reconcile."""
    moments: list[Moment] = []
    skips = takes = unnamed = 0
    notes: list[str] = []
    for agent in report.get("agents") or []:
        agent_id = str(agent.get("agent_id"))
        treatment = _arm_skips(agent, TREATMENT)
        baseline = _arm_skips(agent, BASELINE)
        if treatment is None or baseline is None:
            notes.append(f"{agent_id}: no {TREATMENT} and {BASELINE} pair")
            continue
        extra = treatment - baseline
        changes = agent.get("changes") or []
        if not changes and extra <= 0:
            continue
        if extra <= 0 or extra != len(changes):
            notes.append(
                f"{agent_id}: {len(changes)} changes against a skip gap of {extra}, so its changes are not all skips"
            )
            continue
        skips += extra
        takes += extra
        for change in changes:
            case = store.decision_record(str(change["case_id"]))
            if case.action not in TAKES:
                notes.append(f"{case.id}: the take is {case.action}")
                continue
            outcome = _settled(store, case)
            if not _took_a_loss(case, outcome):
                continue
            refuser, evidence = _change_blame(change)
            if refuser is None:
                unnamed += 1
            moments.append(
                Moment(
                    source="replay",
                    agent_id=case.agent_id,
                    kind=case.kind,
                    symbol=case.instrument.symbol,
                    market=_market(case),
                    decided_at=as_utc(case.decided_at),
                    skip_case_id=None,
                    take_case_id=case.id,
                    take_action=case.action,
                    label=outcome.label if outcome is not None else "open",
                    take_pct=_take_pct(outcome),
                    excess_pct=_excess_pct(outcome),
                    refuser=refuser,
                    evidence=evidence,
                )
            )
    return Scan(
        source="replay",
        where=where,
        skips=skips,
        takes=takes,
        losses=len(moments),
        moments=_worst_first(moments),
        unnamed=unnamed,
        reason=REPLAY_REASON if unnamed else None,
        note="; ".join(notes) or None,
    )


def _missed(store: Store, case_id: str) -> Missed | None:
    try:
        case = store.decision_record(case_id)
    except PriorError:
        return None
    outcome = _settled(store, case)
    return Missed(
        case_id=case.id,
        symbol=case.instrument.symbol,
        market=_market(case),
        decided_at=as_utc(case.decided_at),
        label=outcome.label if outcome is not None else "open",
        settled_pct=_take_pct(outcome),
    )


def loosened(store: Store, *, now: datetime) -> tuple[Loosened, ...]:
    """Every skip rule this store loosened, with the cases that made it too cautious."""
    found: list[Loosened] = []
    for rule in sorted(store.rule_versions(now), key=lambda item: (item.valid_from, item.id)):
        if not rule.handle.endswith(LOOSE_SUFFIX):
            continue
        parent = rule.handle[: -len(LOOSE_SUFFIX)]
        misses = tuple(
            missed for missed in (_missed(store, case_id) for case_id in rule.evidence) if missed
        )
        found.append(
            Loosened(
                handle=rule.handle,
                refuser=f"rule:{parent}",
                rule_id=rule.id,
                agent_id=rule.agent_id,
                valid_from=as_utc(rule.valid_from),
                condition=dict(rule.condition),
                effect=rule.effect.model_dump(mode="json"),
                evidence=tuple(rule.evidence),
                misses=misses,
            )
        )
    return tuple(found)


def _replay_store(path: Path, *, dataset: Path) -> Path:
    if path.exists():
        return path
    from evals.replay import build
    from evals.set import load

    path.parent.mkdir(parents=True, exist_ok=True)
    return build(load(dataset).items, path, force=True)


def collect(
    *,
    stores: Sequence[Path],
    now: datetime,
    report_path: Path | None = None,
    replay_store: Path | None = None,
    dataset: Path = DEFAULT_DATASET,
) -> Findings:
    live = tuple(live_scan(Store(path), now=now, where=str(path)) for path in stores)
    replay: tuple[Scan, ...] = ()
    if report_path is not None and report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        scratch = Path(replay_store) if replay_store else Path(tempfile.mkdtemp(prefix="prior-moments-")) / "replay.db"
        resolved = _replay_store(scratch, dataset=dataset)
        stamp = report.get("built_at") or "undated"
        replay = (replay_scan(Store(resolved), report, where=f"{report_path} built {stamp}, on {resolved}"),)
    rules = tuple(item for store in stores for item in loosened(Store(store), now=now))
    return Findings(as_of=as_utc(now), live=live, replay=replay, loosened=rules)


def _moment_row(moment: Moment) -> dict[str, Any]:
    return {
        "source": moment.source,
        "agent_id": moment.agent_id,
        "kind": moment.kind,
        "symbol": moment.symbol,
        "market": moment.market,
        "decided_at": format_utc(moment.decided_at),
        "skip_case_id": moment.skip_case_id,
        "take_case_id": moment.take_case_id,
        "take_action": moment.take_action,
        "label": moment.label,
        "take_pct": moment.take_pct,
        "excess_pct": moment.excess_pct,
        "refuser": moment.refuser or UNNAMED,
        "evidence": list(moment.evidence),
    }


def as_dict(findings: Findings) -> dict[str, Any]:
    def scan(item: Scan) -> dict[str, Any]:
        return {
            "source": item.source,
            "where": item.where,
            "skips": item.skips,
            "takes": item.takes,
            "losses": item.losses,
            "unnamed": item.unnamed,
            "reason": item.reason,
            "note": item.note,
            "moments": [_moment_row(moment) for moment in item.moments],
        }

    return {
        "as_of": format_utc(findings.as_of),
        "attribution": ATTRIBUTION,
        "live": [scan(item) for item in findings.live],
        "replay": [scan(item) for item in findings.replay],
        "loosened": [
            {
                "handle": rule.handle,
                "refuser": rule.refuser,
                "rule_id": rule.rule_id,
                "agent_id": rule.agent_id,
                "valid_from": format_utc(rule.valid_from),
                "condition": rule.condition,
                "effect": rule.effect,
                "evidence": list(rule.evidence),
                "misses": [
                    {
                        "case_id": missed.case_id,
                        "symbol": missed.symbol,
                        "market": missed.market,
                        "decided_at": format_utc(missed.decided_at),
                        "label": missed.label,
                        "settled_pct": missed.settled_pct,
                    }
                    for missed in rule.misses
                ],
            }
            for rule in findings.loosened
        ],
    }


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _scan_lines(scan: Scan, limit: int) -> list[str]:
    lines = [
        f"Prior skip, baseline take, settled loss — {scan.source} {scan.where}",
        "\t".join(
            ("agent", "symbol", "market", "decided_at", "refuser", "take", "settled", "loss %", "excess %", "evidence", "cases")
        ),
    ]
    for moment in scan.moments[:limit]:
        lines.append(
            "\t".join(
                (
                    moment.agent_id,
                    moment.symbol,
                    moment.market,
                    format_utc(moment.decided_at),
                    moment.refuser or UNNAMED,
                    moment.take_action,
                    moment.label,
                    _pct(moment.take_pct),
                    _pct(moment.excess_pct),
                    ",".join(moment.evidence) or "-",
                    "/".join((moment.skip_case_id or "-", moment.take_case_id)),
                )
            )
        )
    if len(scan.moments) > limit:
        lines.append(f"... {len(scan.moments) - limit} more, pass --limit {len(scan.moments)} or --json")
    lines.append(
        f"{scan.losses} of {scan.takes} baseline takes settled a loss, across {scan.skips} Prior skips; "
        f"{scan.skips - scan.takes} of those instants the baseline skipped too"
    )
    if scan.unnamed:
        lines.append(f"{scan.unnamed} of those rows are {UNNAMED}: {scan.reason}")
    if scan.note:
        lines.append(f"note: {scan.note}")
    return lines


def render(findings: Findings, *, limit: int = 10) -> str:
    lines = [f"read at {format_utc(findings.as_of)}", f"attribution\t{ATTRIBUTION}"]
    for scan in (*findings.live, *findings.replay):
        lines.extend(("", *_scan_lines(scan, limit)))
    lines.extend(("", "Skip rules since loosened"))
    if not findings.loosened:
        lines.append("none: no store here holds a rule version whose handle ends -loose, so no skip has been loosened yet")
    for rule in findings.loosened:
        lines.append(
            "\t".join(
                (
                    rule.refuser,
                    rule.handle,
                    rule.agent_id,
                    format_utc(rule.valid_from),
                    json.dumps(rule.effect, sort_keys=True),
                    ",".join(rule.evidence) or "-",
                )
            )
        )
        for missed in rule.misses:
            lines.append(
                "\t".join(
                    (
                        rule.refuser,
                        missed.symbol,
                        missed.market,
                        format_utc(missed.decided_at),
                        missed.label,
                        _pct(missed.settled_pct),
                        missed.case_id,
                    )
                )
            )
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="find_moments",
        description="List the cases where Prior skipped, the baseline took the trade, and it settled a loss.",
    )
    parser.add_argument(
        "--store",
        action="append",
        metavar="PATH",
        help=f"live store to read (default: ${DB_ENV}, else {DEFAULT_DB}); repeatable",
    )
    parser.add_argument("--report", default=str(DEFAULT_REPORT), help="shipped eval report for the replay half")
    parser.add_argument("--replay-store", metavar="PATH", help="replay store to read as-is or build (default: a fresh temporary one)")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="replay set the report was built from")
    parser.add_argument("--no-replay", action="store_true", help="skip the replay half")
    parser.add_argument("--now", help="read instant, ISO-8601 UTC (default: now)")
    parser.add_argument("--limit", type=int, default=10, help="rows to print per section before --json (default: 10)")
    parser.add_argument("--json", action="store_true", help="print every moment as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    now = parse_utc(args.now) if args.now else datetime.now(timezone.utc)
    stores = [Path(item) for item in (args.store or [os.environ.get(DB_ENV) or str(DEFAULT_DB)])]
    for path in stores:
        if not path.exists():
            raise SystemExit(f"no store at {path}; the demo loop has not written one yet")
    findings = collect(
        stores=stores,
        now=now,
        report_path=None if args.no_replay else Path(args.report),
        replay_store=Path(args.replay_store) if args.replay_store else None,
        dataset=Path(args.dataset),
    )
    if args.json:
        print(json.dumps(as_dict(findings), indent=2))
    else:
        print(render(findings, limit=args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
