"""Jupiter spot adapter.

``wrap`` calls the developer's swap function and writes the execution onto the
case: quote, fill, slippage, fees, and transaction signature. The developer
signs and submits. This module does not sign, does not read a private key, and
does not open a network connection.

Jupiter order and execute payloads are amounts in base units, not USD prices.
Those amounts are not written into ``quote_price``, ``fill_price``, or
``fees_usd``. A price is recorded only when the function returns one.
Realized slippage is the quoted output versus the executed output (ExactIn),
or the quoted input versus the executed input (ExactOut). ``priceImpactPct``
is used only when neither prices nor executed amounts are present. Jupiter
documents that field as a 0-to-1 decimal, so it is scaled by 100. Values
outside that range are ignored rather than reinterpreted.

Check-backs are not fetched here. The check-back service owns the price source.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from prior.adapters.custom import (
    AdapterSettings,
    KeypairRefusal,
    _is_secret_name,
    _number,
    read_fields,
    wrap as custom_wrap,
)

__all__ = ["AdapterSettings", "KeypairRefusal", "extract_jupiter", "wrap"]

_EXECUTE_OVERRIDE = frozenset(
    {
        "status",
        "signature",
        "code",
        "error",
        "inputAmountResult",
        "outputAmountResult",
        "totalInputAmount",
        "totalOutputAmount",
    }
)


def wrap(
    fn: Any,
    *,
    settings: AdapterSettings | None = None,
) -> Any:
    """Wrap a Jupiter swap function. See :func:`prior.adapters.custom.wrap`."""

    return custom_wrap(
        fn,
        extract=extract_jupiter,
        settings=settings,
        recorded_by="adapter:jupiter",
    )


def extract_jupiter(result: Any) -> dict[str, Any]:
    """Map a swap return value onto execution fields.

    Accepts a flat result, or a ``quote``/``order`` plus ``execute`` bundle.
    Unknown objects are not copied through.
    """

    raw = read_fields(result)
    quote = read_fields(raw.get("quote")) or read_fields(raw.get("order"))
    execute = _execute_view(raw)
    merged: dict[str, Any] = {}
    for source in (quote, raw, execute):
        for key, value in source.items():
            if key in ("quote", "order", "execute", "execution"):
                continue
            if _is_secret_name(key):
                continue
            merged[key] = value
    for key in _EXECUTE_OVERRIDE:
        if key in execute:
            merged[key] = execute[key]
    if _number(merged.get("slippage_pct")) is None and not _has_prices(merged):
        realized = _amount_slippage(merged)
        if realized is None:
            realized = _impact_slippage(merged.get("priceImpactPct"))
        if realized is not None:
            merged["slippage_pct"] = realized
    return merged


def _execute_view(raw: Mapping[str, Any]) -> dict[str, Any]:
    nested = raw.get("execute")
    if nested is None:
        candidate = raw.get("execution")
        if isinstance(candidate, Mapping) and any(
            key in candidate for key in ("signature", "outputAmountResult", "inputAmountResult", "code")
        ):
            nested = candidate
    return read_fields(nested)


def _has_prices(fields: Mapping[str, Any]) -> bool:
    return _number(fields.get("quote_price")) is not None and _number(fields.get("fill_price")) is not None


def _amount_slippage(fields: Mapping[str, Any]) -> float | None:
    mode = fields.get("swapMode") or "ExactIn"
    if mode == "ExactOut":
        quoted = _units(fields.get("inAmount"))
        actual = _units(_first(fields, "inputAmountResult", "totalInputAmount"))
        if quoted is None or actual is None or quoted <= 0:
            return None
        return float((Decimal(actual) - Decimal(quoted)) / Decimal(quoted) * 100)
    quoted = _units(fields.get("outAmount"))
    actual = _units(_first(fields, "outputAmountResult", "totalOutputAmount"))
    if quoted is None or actual is None or quoted <= 0:
        return None
    return float((Decimal(quoted) - Decimal(actual)) / Decimal(quoted) * 100)


def _impact_slippage(value: Any) -> float | None:
    """Jupiter ``priceImpactPct`` is a 0-to-1 decimal. Scale it to a percent."""

    number = _number(value)
    if number is None or number < 0 or number > 1:
        return None
    return float(Decimal(str(number)) * 100)


def _units(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
            return int(text)
    return None


def _first(fields: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if fields.get(key) is not None:
            return fields[key]
    return None
