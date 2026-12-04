"""Jupiter spot adapter.

``wrap`` calls the developer's swap function and writes the execution onto the
case: quote, fill, slippage, fees, and transaction signature. The developer
signs and submits. This module does not sign, does not read a private key, and
does not open a network connection.

Jupiter order amounts (``inAmount``, ``outAmount``) are base units, not prices.
A per-token USD price is recorded only from fields the quote or the fill
already carries. ``outUsdValue`` divided by ``outAmount`` scaled by
``outputDecimals`` (or ``outDecimals``) is the quote price. The fill price
uses the quote's ``inUsdValue`` per input base unit times the executed input,
divided by the executed output in whole tokens. Base units alone, a missing
decimal count, or a missing USD value leave the price unset. Both derived
prices are per **output** token, so they are an entry price only when the case
buys the output mint; a sell (the instrument is the input mint) cannot be
priced from this payload, which carries no input decimal count, and is left
unset. This module does not fetch a price and does not substitute a
placeholder.

Swap API V2, read 2026-12-03 from
https://developers.jup.ag/docs/api-reference/swap/order: ``priceImpact`` is
percentage points (``-0.1`` means -0.1%). ``priceImpactPct`` is the deprecated
0-to-1 ratio and is still scaled by 100. ``swapMode`` on ``/order`` is
``ExactIn`` only. Execute amounts stay in base units and carry no USD fields
(https://developers.jup.ag/docs/api-reference/swap/execute).

Realized slippage prefers quoted output versus executed output (ExactIn), or
quoted input versus executed input (ExactOut). ``priceImpact`` is used only
when neither prices nor executed amounts are present, and it is not rescaled.
``priceImpactPct`` is the fallback for that deprecated field, and only inside
the documented 0-to-1 range. ``fees_usd`` is ``swapUsdValue * feeBps / 10000``
when both are present. A platform-fee amount in base units is not a USD fee.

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
            realized = _impact_slippage(merged)
        if realized is not None:
            merged["slippage_pct"] = realized
    _apply_entry_prices(merged, quote, execute)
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


def _apply_entry_prices(
    merged: dict[str, Any],
    quote: Mapping[str, Any],
    execute: Mapping[str, Any],
) -> None:
    """Write quote and fill prices only when the payload already has USD and decimals."""

    decimals = _output_decimals(quote, merged)
    if decimals is None:
        return
    scale = Decimal(10) ** decimals
    out_base = _units(_from(quote, merged, "outAmount"))
    in_base = _units(_from(quote, merged, "inAmount"))
    out_usd = _usd(_from(quote, merged, "outUsdValue"))
    in_usd = _usd(_from(quote, merged, "inUsdValue"))
    if _number(merged.get("quote_price")) is None:
        quote_price = _per_token(out_usd, out_base, scale)
        if quote_price is None:
            quote_price = _per_token(in_usd, out_base, scale)
        if quote_price is not None:
            merged["quote_price"] = quote_price
    if _number(merged.get("fill_price")) is None:
        actual_out = _units(_first(execute, "totalOutputAmount", "outputAmountResult"))
        actual_in = _units(_first(execute, "totalInputAmount", "inputAmountResult"))
        if (
            in_usd is not None
            and in_base is not None
            and in_base > 0
            and actual_in is not None
            and actual_out is not None
            and actual_out > 0
        ):
            fill_usd = in_usd * Decimal(actual_in) / Decimal(in_base)
            fill_price = _per_token(fill_usd, actual_out, scale)
            if fill_price is not None:
                merged["fill_price"] = fill_price
                if _number(merged.get("qty")) is None:
                    merged["qty"] = float(Decimal(actual_out) / scale)
    if _number(merged.get("fees_usd")) is None:
        swap_usd = _usd(_from(quote, merged, "swapUsdValue"))
        fee_bps = _number(_from(quote, merged, "feeBps"))
        if swap_usd is not None and fee_bps is not None and fee_bps >= 0:
            merged["fees_usd"] = float(swap_usd * Decimal(str(fee_bps)) / Decimal(10000))


def _output_decimals(*sources: Mapping[str, Any]) -> int | None:
    for source in sources:
        for key in ("outputDecimals", "outDecimals"):
            parsed = _decimals(source.get(key))
            if parsed is not None:
                return parsed
    return None


def _decimals(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        return None
    if 0 <= number <= 18:
        return number
    return None


def _usd(value: Any) -> Decimal | None:
    number = _number(value)
    if number is None or number < 0:
        return None
    return Decimal(str(number))


def _per_token(usd: Decimal | None, base_units: int | None, scale: Decimal) -> float | None:
    if usd is None or base_units is None or base_units <= 0 or scale <= 0:
        return None
    tokens = Decimal(base_units) / scale
    if tokens == 0:
        return None
    return float(usd / tokens)


def _from(primary: Mapping[str, Any], fallback: Mapping[str, Any], key: str) -> Any:
    if primary.get(key) is not None:
        return primary[key]
    return fallback.get(key)


def _impact_slippage(fields: Mapping[str, Any]) -> float | None:
    """Current ``priceImpact`` is percentage points. Deprecated ``priceImpactPct`` is a 0-to-1 ratio."""

    current = _number(fields.get("priceImpact"))
    if current is not None:
        magnitude = abs(Decimal(str(current)))
        if magnitude > 10000:
            return None
        return float(magnitude)
    number = _number(fields.get("priceImpactPct"))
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
