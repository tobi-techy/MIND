"""The arm is the case's own field. Five arms, one name set, one order."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from prior import Prior
from prior.cli.main import _arms
from prior.core.errors import PriorError as CorePriorError
from prior.sdk.errors import PriorError
from prior.services.evals import (
    ARMS,
    BASELINE,
    CONTROL_ARMS,
    TREATMENT,
    TREATMENT_ARMS,
)
from prior.store.sqlite import Store
from tests.prior_factory import AGENT, MINT, SYMBOL, case, utc

WHEN = utc(2026, 12, 1, 12, 0, 0)


class ArmTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "prior.db"

    def test_the_five_arms_have_one_order(self) -> None:
        self.assertEqual(
            ARMS,
            ("no_memory", "raw_notes", "rules_no_checkback", "prior", "shuffled"),
        )
        self.assertEqual(BASELINE, "no_memory")
        self.assertEqual(TREATMENT, "prior")
        self.assertEqual(CONTROL_ARMS, ("raw_notes", "rules_no_checkback"))
        self.assertEqual(TREATMENT_ARMS, ("prior", "shuffled"))

    def test_a_case_keeps_the_arm_it_was_recorded_under(self) -> None:
        store = Store(self.path)
        self.addCleanup(store.close)
        for index, arm in enumerate(ARMS):
            item = case(f"case_{arm}", WHEN + timedelta(hours=index)).model_copy(update={"arm": arm})
            store.record_case(item)
            self.assertEqual(store.get_case(item.id, WHEN + timedelta(days=1)).arm, arm)
        plain = case("case_plain", WHEN + timedelta(days=2))
        store.record_case(plain)
        self.assertIsNone(store.get_case(plain.id, WHEN + timedelta(days=3)).arm)

    def test_the_client_records_the_arm_it_is_given(self) -> None:
        store = Prior.local(self.path)
        self.addCleanup(store.close)
        receipt = store.record(
            "skip",
            agent_id=AGENT,
            synthetic=True,
            instrument={"mint": MINT, "symbol": SYMBOL, "venue": "fixture"},
            facts={"top10_holders_pct": 80, "price_usd": 1, "sol_price_usd": 100},
            reasoning="Synthetic fixture. Not a real token.",
            size_usd=50.0,
            kind="spot",
            arm="shuffled",
            seen_at=WHEN,
            decided_at=WHEN,
            recorded_at=WHEN + timedelta(seconds=1),
        )
        self.assertTrue(receipt.accepted, receipt.error)
        self.assertEqual(receipt.arm, "shuffled")
        self.assertEqual(store.cases.show(receipt.id, as_of=WHEN + timedelta(days=1)).arm, "shuffled")

    def test_an_arm_inside_the_snapshot_is_refused(self) -> None:
        store = Store(self.path)
        self.addCleanup(store.close)
        with self.assertRaises(CorePriorError) as raised:
            store.record_case(case("case_sneaky", WHEN, facts={"arm": "prior"}))
        self.assertEqual(raised.exception.type, "invalid_request")
        self.assertEqual(raised.exception.field, "arm")

    def test_the_client_refuses_an_empty_or_non_string_arm(self) -> None:
        store = Prior.local(self.path)
        self.addCleanup(store.close)
        for bad in ("", 3, ["prior"]):
            receipt = store.record(
                "buy",
                agent_id=AGENT,
                synthetic=True,
                instrument={"mint": MINT, "symbol": SYMBOL, "venue": "fixture"},
                facts={"price_usd": 1, "sol_price_usd": 100},
                size_usd=50.0,
                kind="spot",
                arm=bad,
                seen_at=WHEN,
                decided_at=WHEN,
                recorded_at=WHEN + timedelta(seconds=1),
            )
            self.assertFalse(receipt.accepted)
            self.assertIn("arm", receipt.error or "")
            self.assertEqual(store.cases(as_of=WHEN + timedelta(days=1)), ())

    def test_the_cli_arms_flag_names_arms(self) -> None:
        self.assertEqual(_arms(None), ARMS)
        self.assertEqual(_arms("prior, no_memory"), ("prior", "no_memory"))
        self.assertEqual(_arms(" , "), ARMS)
        with self.assertRaises(PriorError) as raised:
            _arms("oracle")
        self.assertIn("oracle", str(raised.exception))
