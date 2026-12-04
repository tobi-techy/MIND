"""CoinGecko onchain spot price: request shape, demo tier, and no invented prices. Fixtures only."""

from __future__ import annotations

import json
import unittest

from prior.adapters.prices.coingecko import (
    DEMO_BASE,
    PRO_BASE,
    CoinGeckoOnchainPrice,
    PriceSourceError,
    candle_close_before,
    parse_token_price,
)

MINT = "ED5nyyWEzpPPiWimP8vYm7sD7TD3LAt3Q3gRTWHzPJBY"
KEY = "test-key"


def payload(prices, reserves=None):
    attributes = {"token_prices": prices}
    if reserves is not None:
        attributes["total_reserve_in_usd"] = reserves
    return json.dumps({"data": {"id": "req", "type": "simple_token_price", "attributes": attributes}})


def bars(rows):
    return json.dumps({"data": {"id": "req", "type": "ohlcv", "attributes": {"ohlcv_list": rows}}})


class Transport:
    def __init__(self, status, body):
        self.status = status
        self.body = body
        self.seen = []

    def __call__(self, outgoing):
        self.seen.append(outgoing)
        return type("Response", (), {"status": self.status, "body": self.body})()


class CoinGeckoOnchainTests(unittest.TestCase):
    def test_requests_the_onchain_token_price_by_mint(self) -> None:
        transport = Transport(200, payload({MINT: "0.1842"}, {MINT: "412000"}))
        client = CoinGeckoOnchainPrice(KEY, transport=transport)
        price = client.fetch_spot_price(chain="solana", mint=MINT)
        self.assertEqual(price.price_usd, 0.1842)
        self.assertEqual(price.liquidity_usd, 412000.0)
        self.assertFalse(price.dead)
        self.assertEqual(price.source, "coingecko_onchain")
        outgoing = transport.seen[0]
        self.assertIn(f"{PRO_BASE}/onchain/simple/networks/solana/token_price/{MINT}", outgoing.url)
        self.assertIn("include_total_reserve_in_usd=true", outgoing.url)
        self.assertIn("include_inactive_source=true", outgoing.url)
        self.assertEqual(outgoing.headers["x-cg-pro-api-key"], KEY)
        self.assertNotIn(KEY, outgoing.url)

    def test_demo_tier_uses_the_demo_host_and_header(self) -> None:
        transport = Transport(200, payload({MINT: "1"}))
        CoinGeckoOnchainPrice(KEY, tier="demo", transport=transport).fetch_spot_price(chain="solana", mint=MINT)
        outgoing = transport.seen[0]
        self.assertTrue(outgoing.url.startswith(DEMO_BASE))
        self.assertEqual(outgoing.headers["x-cg-demo-api-key"], KEY)

    def test_missing_address_is_dead_and_has_no_invented_price(self) -> None:
        price = parse_token_price(payload({"other": "1"}), MINT)
        self.assertIsNone(price.price_usd)
        self.assertTrue(price.dead)

    def test_zero_reserve_is_no_exit_route(self) -> None:
        price = parse_token_price(payload({MINT: "0.02"}, {MINT: "0"}), MINT)
        self.assertEqual(price.price_usd, 0.02)
        self.assertEqual(price.liquidity_usd, 0.0)
        self.assertTrue(price.dead)

    def test_hex_address_match_is_case_insensitive(self) -> None:
        mint = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
        price = parse_token_price(payload({mint.lower(): "1.5"}), mint)
        self.assertEqual(price.price_usd, 1.5)

    def test_error_does_not_echo_the_key(self) -> None:
        transport = Transport(429, "")
        client = CoinGeckoOnchainPrice(KEY, transport=transport)
        with self.assertRaises(PriceSourceError) as caught:
            client.fetch_spot_price(chain="ethereum", mint="0xabc")
        self.assertEqual(caught.exception.status, 429)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertIn("/onchain/simple/networks/eth/token_price/", transport.seen[0].url)

    def test_surrounding_whitespace_in_the_key_never_reaches_the_header(self) -> None:
        transport = Transport(200, payload({MINT: "0.1842"}))
        client = CoinGeckoOnchainPrice("\n  " + KEY + "\n", transport=transport)
        price = client.fetch_spot_price(chain="solana", mint=MINT)
        self.assertEqual(price.price_usd, 0.1842)
        self.assertEqual(transport.seen[0].headers["x-cg-pro-api-key"], KEY)

    def test_does_not_accept_a_blank_key(self) -> None:
        with self.assertRaises(ValueError):
            CoinGeckoOnchainPrice("  ")


class CandleTests(unittest.TestCase):
    def test_a_bar_that_still_contains_due_at_is_not_used(self) -> None:
        due = 1_800_000_000
        body = bars(
            [
                [due - 1800, 0, 0, 0, 1.4],
                [due - 3600, 0, 0, 0, 1.3],
            ]
        )
        self.assertEqual(candle_close_before(body, due), 1.3)

    def test_a_bar_ending_at_due_at_is_used(self) -> None:
        due = 1_800_000_000
        body = bars([[due - 3600, 0, 0, 0, 1.3]])
        self.assertEqual(candle_close_before(body, due), 1.3)

    def test_no_closed_bar_is_no_candle(self) -> None:
        due = 1_800_000_000
        self.assertIsNone(candle_close_before(bars([[due - 600, 0, 0, 0, 1.2]]), due))
        self.assertIsNone(candle_close_before("not json", due))


if __name__ == "__main__":
    unittest.main()
