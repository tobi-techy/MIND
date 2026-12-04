"""Both CoinGecko sources in a demo tick must resolve one tier, or a demo key goes to the pro host."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from prior.adapters.jupiter_predict import CoinGeckoSpot, coingecko_spot_url, spot_from_env
from prior.services.runner import RunResult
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

    def test_the_tick_reports_the_host_tier_it_used(self) -> None:
        with patch.dict(os.environ, {"COINGECKO_API_KEY": "", "COINGECKO_TIER": ""}):
            self.assertEqual(spot_from_env(Recorder(), clock).tier, "public")
        with patch.dict(os.environ, {"COINGECKO_API_KEY": "cg-key", "COINGECKO_TIER": "demo"}):
            self.assertEqual(spot_from_env(Recorder(), clock).tier, "demo")
        with patch.dict(os.environ, {"COINGECKO_API_KEY": "cg-key", "COINGECKO_TIER": "pro"}):
            self.assertEqual(spot_from_env(Recorder(), clock).tier, "pro")

    def test_the_tick_line_carries_the_tier(self) -> None:
        sol = CoinGeckoSpot(Recorder(), clock, api_key="cg-key", tier="demo")
        store = Mock()
        jupiter = Mock()
        jupiter.list_events.side_effect = RuntimeError("feed down")
        quiet = RunResult(ran=0, settled=0, deferred=0, failed=0, skipped=0)
        with patch.object(loop, "run_due", return_value=quiet):
            result = loop.tick(store, jupiter, now=clock(), sol=sol, tier=sol.tier, prior=loop.LocalPrior(store))
        self.assertEqual(result.sol_price_usd, 70.48)
        self.assertEqual(result.tier, "demo")
        self.assertEqual(result.as_dict()["tier"], "demo")
        fields = result.line().split("\t")
        self.assertEqual(fields[fields.index("tier") + 1], "demo")

    def test_run_tick_hands_the_spot_source_the_loop_tier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "book" / "prior.db"
            env = {"COINGECKO_API_KEY": "cg-key", "COINGECKO_TIER": "pro"}
            with patch.dict(os.environ, env):
                with (
                    patch.object(loop, "Store"),
                    patch.object(loop, "JupiterClient"),
                    patch.object(loop, "tick") as tick,
                    patch.object(loop, "spot_from_env") as spot,
                ):
                    spot.return_value = CoinGeckoSpot(Recorder(), clock, api_key="cg-key", tier="pro")
                    loop.run_tick(db)
                    self.assertEqual(spot.call_args.kwargs.get("tier"), loop.coin_gecko_tier())
        self.assertEqual(spot.call_args.kwargs.get("tier"), "pro")
        self.assertEqual(tick.call_args.kwargs.get("tier"), "pro")


if __name__ == "__main__":
    unittest.main()
