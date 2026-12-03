import unittest
from datetime import datetime, timedelta, timezone

from prior.checklist.filter import point_in_time_filter

T0 = datetime(2025, 6, 1, tzinfo=timezone.utc)


class PointInTimeFilterTests(unittest.TestCase):
    def test_excludes_outcome_known_after_decision_time(self) -> None:
        early = {"id": "early", "outcome_known_time": T0 - timedelta(days=1)}
        same = {"id": "same", "outcome_known_time": T0}
        late = {"id": "late", "outcome_known_time": T0 + timedelta(seconds=1)}
        pending = {"id": "pending", "outcome_known_time": None}
        missing = {"id": "missing"}

        kept = point_in_time_filter([early, same, late, pending, missing], T0)
        self.assertEqual([item["id"] for item in kept], ["early", "same"])

    def test_accepts_iso_strings_and_keeps_order(self) -> None:
        items = [
            {"id": "a", "outcome_known_time": "2025-05-01T00:00:00Z"},
            {"id": "b", "outcome_known_time": "2025-08-01T00:00:00Z"},
            {"id": "c", "outcome_known_time": "2025-06-01T00:00:00Z"},
        ]
        kept = point_in_time_filter(items, "2025-06-01T00:00:00Z")
        self.assertEqual([item["id"] for item in kept], ["a", "c"])

    def test_bad_decision_time_fails_on_an_empty_list(self) -> None:
        with self.assertRaises(ValueError):
            point_in_time_filter([], "not-a-time")
        with self.assertRaises(ValueError):
            point_in_time_filter([], None)
        with self.assertRaises(ValueError):
            point_in_time_filter([], 1_750_000_000)

    def test_does_not_mutate_input(self) -> None:
        items = [{"id": "late", "outcome_known_time": T0 + timedelta(days=1)}]
        point_in_time_filter(items, T0)
        self.assertEqual(len(items), 1)


if __name__ == "__main__":
    unittest.main()
