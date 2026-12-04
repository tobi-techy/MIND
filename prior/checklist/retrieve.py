"""Point-in-time retrieve. No ranker, no embedding, no LLM.

`query` is recorded on the log. It does not select items. Selection is the hard
time filter: missing outcome_known_time is excluded, a later time is excluded,
an equal time stays. An empty item list is a valid result.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence

from prior.checklist.filter import decision_at, exclusion_reason
from prior.checklist.models import RetrievalLog, RetrievalResult
from prior.checklist.time import as_utc


def retrieve(
    query: str,
    decision_time: datetime | str,
    items: Sequence[Any],
    *,
    episode_id: str | None = None,
    retrieval_ts: datetime | None = None,
) -> RetrievalResult:
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    cutoff = decision_at(decision_time)
    when = datetime.now(timezone.utc) if retrieval_ts is None else as_utc(retrieval_ts)
    candidates: list[str] = []
    selected: list[str] = []
    excluded: list[str] = []
    kept: list[Any] = []
    for index, item in enumerate(items):
        item_id = _item_id(item, index)
        candidates.append(item_id)
        reason = exclusion_reason(item, cutoff)
        if reason is None:
            selected.append(item_id)
            kept.append(item)
            continue
        excluded.append(f"{item_id}: {reason}")
    log = RetrievalLog(
        episode_id=episode_id,
        query=query,
        candidates=candidates,
        scores=[],
        selected=selected,
        excluded_reasons=excluded,
        retrieval_ts=when,
    )
    return RetrievalResult(items=kept, log=log)


def _item_id(item: Any, index: int) -> str:
    raw = item.get("id") if isinstance(item, dict) else getattr(item, "id", None)
    if isinstance(raw, str) and raw and "/" not in raw and "\\" not in raw:
        return raw
    return f"index:{index}"
