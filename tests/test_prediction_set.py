"""Prediction cases: one per resolved market, drawn on every category the source is asked for.

The cache is a real directory of json files, so the test exercises the same read path a
rebuild takes over a warm cache, including the per-category pagination and the history
lookups that decide whether a market has a price at the decision instant.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from evals.build import Cache, _history_path, prediction_items

RESOLVE = "2026-11-20T12:00:00Z"
OPENED = "2026-10-01T00:00:00Z"
CLOSE = "2026-11-20T13:00:00Z"


def epoch(value: str):
    from evals.build import _epoch

    return _epoch(value)


def market(name: str, *, result: str = "yes", opened: str = OPENED, resolve: str = RESOLVE, token: str | None = None):
    return {
        "marketId": f"POLY-{name}",
        "title": name,
        "status": "closed",
        "result": result,
        "openTime": opened,
        "closeTime": CLOSE,
        "resolveAt": resolve,
        "clobTokenIds": [token or f"tok-{name}"],
        "provider": "polymarket",
        "rulesPrimary": f"{name} resolves",
    }


def history_name(token: str) -> str:
    return _history_path(token, epoch(RESOLVE) - timedelta(hours=24))


def hourly(token: str, *, count: int = 30, price: float = 0.42):
    decided = epoch(RESOLVE) - timedelta(hours=24)
    return {
        "history": [
            {"t": int((decided - timedelta(hours=count - index)).timestamp()), "p": price}
            for index in range(count)
        ]
    }


class PredictionSetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def write(self, name: str, body: dict) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body), encoding="utf-8")

    def page(self, category: str, markets: list[dict]) -> None:
        self.write(
            f"events/category-p0.json".replace("category", category),
            {
                "data": [
                    {
                        "eventId": f"ev-{category}",
                        "category": category,
                        "metadata": {"slug": f"{category}-event", "title": f"{category} event"},
                        "markets": markets,
                    }
                ],
                "pagination": {"hasNext": False},
            },
        )

    def build(self, categories: list[str]):
        return prediction_items(Cache(self.root), categories=categories)

    def test_every_requested_category_contributes_a_case(self) -> None:
        self.page("crypto", [market("yes-crypto")])
        self.page("sports", [market("yes-sports", result="no")])
        for token in ("tok-yes-crypto", "tok-yes-sports"):
            self.write(history_name(token), hourly(token))

        items, notes = self.build(["crypto", "sports"])

        self.assertEqual([item.case.instrument.market_id for item in items], ["POLY-yes-crypto", "POLY-yes-sports"])
        self.assertEqual({item.case.snapshot.facts["category"] for item in items}, {"crypto", "sports"})
        self.assertIn("categories queried: crypto, sports", notes)
        self.assertIn("cases by event category: crypto: 1, sports: 1", notes)

    def test_a_case_is_decided_24h_before_it_resolves_and_sees_only_earlier_prices(self) -> None:
        self.page("crypto", [market("yes-crypto")])
        self.write(history_name("tok-yes-crypto"), hourly("tok-yes-crypto"))

        (item,), _ = self.build(["crypto"])
        case = item.case

        self.assertEqual(case.decided_at, epoch(RESOLVE) - timedelta(hours=24))
        self.assertLessEqual(case.snapshot.seen_at, case.decided_at)
        self.assertEqual(case.snapshot.facts["price_history_points_7d"], 30)
        self.assertEqual(case.snapshot.facts["implied_probability"], 0.42)
        self.assertEqual(case.snapshot.facts["implied_probability_24h_ago"], 0.42)
        self.assertEqual(item.readings[0].resolution, "yes")

    def test_a_market_without_a_price_series_is_dropped_and_named(self) -> None:
        self.page("crypto", [market("yes-priced"), market("no-series")])
        self.write(history_name("tok-yes-priced"), hourly("tok-yes-priced"))
        self.write(history_name("tok-no-series"), {"history": []})

        items, notes = self.build(["crypto"])

        self.assertEqual([item.case.instrument.market_id for item in items], ["POLY-yes-priced"])
        self.assertIn("thin_price_history: 1", notes)

    def test_a_market_that_opened_after_the_cutoff_is_dropped_and_named(self) -> None:
        late = (epoch(RESOLVE) - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.page("crypto", [market("yes-priced"), market("opened-late", opened=late)])
        self.write(history_name("tok-yes-priced"), hourly("tok-yes-priced"))
        self.write(history_name("tok-opened-late"), hourly("tok-opened-late"))

        items, notes = self.build(["crypto"])

        self.assertEqual([item.case.instrument.market_id for item in items], ["POLY-yes-priced"])
        self.assertIn("opened_after_cutoff: 1", notes)

    def test_a_market_still_open_or_without_a_result_is_not_a_candidate(self) -> None:
        self.page(
            "crypto",
            [
                market("yes-priced"),
                {**market("still-open"), "status": "open"},
                {**market("no-result"), "result": None},
            ],
        )
        self.write(history_name("tok-yes-priced"), hourly("tok-yes-priced"))

        items, notes = self.build(["crypto"])

        self.assertEqual([item.case.instrument.market_id for item in items], ["POLY-yes-priced"])
        self.assertNotIn("thin_price_history: 1", notes)


if __name__ == "__main__":
    unittest.main()
