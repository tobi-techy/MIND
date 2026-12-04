"""Check-back reads for a recording path.

The store's check-back loop is not patched here. A late read uses the newest
pool candle that closed at or before the due time when the source returned
one, so the reading is never priced with a candle whose close is knowable
after the due time. It does not copy a single now-price onto 1h, 6h, and 24h.
known_at is the fetch time.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Mapping

HORIZON_SECONDS = {"1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600}


def read_horizons(
    *,
    decided_at: datetime,
    fetched_at: datetime,
    candles: list[Mapping[str, Any]],
    now_price: float | None = None,
    candle_seconds: int = 3600,
) -> list[dict[str, Any]]:
    """One reading per horizon. ``now_price`` is never written into a reading."""

    del now_price
    readings: list[dict[str, Any]] = []
    for name, seconds in HORIZON_SECONDS.items():
        due = decided_at + timedelta(seconds=seconds)
        if fetched_at < due:
            readings.append(_reading(name, due, fetched_at, status="pending", late=False))
            continue
        candle = _covering(candles, due, candle_seconds)
        if candle is None:
            readings.append(
                _reading(
                    name,
                    due,
                    fetched_at,
                    status="late",
                    late=True,
                    reason="no pool candle contains the due time",
                )
            )
            continue
        readings.append(
            _reading(
                name,
                due,
                fetched_at,
                status="candle",
                late=False,
                price_usd=candle["close"],
                candle_open=candle["open_time"],
            )
        )
    return readings


def _reading(
    horizon: str,
    due: datetime,
    fetched_at: datetime,
    *,
    status: str,
    late: bool,
    price_usd: float | None = None,
    reason: str | None = None,
    candle_open: datetime | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "horizon": horizon,
        "due_at": due,
        "known_at": fetched_at,
        "status": status,
        "late": late,
        "price_usd": price_usd,
    }
    if reason is not None:
        body["reason"] = reason
    if candle_open is not None:
        body["candle_open"] = candle_open
    return body


def _covering(
    candles: list[Mapping[str, Any]],
    due: datetime,
    width_seconds: int,
) -> Mapping[str, Any] | None:
    """The newest candle that closed at or before ``due``.

    A candle still open at ``due`` is skipped: its close is knowable only at
    ``open_time + width``, after the horizon it would label.
    """

    width = timedelta(seconds=width_seconds)
    newest: Mapping[str, Any] | None = None
    newest_open: datetime | None = None
    for candle in candles:
        open_time = candle.get("open_time")
        close = candle.get("close")
        if not isinstance(open_time, datetime) or not isinstance(close, (int, float)):
            continue
        if isinstance(close, bool):
            continue
        if open_time + width > due:
            continue
        if newest_open is None or open_time > newest_open:
            newest = candle
            newest_open = open_time
    return newest
