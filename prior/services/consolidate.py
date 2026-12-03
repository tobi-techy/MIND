"""Propose rule versions from settled cases. Promotion is a separate write."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from prior.core.models import Case, RuleEffect, RuleVersion
from prior.core.time import as_utc
from prior.store.ports import CaseStore

MIN_EVIDENCE = 8


@dataclass(frozen=True)
class ConsolidationResult:
    considered: tuple[Case, ...]
    proposed: tuple[RuleVersion, ...]
    known_at: datetime


def consolidate(store: CaseStore, *, now: datetime, agent_id: str, min_evidence: int = MIN_EVIDENCE) -> ConsolidationResult:
    clock = as_utc(now)
    considered = tuple(
        case
        for case in store.cases(clock)
        if case.agent_id == agent_id
        and case.outcome is not None
        and getattr(case.outcome, "status", None) == "settled"
        and getattr(case.outcome, "attribution", None) is not None
    )
    losses = [
        case
        for case in considered
        if case.outcome is not None
        and getattr(case.outcome, "label", None) == "loss"
        and _excess(case) is not None
        and _excess(case) < 0
    ]
    proposed: list[RuleVersion] = []
    if len(losses) >= min_evidence:
        evidence = tuple(case.id for case in losses)
        version = RuleVersion(
            id=f"rv_proposed_{clock.strftime('%Y%m%dT%H%M%S')}",
            rule_id="rule_excess_loss",
            handle="R-excess-loss",
            agent_id=agent_id,
            condition={"all": [{"fact": "price_usd", "op": ">", "value": 0}]},
            effect=RuleEffect(type="skip"),
            text="Proposed from settled losses that underperformed the benchmark. Not promoted.",
            evidence=evidence,
            valid_from=clock,
            known_at=clock,
            status="proposed",
            inputs=evidence,
            synthetic=all(case.synthetic for case in losses),
        )
        store.record_rule(version)
        proposed.append(version)
    return ConsolidationResult(considered=considered, proposed=tuple(proposed), known_at=clock)


def _excess(case: Case) -> float | None:
    outcome = case.outcome
    attribution = getattr(outcome, "attribution", None)
    if attribution is None:
        return None
    return attribution.excess_return_pct
