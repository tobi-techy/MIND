"""Rug rule from chain events the caller already fetched.

Rug: LP removal, or a mint dump over 80%, within 30 days of first buy availability.
Softer adverse outcomes are loss, not rug. An unobserved window stays pending.
This function does not fetch, and it does not invent events.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Sequence

from prior.checklist.time import as_utc

OUTCOME_WINDOW_DAYS = 30
MINT_DUMP_RUG_FRACTION = 0.80


def label_outcome(
    *,
    first_buy_at: datetime,
    lp_removals: Sequence[datetime] = (),
    mint_dumps: Sequence[tuple[datetime, float]] = (),
    softer_adverse: bool = False,
    window_observed: bool = False,
) -> str:
    if not window_observed:
        return "pending"
    start = as_utc(first_buy_at)
    end = start + timedelta(days=OUTCOME_WINDOW_DAYS)
    if any(_in_window(ts, start, end) for ts in lp_removals):
        return "rug"
    for ts, fraction in mint_dumps:
        if fraction > MINT_DUMP_RUG_FRACTION and _in_window(ts, start, end):
            return "rug"
    if softer_adverse:
        return "loss"
    return "survivor"


def _in_window(ts: datetime, start: datetime, end: datetime) -> bool:
    instant = as_utc(ts)
    return start <= instant <= end
