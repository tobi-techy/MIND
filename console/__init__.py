"""Data client for the Prior console.

This package is a typed reader of the public `/v1` API. It is not a visual
app. `prior` is not imported: that package is not on main, and the store
owner integrates exports. The shapes in `console.models` follow the spec
until that package publishes them.
"""

from console.client import ApiError, ConsoleClient
from console.models import (
    ApiKey,
    Case,
    CaseFilters,
    EvalSummary,
    MemoryFilters,
    MemoryItem,
    Page,
    ReadQuery,
)
from console.routes import (
    load_case,
    load_cases,
    load_eval_summary,
    load_keys,
    load_memory,
)
from console.views import View

__all__ = [
    "ApiError",
    "ApiKey",
    "Case",
    "CaseFilters",
    "ConsoleClient",
    "EvalSummary",
    "MemoryFilters",
    "MemoryItem",
    "Page",
    "ReadQuery",
    "View",
    "load_case",
    "load_cases",
    "load_eval_summary",
    "load_keys",
    "load_memory",
]
