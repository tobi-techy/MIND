"""The hosted MCP endpoint as one `pr_` key sees it: one POST per tool call.

`POST /mcp` answers JSON-RPC 2.0. A tool result carries its payload in
`structuredContent` and its trace in `X-Prior-Trace-Id`; a refusal carries the
server's own error type. Every failure raises `PriorError`, so a caller never
sees a decision, price, or outcome the endpoint did not send.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from prior.core.errors import PriorError

TRACE_HEADER = "X-Prior-Trace-Id"
TIMEOUT_SECONDS = 30.0
KEY_PREFIXES = ("pr_live_", "pr_test_")


def _http() -> Any:
    """`httpx2` is in the dev extra, so the in-process transport never needs it."""

    try:
        import httpx2
    except ModuleNotFoundError as exc:
        raise PriorError(
            "mcp_unavailable",
            "the mcp transport needs the dev extra: pip install -e '.[dev]'",
            field="dependency",
        ) from exc
    return httpx2


@dataclass(frozen=True)
class ToolResult:
    payload: dict[str, Any]
    trace_id: str | None


class McpClient:
    """JSON-RPC 2.0 `tools/call` over one URL, authorized by one key."""

    def __init__(self, url: str, key: str, *, client: Any | None = None) -> None:
        if not key.startswith(KEY_PREFIXES):
            raise PriorError("invalid_request", "the MCP key must be a pr_live_ or pr_test_ key", field="key")
        self._http = _http()
        self.url = url
        self._key = key
        self._client = client if client is not None else self._http.Client(timeout=TIMEOUT_SECONDS)
        self._request_id = 0

    def close(self) -> None:
        self._client.close()

    def call(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        self._request_id += 1
        body = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": dict(arguments)},
        }
        try:
            response = self._client.post(
                self.url,
                json=body,
                headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
            )
        except self._http.HTTPError as exc:
            raise PriorError("mcp_unreachable", f"{self.url} did not answer: {exc}", field="url") from exc
        message = _envelope(response)
        if response.status_code != 200:
            raise _refused(response, message)
        if message is None:
            raise PriorError(
                "mcp_invalid",
                f"{response.status_code} from {response.request.url} is not a JSON object",
                field="body",
            )
        if "error" in message:
            raise _rpc_error(message["error"])
        result = message.get("result")
        if not isinstance(result, dict):
            raise PriorError("mcp_invalid", f"{name} answered without a result", field="result")
        payload = result.get("structuredContent")
        if not isinstance(payload, dict):
            raise PriorError("mcp_invalid", f"{name} answered without structuredContent", field="structuredContent")
        if result.get("isError") is True:
            raise _error(message) or PriorError("mcp_refused", "the tool reported an error without a type")
        return ToolResult(payload=payload, trace_id=response.headers.get(TRACE_HEADER))


def _envelope(response: Any) -> dict[str, Any] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _refused(response: Any, envelope: dict[str, Any] | None) -> PriorError:
    """The server's own error, whether it rode a plain error body or a 429 tool result."""

    return _error(envelope) or PriorError("mcp_refused", f"HTTP {response.status_code} {response.reason_phrase}", field="status")


def _error(envelope: Any) -> PriorError | None:
    """The typed error an envelope carries, at the top level or inside a tool result."""

    if not isinstance(envelope, Mapping):
        return None
    result = envelope.get("result")
    payload = result.get("structuredContent") if isinstance(result, Mapping) else None
    for holder in (envelope, payload):
        if not isinstance(holder, Mapping):
            continue
        error = holder.get("error")
        if isinstance(error, Mapping) and isinstance(error.get("type"), str):
            return PriorError(error["type"], str(error.get("message") or error["type"]), error.get("field"))
    return None


def _rpc_error(error: Any) -> PriorError:
    message = error.get("message") if isinstance(error, dict) else None
    return PriorError("mcp_refused", str(message or "the endpoint refused the call"), field="jsonrpc")
