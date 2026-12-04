"""Both CoinGecko sources in a demo tick must resolve one tier, or a demo key goes to the pro host."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from prior.adapters.jupiter_predict import coingecko_spot_url, spot_from_env
from scripts.demo import loop


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str] | None]] = []

    def __call__(self, url: str, headers: dict[str, str] | None = None) -> object:
        self.calls.append((url, headers))
        return {"solana": {"usd": 70.48}}


def clock() -> datetime:
    return datetime.now(timezone.utc)


class TierAgreementTests(unittest.TestCase):
    def _spot_call(self, tier: str) -> tuple[list[tuple[str, dict[str, str] | None]], float | None]:
        transport = Recorder()
        price, _ = spot_from_env(transport, clock, tier=tier).sol_usd()
        return transport.calls, price

    def test_the_loop_defaults_both_sources_to_the_demo_tier(self) -> None:
        env = {"COINGECKO_API_KEY": "cg-key", "COINGECKO_TIER": ""}
        with patch.dict(os.environ, env):
            self.assertEqual(loop.coin_gecko_tier(), "demo")
            with patch.object(loop, "CoinGeckoOnchainPrice") as price:
                loop.open_memecoin_source()
            price.assert_called_once_with("cg-key", tier="demo")
            calls, sol = self._spot_call(loop.coin_gecko_tier())
        self.assertEqual(sol, 70.48)
        self.assertEqual(calls, [(coingecko_spot_url("demo"), {"x-cg-demo-api-key": "cg-key"})])

    def test_an_explicit_tier_reaches_both_sources(self) -> None:
        env = {"COINGECKO_API_KEY": "cg-key", "COINGECKO_TIER": "pro"}
        with patch.dict(os.environ, env):
            with patch.object(loop, "CoinGeckoOnchainPrice") as price:
                loop.open_memecoin_source()
            price.assert_called_once_with("cg-key", tier="pro")
            calls, sol = self._spot_call(loop.coin_gecko_tier())
        self.assertEqual(sol, 70.48)
        self.assertEqual(calls, [(coingecko_spot_url("pro"), {"x-cg-pro-api-key": "cg-key"})])

    def test_run_tick_hands_the_spot_source_the_loop_tier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "book" / "prior.db"
            with patch.dict(os.environ, {"COINGECKO_API_KEY": "", "COINGECKO_TIER": ""}):
                with (
                    patch.object(loop, "Store"),
                    patch.object(loop, "JupiterClient"),
                    patch.object(loop, "tick"),
                    patch.object(loop, "spot_from_env") as spot,
                ):
                    loop.run_tick(db)
                    spot.assert_called_once()
                    self.assertEqual(spot.call_args.kwargs.get("tier"), loop.coin_gecko_tier())


if __name__ == "__main__":
    unittest.main()
