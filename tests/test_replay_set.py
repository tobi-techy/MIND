"""The frozen replay set: every case names a public source, and every fact is read at or before its decision."""

from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path

from evals.set import ReplaySet, load
from prior.core.time import as_utc

DATASET = Path(__file__).resolve().parents[1] / "evals" / "dataset.json"
HORIZONS = ("1h", "6h", "24h", "7d")
PRIMARY = "24h"


class FrozenSetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.frozen = load(DATASET)

    def test_the_set_is_named_and_holds_both_kinds(self):
        self.assertTrue(self.frozen.name.startswith("Prior replay set"))
        kinds = {item.case.kind for item in self.frozen.items}
        self.assertEqual(kinds, {"spot", "prediction"})
        self.assertGreater(len(self.frozen.items), 10, "a benchmark set is more than a handful of cases")

    def test_every_case_names_a_decision_and_an_outcome_source_by_public_url(self):
        for item in self.frozen.items:
            decision = [s for s in item.sources if s.used_for == "decision"]
            outcome = [s for s in item.sources if s.used_for == "outcome"]
            self.assertTrue(decision, f"{item.case.id} has no decision source")
            self.assertTrue(outcome, f"{item.case.id} has no outcome source")
            for source in item.sources:
                self.assertTrue(
                    source.url.startswith("https://") or source.url.startswith("http://"),
                    f"{item.case.id} source {source.kind} is not a public url",
                )
                self.assertIsInstance(source.observed_at, datetime)
                self.assertIsInstance(source.fetched_at, datetime)

    def test_decision_sources_are_observed_at_or_before_the_decision(self):
        for item in self.frozen.items:
            decided = as_utc(item.case.decided_at)
            for source in item.sources:
                if source.used_for == "decision":
                    self.assertLessEqual(as_utc(source.observed_at), decided, f"{item.case.id} {source.kind}")
                else:
                    self.assertGreater(as_utc(source.observed_at), decided, f"{item.case.id} {source.kind}")

    def test_every_outcome_source_is_published_by_the_last_reading(self):
        for item in self.frozen.items:
            settled = max(as_utc(reading.known_at) for reading in item.readings)
            for source in item.sources:
                if source.used_for == "outcome":
                    self.assertLessEqual(as_utc(source.observed_at), settled, f"{item.case.id} {source.kind}")

    def test_every_spot_case_reads_its_primary_horizon_and_names_any_gap(self):
        spot = tuple(item for item in self.frozen.items if item.case.kind == "spot")
        self.assertTrue(spot)
        for item in spot:
            horizons = tuple(reading.horizon for reading in item.readings)
            self.assertEqual(horizons, tuple(h for h in HORIZONS if h in horizons), f"{item.case.id} is out of order")
            self.assertIn(PRIMARY, horizons, f"{item.case.id} has no primary read")
            self.assertEqual(item.case.action, "buy")
            self.assertIsNotNone(item.execution, f"{item.case.id} has no paper execution")
            self.assertEqual(item.case.snapshot.facts["execution"], "paper")
        full = sum(1 for item in spot if len(item.readings) == len(HORIZONS))
        self.assertGreater(full, len(spot) // 2, "most spot cases should reach their last horizon")
        self.assertTrue(
            any(note.startswith("readings:") for note in self.frozen.notes), "a short series must be named"
        )

    def test_every_prediction_case_settles_on_its_resolution_reading(self):
        prediction = tuple(item for item in self.frozen.items if item.case.kind == "prediction")
        self.assertTrue(prediction)
        for item in prediction:
            (reading,) = item.readings
            self.assertEqual(reading.horizon, "resolution")
            self.assertEqual(reading.status, "settled")
            self.assertIn(reading.resolution, ("yes", "no"))
            self.assertEqual(item.case.action, "bet_yes")
            self.assertIsNotNone(item.case.size)

    def test_the_set_carries_the_coingecko_attribution(self):
        self.assertIn("Coingecko", self.frozen.attribution)
        self.assertTrue(any("Coingecko" in note for note in self.frozen.notes), "the set widens no claim it cannot source")

    def test_the_frozen_file_holds_the_same_cases_on_a_second_read(self):
        again: ReplaySet = load(DATASET)
        self.assertEqual(again.case_ids, self.frozen.case_ids)
        self.assertEqual(again.built_at, self.frozen.built_at)


if __name__ == "__main__":
    unittest.main()
