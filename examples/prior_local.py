"""Record a case, recall it, then fail replay by seeding a future rule.

Synthetic fixture. Prior advises. It does not place a trade.
"""

from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory

from prior import Prior
from prior.core.models import (
    Case,
    Instrument,
    Recalled,
    RetrievedItem,
    RuleEffect,
    RuleVersion,
    Snapshot,
)

WHEN = datetime(2026, 11, 12, 15, 0, tzinfo=timezone.utc)
AGENT = "ag_fixture"


def main() -> None:
    with TemporaryDirectory() as directory:
        prior = Prior.local(f"{directory}/prior.db")
        evidence = _case("case_evidence", WHEN - timedelta(days=1))
        prior.record(evidence)
        recorded = prior.record(_case("case_decision", WHEN, recalled=_claim()))
        recalled = prior.recall(recorded.snapshot, recorded.decided_at, agent_id=AGENT)
        prior.record_rule(_future_rule())
        audit = prior.replay(recorded.id)
        prior.close()
    if recalled.decision_hint not in ("skip", "proceed"):
        raise SystemExit("recall did not return a hint")
    if audit.passed or not any("rv_late" in item and "known_at after cutoff" in item for item in audit.violations):
        raise SystemExit("seeded future rule did not fail the audit")
    print(recalled.model_dump_json())
    print(audit.model_dump_json())


def _case(case_id: str, when: datetime, recalled: Recalled | None = None) -> Case:
    return Case(
        id=case_id,
        agent_id=AGENT,
        action="buy",
        instrument=Instrument(mint="fixture-mint", symbol="FIXTURE", venue="fixture"),
        decided_at=when,
        snapshot=Snapshot(seen_at=when - timedelta(seconds=1), facts={"top10_holders_pct": 71}),
        recorded_at=when + timedelta(seconds=1),
        known_at=when,
        synthetic=True,
        recalled=recalled,
        reasoning="Synthetic fixture. Not a real token.",
    )


def _claim() -> Recalled:
    return Recalled(
        trace_id="tr_fixture",
        cutoff=WHEN,
        retrieved=(
            RetrievedItem(type="rule", id="rv_late", known_at=WHEN, matched=True, score=None),
        ),
        max_known_at=WHEN,
    )


def _future_rule() -> RuleVersion:
    return RuleVersion(
        id="rv_late",
        rule_id="rv_late",
        handle="R-late",
        agent_id=AGENT,
        condition={"all": [{"fact": "top10_holders_pct", "op": ">", "value": 60}]},
        effect=RuleEffect(type="skip"),
        text="Synthetic skip rule.",
        version=1,
        evidence=("case_evidence",),
        valid_from=WHEN + timedelta(days=9),
        known_at=WHEN + timedelta(days=9),
        synthetic=True,
    )


if __name__ == "__main__":
    main()
