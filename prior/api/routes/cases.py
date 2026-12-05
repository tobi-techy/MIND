"""Cases: record, list, detail, lineage, replay."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Mapping

from fastapi.responses import JSONResponse

from prior import Prior
from prior.core.errors import PriorError
from prior.core.models import Case, Instrument, OutcomePending, Size, Snapshot
from prior.core.time import as_utc
from prior.replay import replay
from prior.sdk.models import new_id
from prior.sdk.time import parse_cutoff
from prior.services.audit import audit_case

from prior.api.routes.common import (
    Context,
    as_of,
    case_out,
    case_summary,
    keyset_page,
    limit,
    page,
    sse_response,
    step,
    wants_stream,
)


SORTS: dict[str, tuple[str, bool]] = {
    "decided_at_desc": ("decided_at", True),
    "decided_at_asc": ("decided_at", False),
    "pnl_desc": ("pnl", True),
    "pnl_asc": ("pnl", False),
    "excess_desc": ("excess", True),
    "excess_asc": ("excess", False),
}

SEARCH_LIMIT = 100


def list_cases(ctx: Context) -> JSONResponse:
    cutoff = as_of(ctx.query)
    query = ctx.query
    if query.get("decision") and not query.get("action"):
        query = dict(query)
        query["action"] = query["decision"]
    sort = query.get("sort") or "decided_at_desc"
    if sort not in SORTS:
        raise PriorError(
            "invalid_request",
            f"sort must be one of {', '.join(SORTS)}",
            field="sort",
        )
    fields = query.get("fields")
    if fields not in (None, "summary"):
        raise PriorError("invalid_request", "fields must be summary", field="fields")
    needle = _needle(query.get("q"))
    matched = [
        found
        for found in ctx.store.cases(cutoff)
        if found.agent_id == ctx.agent_id
        and _case_matches(found, query)
        and (needle is None or needle in _haystack(found))
    ]
    field, descending = SORTS[sort]
    ordered = _ordered(matched, field, descending)
    return keyset_page(
        ordered,
        limit(query),
        query.get("cursor"),
        sort_value=lambda found: _sort_value(found, field),
        id_of=lambda found: found.id,
        render=case_summary if fields == "summary" else case_out,
        descending=descending,
        total=len(ordered),
    )


def _needle(query: str | None) -> str | None:
    if query is None:
        return None
    text = query.strip()
    if not text:
        return None
    if len(text) > SEARCH_LIMIT:
        raise PriorError("invalid_request", f"q must be at most {SEARCH_LIMIT} characters", field="q")
    return text.lower().lstrip("$")


def _haystack(case: Case) -> str:
    return " ".join(
        (
            case.id,
            case.instrument.symbol,
            case.instrument.mint,
            case.subject_id or "",
            case.reasoning or "",
        )
    ).lower()


def _ordered(cases: list[Case], field: str, descending: bool) -> list[Case]:
    """Sort by value, then break ties on id ascending, nulls last in either direction."""
    present = [found for found in cases if _sort_value(found, field) is not None]
    missing = [found for found in cases if _sort_value(found, field) is None]
    present.sort(key=lambda found: found.id)
    present.sort(key=lambda found: _sort_value(found, field), reverse=descending)
    missing.sort(key=lambda found: found.id)
    return present + missing


def _sort_value(case: Case, field: str) -> float | None:
    if field == "decided_at":
        return as_utc(case.decided_at).timestamp()
    outcome = case.outcome
    if outcome is None or isinstance(outcome, OutcomePending):
        return None
    if field == "excess":
        attribution = outcome.attribution
        return None if attribution is None else attribution.excess_return_pct
    return _pnl(case)


def _pnl(case: Case) -> float | None:
    outcome = case.outcome
    if outcome is None or isinstance(outcome, OutcomePending):
        return None
    if outcome.pnl_usd is not None:
        return outcome.pnl_usd
    if outcome.pnl_pct is not None and case.size is not None:
        return outcome.pnl_pct * case.size.quote_amount / 100
    if outcome.label in {"dump_avoided", "runner_missed"}:
        return outcome.counterfactual_pnl_usd
    return None


def get_case(ctx: Context, case_id: str) -> JSONResponse:
    cutoff = as_of(ctx.query)
    for case in ctx.store.cases(cutoff):
        if case.id == case_id and case.agent_id == ctx.agent_id:
            return JSONResponse(case_out(case))
    raise PriorError("not_found", f"no case {case_id}")


def get_lineage(ctx: Context, case_id: str) -> JSONResponse:
    cutoff = as_of(ctx.query)
    if not any(case.id == case_id and case.agent_id == ctx.agent_id for case in ctx.store.cases(cutoff)):
        raise PriorError("not_found", f"no case {case_id}")
    audit = replay(ctx.store, case_id)
    items = [obj.model_dump(mode="json") for obj in audit.objects if obj.known_at <= cutoff]
    return page(items, 50, None)


def record_case(ctx: Context) -> JSONResponse:
    body = ctx.body
    if body.get("agent_id") and body["agent_id"] != ctx.agent_id:
        raise PriorError("forbidden_scope", "agent_id does not match the key", "agent_id")
    if "synthetic" not in body:
        raise PriorError("invalid_request", "synthetic is required", "synthetic")
    instrument = body.get("instrument")
    if not isinstance(instrument, dict) or not instrument.get("mint") or not instrument.get("symbol"):
        raise PriorError("invalid_request", "instrument.mint and instrument.symbol are required", "instrument")
    snapshot = body.get("snapshot")
    if not isinstance(snapshot, dict):
        raise PriorError("invalid_request", "snapshot is required", "snapshot")
    try:
        case = Case(
            id=str(body.get("id") or new_id("case")),
            agent_id=ctx.agent_id,
            subject_id=body.get("subject_id"),
            env=ctx.key.env,
            kind=body.get("kind") or "spot",
            action=body["action"],
            instrument=Instrument.model_validate({k: v for k, v in instrument.items() if v is not None}),
            decided_at=parse_cutoff(body["decided_at"]),
            snapshot=Snapshot.model_validate(snapshot),
            reasoning=body.get("reasoning"),
            recorded_at=parse_cutoff(body["recorded_at"]),
            known_at=parse_cutoff(body["known_at"]) if body.get("known_at") else parse_cutoff(body["decided_at"]),
            synthetic=bool(body["synthetic"]),
            size=Size.model_validate(body["size"]) if isinstance(body.get("size"), dict) else None,
        )
        stored = Prior(ctx.store).record(case)
    except PriorError:
        raise
    except (KeyError, ValueError, TypeError) as exc:
        raise PriorError("invalid_request", str(exc)) from exc
    audit_case(ctx.store, stored.id)
    return JSONResponse(case_out(stored), status_code=201)


def replay_case(ctx: Context, case_id: str) -> JSONResponse:
    record = ctx.store.decision_record(case_id)
    if record.agent_id != ctx.agent_id:
        raise PriorError("not_found", f"no case {case_id}")
    if wants_stream(ctx.query):
        return _replay_stream(ctx, case_id)
    audit = audit_case(ctx.store, case_id)
    dumped = audit.model_dump(mode="json")
    dumped["violations"] = [{"detail": item} for item in dumped.get("violations", [])]
    dumped["trace_id"] = f"tr_replay_{case_id}"
    return JSONResponse(dumped)


def _replay_stream(ctx: Context, case_id: str) -> Any:
    events: list[dict[str, Any]] = []
    origin = ctx.started

    events.append(step("auth", "ok", (time.perf_counter() - origin) * 1000, "key authenticated"))

    started = time.perf_counter()
    cutoff = as_utc(ctx.store.decision_record(case_id).decided_at)
    events.append(step("resolve_as_of", "ok", (time.perf_counter() - started) * 1000, cutoff.isoformat()))

    started = time.perf_counter()
    visible = ctx.store.visible_at(cutoff)
    events.append(step("load_rules", "ok", (time.perf_counter() - started) * 1000, f"{len(visible.rule_versions)} rule versions"))

    started = time.perf_counter()
    matched = sum(1 for rule in visible.rule_versions if rule.status == "current")
    events.append(step("match_facts", "ok", (time.perf_counter() - started) * 1000, f"{matched} current rules"))

    started = time.perf_counter()
    audit = audit_case(ctx.store, case_id)
    events.append(
        step(
            "apply_rules",
            "ok",
            (time.perf_counter() - started) * 1000,
            "replay passed" if audit.passed else f"{len(audit.violations)} violations",
        )
    )

    started = time.perf_counter()
    trace_id = f"tr_replay_{case_id}"
    events.append(step("build_trace", "ok", (time.perf_counter() - started) * 1000, trace_id))

    events.append(step("return", "ok", (time.perf_counter() - origin) * 1000, f"{audit.objects_touched} objects"))
    return sse_response(events, headers={"X-Prior-Trace-Id": trace_id})


def _case_matches(case: Case, query: Mapping[str, str]) -> bool:
    checks = {
        "kind": case.kind,
        "action": case.action,
        "symbol": case.instrument.symbol,
        "mint": case.instrument.mint,
        "subject": case.subject_id,
    }
    for name, value in checks.items():
        if query.get(name) and query.get(name) != value:
            return False
    label = None if case.outcome is None or case.outcome.status == "pending" else case.outcome.label
    if query.get("outcome") and query.get("outcome") != label:
        return False
    if query.get("label") and query.get("label") != label:
        return False
    if query.get("from") and case.decided_at < parse_cutoff(query.get("from")):
        return False
    if query.get("to") and case.decided_at > parse_cutoff(query.get("to")):
        return False
    if query.get("since") and case.decided_at < parse_cutoff(query.get("since")):
        return False
    review = query.get("needs_review")
    if review is not None:
        if review not in {"true", "false"}:
            raise PriorError("invalid_request", "needs_review must be true or false", field="needs_review")
        pending = (
            case.outcome is None
            or case.outcome.status == "pending"
            or getattr(case.outcome, "disputed", False)
        )
        if (review == "true") != pending:
            return False
    return True


ROUTES = [
    ("/cases", "GET", "read", list_cases),
    ("/cases", "POST", "record", record_case),
    ("/cases/{case_id}", "GET", "read", get_case),
    ("/cases/{case_id}/lineage", "GET", "read", get_lineage),
    ("/cases/{case_id}/replay", "POST", "read", replay_case),
]
