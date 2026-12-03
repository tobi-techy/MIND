import unittest
from datetime import datetime, timedelta, timezone

from prior.adapters.horizons import read_horizons

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _candle(open_time: datetime, close: float) -> dict[str, object]:
    return {"open_time": open_time, "close": close}


class HorizonReadTests(unittest.TestCase):
    def test_future_horizons_stay_unread(self) -> None:
        readings = read_horizons(
            decided_at=T0,
            fetched_at=T0 + timedelta(minutes=5),
            candles=[_candle(T0, 1.0), _candle(T0 + timedelta(hours=1), 2.0)],
            now_price=9.0,
        )
        self.assertEqual([item["status"] for item in readings], ["pending", "pending", "pending"])
        self.assertTrue(all(item["price_usd"] is None for item in readings))
        self.assertTrue(all(item["known_at"] == T0 + timedelta(minutes=5) for item in readings))

    def test_late_read_uses_the_due_candle_not_one_now_price(self) -> None:
        candles = [
            _candle(T0 + timedelta(hours=1), 1.1),
            _candle(T0 + timedelta(hours=6), 1.6),
            _candle(T0 + timedelta(hours=24), 2.4),
        ]
        readings = read_horizons(
            decided_at=T0,
            fetched_at=T0 + timedelta(hours=30),
            candles=candles,
            now_price=9.0,
        )
        self.assertEqual([item["price_usd"] for item in readings], [1.1, 1.6, 2.4])
        self.assertTrue(all(item["status"] == "candle" for item in readings))
        self.assertNotIn(9.0, [item["price_usd"] for item in readings])
        self.assertTrue(all(item["known_at"] == T0 + timedelta(hours=30) for item in readings))

    def test_missing_candle_is_late_and_not_the_now_price(self) -> None:
        readings = read_horizons(
            decided_at=T0,
            fetched_at=T0 + timedelta(hours=30),
            candles=[_candle(T0 + timedelta(hours=2), 4.0)],
            now_price=9.0,
        )
        self.assertEqual([item["status"] for item in readings], ["late", "late", "late"])
        self.assertTrue(all(item["price_usd"] is None and item["late"] for item in readings))
        self.assertNotIn(9.0, [item["price_usd"] for item in readings])


if __name__ == "__main__":
    unittest.main()
