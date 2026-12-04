"""Fill entry prices at record time when a live source is configured. Never invent one."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from prior.services.benchmark import SOL_MINT

_NEEDED = ("price_usd", "sol_price_usd")


def price_warnings(
    facts: dict[str, Any],
    instrument: dict[str, Any] | None,
    decided_at: datetime,
) -> tuple[dict[str, Any], list[str]]:
    filled = dict(facts)
    missing = [name for name in _NEEDED if name not in filled]
    if not missing:
        return filled, []
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    recent = abs(datetime.now(timezone.utc) - decided_at) <= timedelta(minutes=2)
    if key and recent and isinstance(instrument, dict):
        _fill(filled, missing, instrument, key)
        missing = [name for name in _NEEDED if name not in filled]
    warnings = [f"missing {name}; settlement and attribution need it" for name in missing]
    for warning in warnings:
        print(warning, file=sys.stderr)
    return filled, warnings


def _fill(facts: dict[str, Any], missing: list[str], instrument: dict[str, Any], key: str) -> None:
    from prior.adapters.prices.coingecko import CoinGeckoOnchainPrice

    source = CoinGeckoOnchainPrice(key, tier=os.environ.get("COINGECKO_TIER", "demo"))
    mint = instrument.get("mint")
    chain = instrument.get("chain") or "solana"
    if "price_usd" in missing and isinstance(mint, str) and mint:
        quote = source.fetch_spot_price(chain=chain, mint=mint)
        if quote.price_usd is not None:
            facts["price_usd"] = quote.price_usd
    if "sol_price_usd" in missing:
        sol = source.fetch_spot_price(chain="solana", mint=SOL_MINT)
        if sol.price_usd is not None:
            facts["sol_price_usd"] = sol.price_usd
