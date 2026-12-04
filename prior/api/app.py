"""FastAPI surface. Every read takes as_of and uses the store's visible_at slice."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from prior import Prior
from prior.core.errors import PriorError
from prior.core.models import (
    Case,
    Instrument,
    MemoryItem,
    RuleChange,
    RuleVersion,
    Size,
    Snapshot,
)
from prior.core.time import as_utc
from prior.replay import replay
from prior.sdk.models import new_id
from prior.sdk.time import parse_cutoff
from prior.store.sqlite import Store

def create_app(store: Store) -> FastAPI:
    app = FastAPI(title="Prior", version="0.1.0")
    app.state.store = store

    @app.middleware("http")
    async def errors(request: Request, call_next):
        try:
            return await call_next(request)
        except PriorError as exc:
            status = {
                "not_found": 404,
                "conflict": 409,
                "forbidden_scope": 403,
                "unauthorized": 401,
            }.get(exc.type, 400)
            return _error(status, exc.type, str(exc), exc.field)

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def dispatch(request: Request, path: str) -> JSONResponse:
        route = "/" + path.removeprefix("v1/")
        if route != "/" and route.endswith("/"):
            route = route[:-1]
        raw = await request.body()
        parsed: dict[str, Any] = {}
        if raw:
            try:
                loaded = json.loads(raw)
            except json.JSONDecodeError:
                return _error(400, "invalid_request", "body is not JSON")
            if not isinstance(loaded, dict):
                return _error(400, "invalid_request", "body must be an object")
            parsed = loaded
        return _handle(store, request, route, parsed)

    return app


def _handle(store: Store, request: Request, route: str, body: dict[str, Any]) -> JSONResponse:
    key = _auth(store, request)
    if key is None or key.revoked_at is not None:
        return _error(401, "unauthorized", "missing or revoked key")
    method = request.method
    scope = _scope_for(method, route)
    if scope not in key.scopes and "admin" not in key.scopes:
        return _error(403, "forbidden_scope", f"{scope} scope is required")
    if method == "GET":
        return _get(store, request, route, key.agent_id)
    return _post(store, request, route, key, body)


def _scope_for(method: str, route: str) -> str:
    if method == "POST" and route == "/cases":
        return "record"
    if method == "POST" and route == "/recall":
        return "recall"
    if method == "POST" and (route == "/keys" or route.endswith("/revoke") or route.endswith("/promote")):
        return "admin"
    if method == "POST" and "/replay" in route:
        return "read"
    return "read"


def _auth(store: Store, request: Request):
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    return store.authenticate(header.split(" ", 1)[1].strip())


def _get(store: Store, request: Request, route: str, agent_id: str) -> JSONResponse:
    as_of = _as_of(request.query_params.get("as_of"))
    limit = _limit(request.query_params.get("limit"))
    cursor = request.query_params.get("cursor")
    if route == "/cases":
        rows = [
            _case_out(case)
            for case in store.cases(as_of)
            if case.agent_id == agent_id and _case_matches(case, request.query_params)
        ]
        return _page(rows, limit, cursor)
    if route == "/checkbacks":
        rows = [
            item.model_dump(mode="json")
            for case in store.cases(as_of)
            if case.agent_id == agent_id
            for item in case.check_backs
            if _status_ok(item.status, request.query_params.get("status"))
        ]
        return _page(rows, limit, cursor)
    if route == "/memory":
        rows = [_memory(rule) for rule in store.memory_versions(as_of) if rule.agent_id == agent_id and _memory_matches(rule, request.query_params)]
        return _page(rows, limit, cursor)
    if route == "/keys":
        rows = [item.model_dump(mode="json") for item in store.list_keys(as_of) if item.agent_id == agent_id]
        return _page(rows, limit, cursor)
    if route == "/evals/latest":
        report = store.latest_eval(as_of, agent_id)
        if report is None:
            return _error(404, "not_found", "no eval is visible at as_of")
        return JSONResponse(_json(report))
    parts = [part for part in route.split("/") if part]
    if len(parts) == 2 and parts[0] == "cases":
        return _one_case(store, parts[1], as_of, agent_id)
    if len(parts) == 3 and parts[0] == "cases" and parts[2] == "lineage":
        return _lineage(store, parts[1], as_of, agent_id)
    if len(parts) == 2 and parts[0] == "memory":
        return _one_memory(store, parts[1], as_of, agent_id)
    return _error(404, "not_found", "unknown route")


def _post(store: Store, request: Request, route: str, key, body: dict[str, Any]) -> JSONResponse:
    idem = request.headers.get("idempotency-key")
    if idem:
        cached = _cached(store, key.id, idem, request.method, route, body)
        if cached is not None:
            return cached
    if route == "/cases":
        response = _record(store, body, key)
    elif route == "/recall":
        response = _recall(store, body, key)
    elif route == "/keys":
        response = _create_key(store, body, key)
    else:
        parts = [part for part in route.split("/") if part]
        if len(parts) == 3 and parts[0] == "cases" and parts[2] == "replay":
            response = _replay(store, parts[1], key.agent_id)
        elif len(parts) == 3 and parts[0] == "memory" and parts[2] == "promote":
            response = _promote(store, parts[1], key.agent_id)
        elif len(parts) == 3 and parts[0] == "memory" and parts[2] == "revoke":
            response = _revoke_memory(store, parts[1], key.agent_id)
        elif len(parts) == 3 and parts[0] == "keys" and parts[2] == "revoke":
            response = _revoke_key(store, parts[1], key.agent_id)
        else:
            response = _error(404, "not_found", "unknown route")
    if idem and response.status_code < 500 and route != "/keys":
        store.remember_idempotency(
            key.id,
            idem,
            _fingerprint(request.method, route, body),
            response.status_code,
            response.body.decode(),
            datetime.now(timezone.utc),
        )
    return response


def _record(store: Store, body: dict[str, Any], key) -> JSONResponse:
    if body.get("agent_id") and body["agent_id"] != key.agent_id:
        return _error(403, "forbidden_scope", "agent_id does not match the key", "agent_id")
    if "synthetic" not in body:
        return _error(400, "invalid_request", "synthetic is required", "synthetic")
    instrument = body.get("instrument")
    if not isinstance(instrument, dict) or not instrument.get("mint") or not instrument.get("symbol"):
        return _error(400, "invalid_request", "instrument.mint and instrument.symbol are required", "instrument")
    snapshot = body.get("snapshot")
    if not isinstance(snapshot, dict):
        return _error(400, "invalid_request", "snapshot is required", "snapshot")
    try:
        case = Case(
            id=str(body.get("id") or new_id("case")),
            agent_id=key.agent_id,
            subject_id=body.get("subject_id"),
            env=key.env,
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
        stored = Prior(store).record(case)
    except PriorError:
        raise
    except (KeyError, ValueError, TypeError) as exc:
        return _error(400, "invalid_request", str(exc))
    dumped = _case_out(stored)
    return JSONResponse(dumped, status_code=201)


def _recall(store: Store, body: dict[str, Any], key) -> JSONResponse:
    snapshot = body.get("snapshot")
    if not isinstance(snapshot, dict):
        return _error(400, "invalid_request", "snapshot is required", "snapshot")
    cutoff = parse_cutoff(body["as_of"]) if body.get("as_of") else datetime.now(timezone.utc)
    result = Prior(store).recall(
        Snapshot.model_validate(snapshot),
        cutoff,
        agent_id=key.agent_id,
        subject_id=body.get("subject_id") or (body.get("subject") if str(body.get("subject", "")).startswith("sub_") else None),
    )
    dumped = result.model_dump(mode="json")
    dumped["degraded"] = result.degraded
    return JSONResponse(dumped)


def _create_key(store: Store, body: dict[str, Any], key) -> JSONResponse:
    scopes = body.get("scopes") or ["read"]
    if isinstance(scopes, str):
        scopes = [scopes]
    created, secret = store.issue_key(
        name=str(body.get("name") or "key"),
        env=str(body.get("env") or key.env),
        scopes=tuple(scopes),
        agent_id=key.agent_id,
        synthetic=bool(body.get("synthetic", True)),
        now=datetime.now(timezone.utc),
    )
    payload = created.model_dump(mode="json")
    payload["token"] = secret
    return JSONResponse(payload, status_code=201)


def _replay(store: Store, case_id: str, agent_id: str) -> JSONResponse:
    record = store.decision_record(case_id)
    if record.agent_id != agent_id:
        return _error(404, "not_found", f"no case {case_id}")
    audit = replay(store, case_id)
    dumped = audit.model_dump(mode="json")
    dumped["violations"] = [{"detail": item} for item in dumped.get("violations", [])]
    dumped["trace_id"] = f"tr_replay_{case_id}"
    return JSONResponse(dumped)


def _promote(store: Store, rule_id: str, agent_id: str) -> JSONResponse:
    from prior.services.consolidate import promotable

    current = store.get_rule(rule_id)
    if current.agent_id != agent_id:
        return _error(404, "not_found", f"no rule {rule_id}")
    if current.status in {"replaced", "revoked"}:
        return _error(409, "conflict", "a replaced or revoked version is not promoted")
    now = datetime.now(timezone.utc)
    if not promotable(current.condition, now):
        return _error(400, "invalid_request", "this condition matches every priced token", "condition")
    promoted = RuleVersion(
        id=f"{current.id}_promoted_{now.strftime('%Y%m%dT%H%M%S%f')}",
        rule_id=current.rule_id,
        handle=current.handle,
        agent_id=current.agent_id,
        subject_id=current.subject_id,
        kind=current.kind,
        version=current.version + 1,
        condition=current.condition,
        effect=current.effect,
        text=current.text,
        evidence=current.evidence,
        valid_from=now,
        known_at=now,
        inputs=current.inputs or current.evidence,
        status="current",
        synthetic=current.synthetic,
    )
    store.record_rule(promoted)
    store.record_rule_change(
        RuleChange(
            id=new_id("rch"),
            rule_version_id=current.id,
            change="replaced",
            at=now,
            known_at=now,
            synthetic=current.synthetic,
        )
    )
    return JSONResponse(promoted.model_dump(mode="json"))


def _revoke_memory(store: Store, rule_id: str, agent_id: str) -> JSONResponse:
    current = store.get_rule(rule_id)
    if current.agent_id != agent_id:
        return _error(404, "not_found", f"no rule {rule_id}")
    now = datetime.now(timezone.utc)
    change = store.record_rule_change(
        RuleChange(
            id=new_id("rch"),
            rule_version_id=current.id,
            change="revoked",
            at=now,
            known_at=now,
            synthetic=current.synthetic,
        )
    )
    return JSONResponse(change.model_dump(mode="json"))


def _revoke_key(store: Store, key_id: str, agent_id: str) -> JSONResponse:
    found = [item for item in store.list_keys(datetime.now(timezone.utc)) if item.id == key_id]
    if not found or found[0].agent_id != agent_id:
        return _error(404, "not_found", f"no key {key_id}")
    revoked = store.revoke_key(key_id, datetime.now(timezone.utc))
    return JSONResponse(revoked.model_dump(mode="json"))


def _one_case(store: Store, case_id: str, as_of: datetime, agent_id: str) -> JSONResponse:
    for case in store.cases(as_of):
        if case.id == case_id and case.agent_id == agent_id:
            return JSONResponse(_case_out(case))
    return _error(404, "not_found", f"no case {case_id}")


def _lineage(store: Store, case_id: str, as_of: datetime, agent_id: str) -> JSONResponse:
    found = _one_case(store, case_id, as_of, agent_id)
    if found.status_code == 404:
        return found
    audit = replay(store, case_id)
    items = [obj.model_dump(mode="json") for obj in audit.objects if obj.known_at <= as_of]
    return _page(items, 50, None)


def _one_memory(store: Store, rule_id: str, as_of: datetime, agent_id: str) -> JSONResponse:
    for rule in store.memory_versions(as_of):
        if rule.agent_id == agent_id and (rule.id == rule_id or rule.handle == rule_id):
            return JSONResponse(_memory(rule))
    return _error(404, "not_found", f"no memory {rule_id}")


def _case_out(case: Case) -> dict[str, Any]:
    dumped = case.model_dump(mode="json")
    recalled = dumped.get("recalled") or {}
    dumped["trace_id"] = recalled.get("trace_id") or f"tr_{case.id}"
    return dumped


def _memory(rule: RuleVersion) -> dict[str, Any]:
    return MemoryItem(
        id=rule.id,
        handle=rule.handle,
        agent_id=rule.agent_id,
        kind=rule.kind,
        version=rule.version,
        status=rule.status,
        text=rule.text,
        known_at=rule.known_at,
        valid_from=rule.valid_from,
        valid_to=rule.valid_to,
        subject_id=rule.subject_id,
        evidence=rule.evidence,
        synthetic=rule.synthetic,
    ).model_dump(mode="json")


def _page(rows: list[dict[str, Any]], limit: int, cursor: str | None) -> JSONResponse:
    start = 0
    if cursor:
        ids = [row.get("id") for row in rows]
        if cursor not in ids:
            return _error(400, "invalid_request", "cursor is not in this list", "cursor")
        start = ids.index(cursor) + 1
    window = rows[start : start + limit]
    next_cursor = window[-1].get("id") if len(rows) > start + limit else None
    return JSONResponse({"items": window, "next_cursor": next_cursor, "trace_id": new_id("tr")})


def _case_matches(case: Case, query) -> bool:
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
    review = query.get("needs_review")
    if review is not None:
        if review not in {"true", "false"}:
            raise PriorError("invalid_request", "needs_review must be true or false", field="needs_review")
        pending = case.outcome is None or case.outcome.status == "pending" or getattr(case.outcome, "disputed", False)
        if (review == "true") != pending:
            return False
    return True


def _memory_matches(rule: RuleVersion, query) -> bool:
    if query.get("kind") and rule.kind != query.get("kind"):
        return False
    if query.get("status") and rule.status != query.get("status"):
        return False
    if query.get("subject") and rule.subject_id != query.get("subject"):
        return False
    if query.get("scope") == "agent" and rule.subject_id is not None:
        return False
    if query.get("scope") == "subject" and rule.subject_id is None:
        return False
    return True


def _status_ok(status: str, wanted: str | None) -> bool:
    return wanted is None or status == wanted


def _as_of(value: str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    return as_utc(parse_cutoff(value))


def _limit(value: str | None) -> int:
    if value is None:
        return 50
    parsed = int(value)
    if parsed < 1:
        raise PriorError("invalid_request", "limit must be positive", field="limit")
    return min(parsed, 200)


def _cached(
    store: Store, key_id: str, idem: str, method: str, route: str, body: dict[str, Any]
) -> JSONResponse | None:
    found = store.idempotency(key_id, idem)
    if found is None:
        return None
    body_hash, status, payload = found
    if body_hash != _fingerprint(method, route, body):
        return _error(409, "conflict", "idempotency key was used with a different body")
    return JSONResponse(json.loads(payload), status_code=status)


def _fingerprint(method: str, route: str, body: dict[str, Any]) -> str:
    return _hash({"method": method, "route": route, "body": body})


def _hash(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _json(model) -> dict[str, Any]:
    dumped = model.model_dump(mode="json")
    dumped["arms"] = list(dumped.get("arms") or [])
    return dumped


def _error(status: int, error_type: str, message: str, field: str | None = None) -> JSONResponse:
    payload: dict[str, Any] = {"type": error_type, "message": message}
    if field:
        payload["field"] = field
    return JSONResponse({"error": payload}, status_code=status)
