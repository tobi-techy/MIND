"""Typed Prior client. Import Prior from here until the store re-exports it.

Local mode does not open SQLite. Prior.local(path) calls the store port, or
raises SpineUnavailable if that port is not importable yet.
"""

from prior.sdk.client import Prior
from prior.sdk.errors import (
    ApiError,
    PriorError,
    PriorValidationError,
    RecordError,
    SpineUnavailable,
    TransportError,
)
from prior.sdk.models import (
    CasePage,
    CaseView,
    LeakTestReport,
    RecallResult,
    RecordedCase,
    ReplayAudit,
)

__all__ = [
    "ApiError",
    "CasePage",
    "CaseView",
    "LeakTestReport",
    "Prior",
    "PriorError",
    "PriorValidationError",
    "RecordError",
    "RecordedCase",
    "RecallResult",
    "ReplayAudit",
    "SpineUnavailable",
    "TransportError",
]
