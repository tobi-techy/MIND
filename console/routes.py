"""Screen loaders. Each one returns a view state, not markup."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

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
from console.views import View

T = TypeVar("T")


def load_cases(
    client: ConsoleClient,
    query: ReadQuery,
    filters: CaseFilters | None = None,
) -> View[Page[Case]]:
    merged = _merge_subject(filters, query.subject, CaseFilters)
    return _load(lambda: client.list_cases(as_of=query.as_of, filters=merged), _page_empty)


def load_case(client: ConsoleClient, query: ReadQuery, case_id: str) -> View[Case]:
    return _load(lambda: client.get_case(case_id, as_of=query.as_of), lambda _case: False)


def load_memory(
    client: ConsoleClient,
    query: ReadQuery,
    filters: MemoryFilters | None = None,
) -> View[Page[MemoryItem]]:
    merged = _merge_subject(filters, query.subject, MemoryFilters)
    return _load(lambda: client.list_memory(as_of=query.as_of, filters=merged), _page_empty)


def load_eval_summary(
    client: ConsoleClient,
    query: ReadQuery,
    eval_id: str | None = None,
) -> View[EvalSummary]:
    return _load(
        lambda: client.eval_summary(as_of=query.as_of, eval_id=eval_id),
        lambda summary: not summary.arms and not summary.curve and not summary.disagreements,
    )


def load_keys(client: ConsoleClient, query: ReadQuery) -> View[Page[ApiKey]]:
    return _load(lambda: client.list_keys(as_of=query.as_of), _page_empty)


def _merge_subject(filters: T | None, subject: str | None, model: type) -> T | None:
    if filters is None:
        return None if subject is None else model(subject=subject)
    current = getattr(filters, "subject")
    if subject is not None and current not in (None, subject):
        raise ValueError("subject filter disagrees with the console query")
    if subject is None or current == subject:
        return filters
    return filters.model_copy(update={"subject": subject})


def _page_empty(page: Page) -> bool:
    return not page.items


def _load(call: Callable[[], T], is_empty: Callable[[T], bool]) -> View[T]:
    try:
        data = call()
    except ApiError as exc:
        return View.failed(exc.body())
    if is_empty(data):
        return View.empty(data)
    return View.ready(data)
