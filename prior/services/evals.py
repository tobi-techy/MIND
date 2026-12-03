"""Walk-forward evaluation over a frozen case list.

One decision function, three arms. ``no_memory`` is that function with an empty
memory tuple, including the hard checklist. ``prior`` sees rule versions and
settled-case outcomes whose ``known_at`` is at or before the case ``decided_at``.
``shuffled`` sees those settled situations with a seeded derangement of outcomes.
It does not see rule versions: a version was fit on the real outcomes. A donor
outcome whose ``known_at`` is still in the future is withheld, not replaced with
the real one.

The report lists disagreements and the real outcome beside them. It has no
winner and no improvement flag. This module does not consolidate. A rule
version is visible only if the caller passed it and its ``known_at`` is at or
before the cutoff. Case memory changes the decision only when both sides share
``labels.pattern_key`` and the visible label is ``loss``, ``rug``, or
``dump_avoided``.

Import boundary: this module does not import ``prior.core``, ``prior.store``,
or ``tracemind``, and it does not open a database. Pass spec-shaped mappings
(case 2.3, outcome 2.4, rule version 2.5), or a pydantic model with
``model_dump()``. When the spine lands, keep passing that dump. Do not import
the store from here.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ARMS: tuple[str, ...] = ("no_memory", "prior", "shuffled")
THIN_LIQUIDITY_USD = 15_000
TOO_NEW_HOURS = 48
LOSS_LABELS = frozenset({"loss", "rug", "dump_avoided"})
_NOT_MEMORY_STATUS = frozenset({"open", "partially_settled", "superseded"})
_SCOPE_RANK = {"subject": 0, "agent": 1, "org_library": 2}
_HINTS = ("skip", "proceed", "size_x0.5", "max_leverage_3")

ArmName = Literal["no_memory", "prior", "shuffled"]
HintName = Literal["skip", "proceed", "size_x0.5", "max_leverage_3"]


def _ensure_utc(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("timestamp must be an ISO-8601 string") from exc
    else:
        raise ValueError("timestamp must be a timezone-aware datetime or an ISO-8601 string")
    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed.astimezone(timezone.utc)


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Instrument(SpecModel):
    chain: str | None = None
    mint: str | None = None
    symbol: str | None = None
    market_id: str | None = None
    venue: str | None = None


class Snapshot(SpecModel):
    seen_at: datetime | None = None
    facts: dict[str, Any] = Field(default_factory=dict)

    @field_validator("seen_at", mode="before")
    @classmethod
    def _seen_at(cls, value: Any) -> Any:
        return _ensure_utc(value)


class Outcome(SpecModel):
    case_id: str | None = None
    version: int | None = None
    settled_at: datetime | None = None
    label: str | None = None
    pnl_usd: float | None = None
    pnl_pct: float | None = None
    known_at: datetime | None = None
    status: Literal["open", "partially_settled", "settled", "superseded"] | None = None
    disputed: bool = False

    @field_validator("settled_at", "known_at", mode="before")
    @classmethod
    def _times(cls, value: Any) -> Any:
        return _ensure_utc(value)


class Case(SpecModel):
    id: str = Field(min_length=1)
    decided_at: datetime
    kind: Literal["spot", "prediction", "perp"] = "spot"
    action: str | None = None
    instrument: Instrument | None = None
    snapshot: Snapshot = Field(default_factory=Snapshot)
    outcome: Outcome | None = None
    subject_id: str | None = None
    labels: dict[str, Any] = Field(default_factory=dict)
    recorded_at: datetime | None = None

    @field_validator("decided_at", "recorded_at", mode="before")
    @classmethod
    def _times(cls, value: Any) -> Any:
        return _ensure_utc(value)


class Scope(SpecModel):
    level: Literal["subject", "agent", "org_library"] = "agent"
    subject_id: str | None = None


class Effect(SpecModel):
    type: Literal["skip", "size_multiplier", "max_leverage", "exit_at", "prefer"]
    value: float | int | str | None = None
    overrides: list[str] = Field(default_factory=list)


class RuleVersion(SpecModel):
    id: str = Field(min_length=1)
    kind: Literal["rule", "playbook"] = "rule"
    known_at: datetime
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    status: Literal["proposed", "current", "replaced", "revoked", "paused"] | None = None
    condition: dict[str, Any] | None = None
    effect: Effect | None = None
    evidence: list[str] = Field(default_factory=list)
    scope: Scope | None = None
    handle: str | None = None

    @field_validator("known_at", "valid_from", "valid_to", mode="before")
    @classmethod
    def _times(cls, value: Any) -> Any:
        return _ensure_utc(value)

    @field_validator("evidence")
    @classmethod
    def _evidence_ids(cls, value: list[str]) -> list[str]:
        if any(not isinstance(item, str) or not item for item in value):
            raise ValueError("evidence entries must be non-empty strings")
        return value


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DecisionContext(FrozenModel):
    case_id: str
    decided_at: datetime
    kind: Literal["spot", "prediction", "perp"]
    facts: dict[str, Any]
    instrument_mint: str | None = None
    subject_id: str | None = None
    pattern_key: str | None = None


class MemoryView(FrozenModel):
    id: str
    kind: Literal["rule", "playbook", "case"]
    known_at: datetime
    source_case_id: str | None = None
    outcome_case_id: str | None = None
    outcome_known_at: datetime | None = None
    label: str | None = None
    pnl_usd: float | None = None
    pattern_key: str | None = None
    instrument_mint: str | None = None
    condition: dict[str, Any] | None = None
    effect_type: Literal["skip", "size_multiplier", "max_leverage", "exit_at", "prefer"] | None = None
    effect_value: float | int | str | None = None
    overrides: tuple[str, ...] = ()
    scope_level: Literal["subject", "agent", "org_library"] | None = None
    subject_id: str | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    status: Literal["proposed", "current", "replaced", "revoked", "paused"] | None = None
    handle: str | None = None


class PolicyDecision(FrozenModel):
    action: Literal["skip", "proceed"]
    hint: HintName
    reason: str | None = None
    size_multiplier: float | None = None
    max_leverage: float | None = None
    exit_at: str | None = None
    memory_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _shape(self) -> PolicyDecision:
        if self.action == "skip":
            if self.hint != "skip":
                raise ValueError("skip action has hint skip")
            if not self.reason:
                raise ValueError("skip requires a reason")
            if self.size_multiplier is not None or self.max_leverage is not None or self.exit_at is not None:
                raise ValueError("skip does not carry size, leverage, or exit")
        elif self.reason is not None:
            raise ValueError("proceed has no reason")
        return self


class ShownMemory(FrozenModel):
    id: str
    kind: Literal["rule", "playbook", "case"]
    known_at: datetime
    source_case_id: str | None = None
    outcome_case_id: str | None = None
    outcome_known_at: datetime | None = None
    label: str | None = None


class ArmDecision(FrozenModel):
    arm: ArmName
    action: Literal["skip", "proceed"]
    hint: HintName
    reason: str | None
    memory_ids: tuple[str, ...]
    size_multiplier: float | None = None
    max_leverage: float | None = None
    exit_at: str | None = None


class ArmStep(FrozenModel):
    arm: ArmName
    decision: PolicyDecision
    shown: tuple[ShownMemory, ...]
    max_known_at: datetime | None


class Step(FrozenModel):
    case_id: str
    decided_at: datetime
    recorded_action: str | None
    outcome_label: str | None
    outcome_known_at: datetime | None
    arms: tuple[ArmStep, ...]


class Disagreement(FrozenModel):
    case_id: str
    decided_at: datetime
    recorded_action: str | None
    outcome_label: str | None
    outcome_known_at: datetime | None
    arms: tuple[ArmDecision, ...]


class EvalReport(FrozenModel):
    arms: tuple[ArmName, ...]
    seed: int
    steps: tuple[Step, ...]
    disagreements: tuple[Disagreement, ...]


DecisionFn = Callable[[DecisionContext, Sequence[MemoryView]], PolicyDecision]


def decide(context: DecisionContext, memory: Sequence[MemoryView]) -> PolicyDecision:
    """Deterministic policy. An empty memory tuple is the baseline, not a weaker one."""
    ordered = tuple(sorted(memory, key=lambda item: (item.known_at, item.id)))
    for item in ordered:
        if item.known_at > context.decided_at:
            raise ValueError(f"memory {item.id} known_at is after {context.case_id} decided_at")
        if item.outcome_known_at is not None and item.outcome_known_at > context.decided_at:
            raise ValueError(f"memory {item.id} outcome was not knowable at {context.case_id}")
    hard = _hard_reason(context.facts)
    if hard is not None:
        return PolicyDecision(action="skip", reason=hard, hint="skip")

    matched = [item for item in ordered if _rule_applies(item, context)]
    matched = _winning_scope(matched)
    pattern_hits = [item for item in ordered if _pattern_loss(item, context)]
    skip_rules = [item for item in matched if item.effect_type == "skip"]
    if skip_rules or pattern_hits:
        firing = skip_rules or pattern_hits
        return PolicyDecision(
            action="skip",
            reason=firing[0].id,
            hint="skip",
            memory_ids=tuple(item.id for item in skip_rules + pattern_hits),
        )

    soft = _soft_reasons(context.facts)
    covered = _covered_soft(matched, soft)
    remaining = [reason for reason in soft if reason not in covered]
    if remaining:
        return PolicyDecision(action="skip", reason=remaining[0], hint="skip")

    size, size_id = _tightest(matched, "size_multiplier")
    leverage, leverage_id = _tightest(matched, "max_leverage")
    exit_at, exit_id = _exit_at(matched)
    hint: HintName = "proceed"
    if size == 0.5:
        hint = "size_x0.5"
    elif leverage == 3:
        hint = "max_leverage_3"
    cited = tuple(
        item_id
        for item_id in (
            *_prefer_ids(matched, covered),
            size_id,
            leverage_id,
            exit_id,
        )
        if item_id is not None
    )
    return PolicyDecision(
        action="proceed",
        hint=hint,
        size_multiplier=size,
        max_leverage=leverage,
        exit_at=exit_at,
        memory_ids=cited,
    )


def walk_forward(
    cases: Sequence[Any],
    memory: Sequence[Any] | None = None,
    *,
    arms: Sequence[str] = ARMS,
    seed: int = 0,
    decision_fn: DecisionFn | None = None,
) -> EvalReport:
    """Replay ``cases`` in ``decided_at`` order. Arms differ only by the memory tuple."""
    chosen = _arms(arms)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise TypeError("seed must be an int")
    parsed = _parse_cases(cases)
    rules = _parse_rules(memory or ())
    usable = {case.id: _usable_outcome(case) for case in parsed}
    by_id = {case.id: case for case in parsed}
    pairing = _derangement([case_id for case_id, outcome in usable.items() if outcome is not None], seed)
    policy = decide if decision_fn is None else decision_fn
    ordered = tuple(sorted(parsed, key=lambda case: (case.decided_at, case.id)))
    steps: list[Step] = []
    disagreements: list[Disagreement] = []
    for case in ordered:
        context = _context(case)
        arm_steps: list[ArmStep] = []
        for arm in chosen:
            shown = () if arm == "no_memory" else _visible(arm, case, ordered, usable, by_id, rules, pairing)
            _audit(arm, case, shown)
            decision = _as_decision(policy(context, shown))
            known = [item.known_at for item in shown]
            arm_steps.append(
                ArmStep(
                    arm=arm,
                    decision=decision,
                    shown=_shown(shown),
                    max_known_at=max(known) if known else None,
                )
            )
        outcome = case.outcome
        step = Step(
            case_id=case.id,
            decided_at=case.decided_at,
            recorded_action=case.action,
            outcome_label=outcome.label if outcome is not None else None,
            outcome_known_at=outcome.known_at if outcome is not None else None,
            arms=tuple(arm_steps),
        )
        steps.append(step)
        if len({_signature(item.decision) for item in arm_steps}) > 1:
            disagreements.append(_disagreement(step))
    return EvalReport(arms=chosen, seed=seed, steps=tuple(steps), disagreements=tuple(disagreements))


def _arms(arms: Sequence[str]) -> tuple[ArmName, ...]:
    if not isinstance(arms, Sequence) or isinstance(arms, (str, bytes)):
        raise TypeError("arms must be a sequence of arm names")
    chosen = tuple(arms)
    if not chosen:
        raise ValueError("arms must name at least one of no_memory, prior, shuffled")
    if len(chosen) != len(set(chosen)):
        raise ValueError("arms must not repeat")
    unknown = [arm for arm in chosen if arm not in ARMS]
    if unknown:
        raise ValueError(f"unknown arm {unknown[0]}; expected no_memory, prior, or shuffled")
    return cast(tuple[ArmName, ...], chosen)


def _parse_cases(cases: Sequence[Any]) -> tuple[Case, ...]:
    if isinstance(cases, (str, bytes)) or not isinstance(cases, Sequence):
        raise TypeError("cases must be a sequence of spec-shaped cases")
    parsed = tuple(_parse_case(item) for item in cases)
    ids = [case.id for case in parsed]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case id")
    for case in parsed:
        _check_time_order(case)
        _usable_outcome(case)
    return parsed


def _parse_case(value: Any) -> Case:
    if isinstance(value, Case):
        return value
    try:
        data = _as_mapping(value)
    except TypeError as exc:
        raise TypeError("case must be a spec-shaped mapping or a pydantic model") from exc
    return Case.model_validate(data)


def _parse_rules(memory: Sequence[Any]) -> tuple[RuleVersion, ...]:
    if isinstance(memory, (str, bytes)) or not isinstance(memory, Sequence):
        raise TypeError("memory must be a sequence of rule versions")
    rules: list[RuleVersion] = []
    for item in memory:
        rules.extend(_expand_rule(item))
    ids = [rule.id for rule in rules]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate memory id")
    return tuple(rules)


def _expand_rule(value: Any) -> list[RuleVersion]:
    data = dict(_as_mapping(value))
    versions = data.get("versions")
    if isinstance(versions, list) and "known_at" not in data:
        expanded: list[RuleVersion] = []
        for version in versions:
            payload = dict(_as_mapping(version))
            payload.setdefault("kind", data.get("kind", "rule"))
            if "scope" not in payload and "scope" in data:
                payload["scope"] = data["scope"]
            if "handle" not in payload and "handle" in data:
                payload["handle"] = data["handle"]
            expanded.append(RuleVersion.model_validate(payload))
        return expanded
    return [RuleVersion.model_validate(data)]


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        dumped = dump()
        if isinstance(dumped, Mapping):
            return dumped
    raise TypeError("expected a spec-shaped mapping or a pydantic model")


def _check_time_order(case: Case) -> None:
    seen = case.snapshot.seen_at
    if seen is not None and seen > case.decided_at:
        raise ValueError(f"{case.id} snapshot.seen_at is after decided_at")
    if case.recorded_at is not None and case.recorded_at < case.decided_at:
        raise ValueError(f"{case.id} recorded_at is before decided_at")


def _usable_outcome(case: Case) -> Outcome | None:
    outcome = case.outcome
    if outcome is None:
        return None
    if outcome.disputed or outcome.status in _NOT_MEMORY_STATUS:
        if outcome.known_at is not None and outcome.known_at <= case.decided_at:
            raise ValueError(f"{case.id} outcome known_at is at or before decided_at")
        return None
    if outcome.label is None or outcome.known_at is None:
        raise ValueError(f"{case.id} settled outcome requires label and known_at")
    if outcome.known_at <= case.decided_at:
        raise ValueError(f"{case.id} outcome known_at is at or before decided_at")
    return outcome


def _context(case: Case) -> DecisionContext:
    label = case.labels.get("pattern_key")
    pattern = label if isinstance(label, str) and label else None
    mint = case.instrument.mint if case.instrument is not None else None
    return DecisionContext(
        case_id=case.id,
        decided_at=case.decided_at,
        kind=case.kind,
        facts=dict(case.snapshot.facts),
        instrument_mint=mint,
        subject_id=case.subject_id,
        pattern_key=pattern,
    )


def _derangement(case_ids: Sequence[str], seed: int) -> dict[str, str]:
    ordered = sorted(case_ids)
    if len(ordered) < 2:
        return {}
    shuffled = list(ordered)
    rng = random.Random(seed)
    for index in range(len(shuffled) - 1, 0, -1):
        swap = rng.randrange(index)
        shuffled[swap], shuffled[index] = shuffled[index], shuffled[swap]
    pairing = dict(zip(ordered, shuffled, strict=True))
    if any(source == donor for source, donor in pairing.items()):
        raise RuntimeError("shuffled pairing kept a real outcome")
    if set(pairing.values()) != set(ordered):
        raise RuntimeError("shuffled pairing was not a permutation")
    return pairing


def _visible(
    arm: ArmName,
    case: Case,
    cases: Sequence[Case],
    usable: Mapping[str, Outcome | None],
    by_id: Mapping[str, Case],
    rules: Sequence[RuleVersion],
    pairing: Mapping[str, str],
) -> tuple[MemoryView, ...]:
    items: list[MemoryView] = []
    if arm == "prior":
        items.extend(_visible_rules(case, rules, usable))
    items.extend(_visible_cases(arm, case, cases, usable, by_id, pairing))
    return tuple(sorted(items, key=lambda item: (item.known_at, item.id)))


def _visible_rules(
    case: Case,
    rules: Sequence[RuleVersion],
    usable: Mapping[str, Outcome | None],
) -> list[MemoryView]:
    visible: list[MemoryView] = []
    cutoff = case.decided_at
    for rule in rules:
        if _rule_hidden(rule, cutoff, usable, case):
            continue
        effect = rule.effect
        scope = rule.scope
        visible.append(
            MemoryView(
                id=rule.id,
                kind=rule.kind,
                known_at=rule.known_at,
                condition=dict(rule.condition) if rule.condition is not None else None,
                effect_type=effect.type if effect is not None else None,
                effect_value=effect.value if effect is not None else None,
                overrides=tuple(effect.overrides) if effect is not None else (),
                scope_level=scope.level if scope is not None else "agent",
                subject_id=scope.subject_id if scope is not None else None,
                valid_from=rule.valid_from,
                valid_to=rule.valid_to,
                status=rule.status,
                handle=rule.handle,
            )
        )
    return visible


def _rule_hidden(rule: RuleVersion, cutoff: datetime, usable: Mapping[str, Outcome | None], case: Case) -> bool:
    if rule.known_at > cutoff or rule.valid_from is None or rule.valid_from > cutoff:
        return True
    if rule.valid_to is not None and cutoff >= rule.valid_to:
        return True
    if rule.status not in (None, "current"):
        return True
    scope = rule.scope
    if scope is not None and scope.level == "subject" and scope.subject_id != case.subject_id:
        return True
    for evidence_id in rule.evidence:
        outcome = usable.get(evidence_id)
        if outcome is None or outcome.known_at is None or outcome.known_at > rule.known_at or outcome.known_at > cutoff:
            return True
    return False


def _visible_cases(
    arm: ArmName,
    case: Case,
    cases: Sequence[Case],
    usable: Mapping[str, Outcome | None],
    by_id: Mapping[str, Case],
    pairing: Mapping[str, str],
) -> list[MemoryView]:
    cutoff = case.decided_at
    mint = case.instrument.mint if case.instrument is not None else None
    visible: list[MemoryView] = []
    for source in cases:
        if source.id == case.id:
            continue
        source_outcome = usable.get(source.id)
        if source_outcome is None or source_outcome.known_at is None or source_outcome.known_at > cutoff:
            continue
        source_mint = source.instrument.mint if source.instrument is not None else None
        if mint and source_mint and mint == source_mint:
            continue
        if arm == "prior":
            visible.append(_case_memory(source, source_outcome, source_outcome, source_outcome.known_at))
            continue
        donor_id = pairing.get(source.id)
        if donor_id is None or donor_id == source.id or donor_id == case.id:
            continue
        donor = by_id.get(donor_id)
        donor_outcome = usable.get(donor_id) if donor is not None else None
        if donor is None or donor_outcome is None or donor_outcome.known_at is None or donor_outcome.known_at > cutoff:
            continue
        donor_mint = donor.instrument.mint if donor.instrument is not None else None
        if mint and donor_mint and mint == donor_mint:
            continue
        known_at = max(source_outcome.known_at, donor_outcome.known_at)
        visible.append(_case_memory(source, donor_outcome, donor_outcome, known_at, outcome_case_id=donor.id))
    return visible


def _case_memory(
    source: Case,
    displayed: Outcome,
    outcome_clock: Outcome,
    known_at: datetime,
    outcome_case_id: str | None = None,
) -> MemoryView:
    if displayed.known_at is None or outcome_clock.known_at is None:
        raise ValueError(f"{source.id} outcome is missing known_at")
    pattern = source.labels.get("pattern_key")
    mint = source.instrument.mint if source.instrument is not None else None
    return MemoryView(
        id=f"case:{source.id}" if outcome_case_id in (None, source.id) else f"case:{source.id}:outcome:{outcome_case_id}",
        kind="case",
        known_at=known_at,
        source_case_id=source.id,
        outcome_case_id=source.id if outcome_case_id is None else outcome_case_id,
        outcome_known_at=outcome_clock.known_at,
        label=displayed.label,
        pnl_usd=displayed.pnl_usd,
        pattern_key=pattern if isinstance(pattern, str) and pattern else None,
        instrument_mint=mint,
    )


def _shown(memory: Sequence[MemoryView]) -> tuple[ShownMemory, ...]:
    return tuple(
        ShownMemory(
            id=item.id,
            kind=item.kind,
            known_at=item.known_at,
            source_case_id=item.source_case_id,
            outcome_case_id=item.outcome_case_id,
            outcome_known_at=item.outcome_known_at,
            label=item.label,
        )
        for item in memory
    )


def _audit(arm: ArmName, case: Case, shown: Sequence[MemoryView]) -> None:
    if arm == "no_memory" and shown:
        raise RuntimeError("no_memory was given memory")
    for item in shown:
        if item.known_at > case.decided_at:
            raise RuntimeError(f"{arm} saw {item.id} after {case.id} decided_at")
        if item.outcome_known_at is not None and item.outcome_known_at > case.decided_at:
            raise RuntimeError(f"{arm} saw an outcome known after {case.id}")
        if item.source_case_id == case.id or item.outcome_case_id == case.id:
            raise RuntimeError(f"{arm} saw the case under decision")
        if arm == "shuffled" and item.kind != "case":
            raise RuntimeError("shuffled saw a rule version")
        if arm == "shuffled" and item.kind == "case" and item.outcome_case_id == item.source_case_id:
            raise RuntimeError("shuffled saw the real outcome")
        if arm == "prior" and item.kind == "case" and item.outcome_case_id != item.source_case_id:
            raise RuntimeError("prior relabeled a case")


def _signature(decision: PolicyDecision) -> tuple[Any, ...]:
    return (decision.action, decision.hint, decision.size_multiplier, decision.max_leverage, decision.exit_at)


def _disagreement(step: Step) -> Disagreement:
    return Disagreement(
        case_id=step.case_id,
        decided_at=step.decided_at,
        recorded_action=step.recorded_action,
        outcome_label=step.outcome_label,
        outcome_known_at=step.outcome_known_at,
        arms=tuple(
            ArmDecision(
                arm=item.arm,
                action=item.decision.action,
                hint=item.decision.hint,
                reason=item.decision.reason,
                memory_ids=item.decision.memory_ids,
                size_multiplier=item.decision.size_multiplier,
                max_leverage=item.decision.max_leverage,
                exit_at=item.decision.exit_at,
            )
            for item in step.arms
        ),
    )


def _as_decision(value: Any) -> PolicyDecision:
    if isinstance(value, PolicyDecision):
        return value
    return PolicyDecision.model_validate(value)


def _hard_reason(facts: Mapping[str, Any]) -> str | None:
    if facts.get("mint_authority_active") is True:
        return "mint_authority"
    if facts.get("freeze_authority_active") is True:
        return "freeze_authority"
    return None


def _soft_reasons(facts: Mapping[str, Any]) -> list[str]:
    reasons: list[str] = []
    liquidity = _number(facts, "liquidity_usd")
    if liquidity is not None and liquidity < THIN_LIQUIDITY_USD:
        reasons.append("thin_liquidity")
    age_hours = _number(facts, "token_age_hours")
    age_minutes = _number(facts, "pool_age_min")
    too_new = (age_hours is not None and age_hours < TOO_NEW_HOURS) or (
        age_minutes is not None and age_minutes < TOO_NEW_HOURS * 60
    )
    if too_new:
        reasons.append("too_new")
    return reasons


def _number(facts: Mapping[str, Any], name: str) -> float | None:
    if name not in facts:
        return None
    value = facts[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _rule_applies(item: MemoryView, context: DecisionContext) -> bool:
    if item.kind not in ("rule", "playbook") or item.effect_type is None:
        return False
    if item.known_at > context.decided_at:
        return False
    if item.valid_from is None or item.valid_from > context.decided_at:
        return False
    if item.valid_to is not None and context.decided_at >= item.valid_to:
        return False
    if item.status not in (None, "current"):
        return False
    if item.scope_level == "subject" and item.subject_id != context.subject_id:
        return False
    if not item.condition:
        return False
    return _condition_matches(item.condition, context.facts)


def _pattern_loss(item: MemoryView, context: DecisionContext) -> bool:
    if item.kind != "case" or not item.pattern_key or item.pattern_key != context.pattern_key:
        return False
    return item.label in LOSS_LABELS


def _winning_scope(items: Sequence[MemoryView]) -> list[MemoryView]:
    if not items:
        return []
    best = min(_SCOPE_RANK.get(item.scope_level or "agent", 1) for item in items)
    return [item for item in items if _SCOPE_RANK.get(item.scope_level or "agent", 1) == best]


def _covered_soft(items: Sequence[MemoryView], soft: Sequence[str]) -> set[str]:
    soft_set = set(soft)
    covered: set[str] = set()
    for item in items:
        if item.effect_type != "prefer":
            continue
        covered |= set(item.overrides) & soft_set
    return covered


def _prefer_ids(items: Sequence[MemoryView], covered: set[str]) -> tuple[str, ...]:
    if not covered:
        return ()
    return tuple(item.id for item in items if item.effect_type == "prefer" and set(item.overrides) & covered)


def _tightest(items: Sequence[MemoryView], effect_type: str) -> tuple[float | None, str | None]:
    scored: list[tuple[float, str]] = []
    for item in items:
        if item.effect_type != effect_type:
            continue
        value = item.effect_value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{item.id} {effect_type} requires a numeric value")
        scored.append((float(value), item.id))
    if not scored:
        return None, None
    value, item_id = min(scored)
    return value, item_id


def _exit_at(items: Sequence[MemoryView]) -> tuple[str | None, str | None]:
    chosen = [item for item in items if item.effect_type == "exit_at"]
    if not chosen:
        return None, None
    for item in chosen:
        if not isinstance(item.effect_value, str) or not item.effect_value:
            raise ValueError(f"{item.id} exit_at requires a value")
    best = min(chosen, key=lambda item: item.id)
    return str(best.effect_value), best.id


def _condition_matches(condition: Mapping[str, Any], facts: Mapping[str, Any]) -> bool:
    return _eval_node(condition, facts) is True


def _eval_node(node: Mapping[str, Any], facts: Mapping[str, Any]) -> bool | None:
    if not isinstance(node, Mapping):
        raise ValueError("condition node must be an object")
    keys = [key for key in ("fact", "all", "any", "not") if key in node]
    if len(keys) != 1:
        raise ValueError("condition node must contain one of fact, all, any, not")
    key = keys[0]
    if key == "fact":
        return _eval_comparison(node, facts)
    if key == "not":
        child = node["not"]
        if not isinstance(child, Mapping):
            raise ValueError("condition not must wrap an object")
        result = _eval_node(child, facts)
        if result is None:
            return None
        return not result
    children = node[key]
    if not isinstance(children, list) or not children:
        return False
    if key == "all":
        for child in children:
            if not isinstance(child, Mapping):
                raise ValueError("condition all must contain objects")
            result = _eval_node(child, facts)
            if result is None:
                return None
            if not result:
                return False
        return True
    missing = False
    for child in children:
        if not isinstance(child, Mapping):
            raise ValueError("condition any must contain objects")
        result = _eval_node(child, facts)
        if result is True:
            return True
        if result is None:
            missing = True
    return None if missing else False


def _eval_comparison(node: Mapping[str, Any], facts: Mapping[str, Any]) -> bool | None:
    fact = node.get("fact")
    op = node.get("op")
    if not isinstance(fact, str) or not fact or not isinstance(op, str):
        raise ValueError("comparison requires fact and op")
    if fact not in facts:
        return None
    left = facts[fact]
    right = node.get("value")
    if op in (">", ">=", "<", "<=") and (isinstance(left, bool) or isinstance(right, bool)):
        return False
    try:
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if op == ">":
            return left > right
        if op == ">=":
            return left >= right
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == "in":
            if not isinstance(right, (list, tuple)):
                raise ValueError("in expects a list value")
            return left in right
    except TypeError:
        return False
    raise ValueError(f"unknown condition op: {op}")
