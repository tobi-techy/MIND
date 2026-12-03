"""Thin reader of the public Prior API.

Every read sends `as_of`. This client does not drop rows whose times are
after `as_of`: that filter belongs to the store. It does not call auth,
session, or any other private path, and it does not send `agent_id`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Protocol
from urllib import error, parse, request

from pydantic import TypeAdapter, ValidationError

from console.models import (
    ApiErrorBody,
    ApiKey,
    Case,
    CaseFilters,
    EvalSummary,
    MemoryFilters,
    MemoryItem,
    Page,
)
from console.time import format_as_of

AsOf = datetime | str

DEFAULT_BASE_URL = "https://api.prior.dev/v1"
PUBLIC_COLLECTIONS = ("/cases", "/memory", "/evals/latest", "/keys")

_STATUS_TYPES = {
    400: "invalid_request",
    401: "unauthorized",
    403: "forbidden_scope",
    404: "not_found",
    409: "conflict",
    429: "rate_limited",
}


class ApiError(Exception):
    def __init__(
        self,
        *,
        type: str,
        message: str,
        field: str | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.type = type
        self.message = message
        self.field = field
        self.status = status

    def body(self) -> ApiErrorBody:
        return ApiErrorBody(type=self.type, message=self.message, field=self.field)


class TransportError(Exception):
    pass


class Transport(Protocol):
    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        timeout: float,
    ) -> tuple[int, bytes]: ...


class _RefuseRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class UrllibTransport:
    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        timeout: float,
    ) -> tuple[int, bytes]:
        if method != "GET":
            raise TransportError("console client issues GET only")
        outgoing = request.Request(url, method="GET", headers=dict(headers))
        opener = request.build_opener(_RefuseRedirect)
        try:
            with opener.open(outgoing, timeout=timeout) as response:
                return response.status, response.read()
        except error.HTTPError as exc:
            return exc.code, exc.read()
        except error.URLError as exc:
            raise TransportError("the API could not be reached") from exc


def is_public_read(path: str) -> bool:
    if path in PUBLIC_COLLECTIONS:
        return True
    if path.startswith("/cases/"):
        rest = path.removeprefix("/cases/")
        return bool(rest) and "/" not in rest
    if path.startswith("/evals/"):
        rest = path.removeprefix("/evals/")
        return bool(rest) and "/" not in rest
    return False


def build_query(as_of: AsOf, params: Mapping[str, str] | None = None) -> list[tuple[str, str]]:
    formatted = format_as_of(as_of)
    pairs = [("as_of", formatted)]
    for key, value in (params or {}).items():
        if key in {"as_of", "agent_id"} or value is None:
            continue
        pairs.append((key, value))
    return pairs


def _check_id(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(char.isspace() for char in value):
        raise ValueError(f"{name} is required")
    if "/" in value or value in {".", ".."}:
        raise ValueError(f"{name} must be a single path segment")
    return value


def _base_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("base_url is required")
    parsed = parse.urlsplit(url.strip())
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("base_url must be an absolute http or https URL")
    if parsed.username or parsed.password:
        raise ValueError("base_url must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("base_url must not contain a query or fragment")
    return parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


class ConsoleClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        *,
        transport: Transport | None = None,
        timeout: float = 10.0,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip() or any(char.isspace() for char in api_key):
            raise ValueError("api_key is required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._api_key = api_key
        self.base_url = _base_url(base_url)
        self._transport = transport if transport is not None else UrllibTransport()
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"ConsoleClient(base_url={self.base_url!r})"

    def list_cases(self, *, as_of: AsOf, filters: CaseFilters | None = None) -> Page[Case]:
        return self._read(Page[Case], "/cases", as_of, None if filters is None else filters.to_query())

    def get_case(self, case_id: str, *, as_of: AsOf) -> Case:
        segment = parse.quote(_check_id(case_id, "case_id"), safe="")
        return self._read(Case, f"/cases/{segment}", as_of, None)

    def list_memory(self, *, as_of: AsOf, filters: MemoryFilters | None = None) -> Page[MemoryItem]:
        return self._read(Page[MemoryItem], "/memory", as_of, None if filters is None else filters.to_query())

    def eval_summary(self, *, as_of: AsOf, eval_id: str | None = None) -> EvalSummary:
        if eval_id is None:
            path = "/evals/latest"
        else:
            path = "/evals/" + parse.quote(_check_id(eval_id, "eval_id"), safe="")
        return self._read(EvalSummary, path, as_of, None)

    def list_keys(self, *, as_of: AsOf) -> Page[ApiKey]:
        return self._read(Page[ApiKey], "/keys", as_of, None)

    def _read(self, model: type, path: str, as_of: AsOf, params: Mapping[str, str] | None):
        payload = self._get(path, as_of, params)
        try:
            return TypeAdapter(model).validate_python(payload)
        except ValidationError as exc:
            raise ApiError(
                type="invalid_request",
                message="response did not match the public shape",
            ) from exc

    def _get(self, path: str, as_of: AsOf, params: Mapping[str, str] | None) -> dict:
        if not is_public_read(path):
            raise ValueError("path is not a public console read")
        query = parse.urlencode(build_query(as_of, params))
        url = f"{self.base_url}{path}?{query}"
        if self._api_key in parse.urlsplit(url).query:
            raise ValueError("api_key must not be placed in the URL")
        try:
            status, body = self._transport.send("GET", url, self._headers(), self._timeout)
        except TransportError as exc:
            raise ApiError(type="upstream_unavailable", message="the API could not be reached") from exc
        return self._decode(status, body)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}

    def _decode(self, status: int, body: bytes) -> dict:
        if 300 <= status < 400:
            raise ApiError(type="invalid_request", message="redirects are not followed", status=status)
        payload = _json_object(body) if body else None
        if status < 200 or status >= 300:
            raise _error_from(status, payload)
        if not isinstance(payload, dict):
            raise ApiError(type="invalid_request", message="response was not a JSON object", status=status)
        return payload


def _json_object(body: bytes) -> object:
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError(type="invalid_request", message="response was not JSON") from exc


def _error_from(status: int, payload: object) -> ApiError:
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        err_type = err.get("type")
        message = err.get("message")
        field = err.get("field")
        return ApiError(
            type=err_type if isinstance(err_type, str) and err_type else _STATUS_TYPES.get(status, "upstream_unavailable"),
            message=message if isinstance(message, str) else "request failed",
            field=field if isinstance(field, str) else None,
            status=status,
        )
    if status >= 500:
        err_type = "upstream_unavailable"
    else:
        err_type = _STATUS_TYPES.get(status, "invalid_request")
    return ApiError(type=err_type, message="request failed", status=status)
