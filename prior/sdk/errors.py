"""Errors the client raises. Record hides these unless strict is true."""

from __future__ import annotations


class PriorError(Exception):
    """Base error for the Prior client."""


class PriorValidationError(PriorError):
    """The caller sent a value the client will not send onward."""


class RecordError(PriorError):
    """A record write failed. Raised only when strict is true."""


class SpineUnavailable(PriorError):
    """The local store is not importable. This client does not open SQLite itself."""


class TransportError(PriorError):
    """The API could not be reached. The message never includes the request body."""


_PERMANENT = frozenset(
    {
        "time_order_violation",
        "conflict",
        "lineage_violation",
        "invalid_request",
        "not_found",
        "forbidden_scope",
        "unauthorized",
    }
)


def retryable(exc: BaseException) -> bool:
    """Transport failures can be spilled. A time-order or conflict error will not succeed later."""
    if isinstance(exc, PriorValidationError):
        return False
    error_type = getattr(exc, "error_type", None) or getattr(exc, "type", None)
    if error_type in _PERMANENT:
        return False
    status = getattr(exc, "status", None)
    if isinstance(status, int) and status and status < 500 and status != 429:
        return False
    return True


class ApiError(PriorError):
    """A structured error from the API. The message never includes the API key."""

    def __init__(
        self,
        error_type: str,
        message: str,
        *,
        field: str | None = None,
        status: int = 0,
    ) -> None:
        self.error_type = error_type
        self.field = field
        self.status = status
        super().__init__(f"{error_type}: {message}")
