"""Synthetic Prior fixtures. Not market data."""

from datetime import datetime, timedelta, timezone

from prior.core.models import Case, Instrument, Outcome, Recalled, RetrievedItem, RuleEffect, RuleVersion, Snapshot, Subject

AGENT = "ag_fixture"
MINT = "fixture-mint"
SYMBOL = "FIXTURE"


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)


def case(
    case_id: str,
    when: datetime,
    *,
    facts: dict | None = None,
    recalled: Recalled | None = None,
    action: str = "buy",
    subject_id: str | None = None,
) -> Case:
    return Case(
        id=case_id,
        agent_id=AGENT,
        subject_id=subject_id,
        kind="spot",
        action=action,
        instrument=Instrument(mint=MINT, symbol=SYMBOL, venue="fixture"),
        decided_at=when,
        snapshot=Snapshot(seen_at=when - timedelta(seconds=1), facts=facts or {}),
        recorded_at=when + timedelta(seconds=1),
        known_at=when,
        synthetic=True,
        recalled=recalled,
        reasoning="Synthetic fixture. Not a real token.",
    )


def outcome(case_id: str, when: datetime, *, label: str = "loss", version: int = 1) -> Outcome:
    return Outcome(
        case_id=case_id,
        version=version,
        settled_at=when,
        settled_by="manual",
        label=label,
        known_at=when,
        synthetic=True,
        inputs=(case_id,),
    )


def rule(
    rule_id: str,
    when: datetime,
    evidence: tuple[str, ...],
    *,
    valid_to: datetime | None = None,
    subject_id: str | None = None,
    effect: str = "skip",
    fact: str = "top10_holders_pct",
    op: str = ">",
    value: float = 60,
    handle: str = "R-1",
) -> RuleVersion:
    return RuleVersion(
        id=rule_id,
        rule_id=rule_id,
        handle=handle,
        agent_id=AGENT,
        subject_id=subject_id,
        condition={"all": [{"fact": fact, "op": op, "value": value}]},
        effect=RuleEffect(type=effect),
        text="Synthetic skip rule.",
        evidence=evidence,
        valid_from=when,
        valid_to=valid_to,
        known_at=when,
        synthetic=True,
    )


def claimed(rule_id: str, when: datetime) -> Recalled:
    return Recalled(
        trace_id="tr_fixture",
        cutoff=when,
        retrieved=(
            RetrievedItem(type="rule", id=rule_id, known_at=when, matched=True, score=None),
        ),
        max_known_at=when,
    )


def subject(subject_id: str, when: datetime) -> Subject:
    return Subject(
        id=subject_id,
        external_id="fixture-user",
        agent_id=AGENT,
        known_at=when,
        created_at=when,
        synthetic=True,
    )
