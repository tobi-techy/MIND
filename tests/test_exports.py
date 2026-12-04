"""One package. `Prior` is the client, `PriorStore` the local facade behind the same name."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import prior
from prior import Prior, PriorStore
from prior.sdk.client import Prior as Client
from prior.sdk.models import RecordedCase
from prior.sdk.spine import open_local
from prior.store.sqlite import Store
from tests.prior_factory import AGENT, MINT, SYMBOL, case, outcome, utc

WHEN = utc(2026, 12, 1, 12, 0, 0)


class ExportTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "prior.db"

    def test_package_exports_the_public_names(self) -> None:
        self.assertEqual(
            sorted(prior.__all__),
            [
                "Case",
                "LookaheadAudit",
                "Outcome",
                "Prior",
                "PriorError",
                "PriorStore",
                "RuleVersion",
                "Snapshot",
                "Subject",
            ],
        )
        for name in prior.__all__:
            self.assertIsNotNone(getattr(prior, name), name)

    def test_prior_is_the_client(self) -> None:
        client = Prior(api_key="fixture-key", agent_id=AGENT)
        self.assertIsInstance(client, Client)
        self.assertNotIsInstance(client, PriorStore)
        self.assertEqual(client.agent_id, AGENT)

    def test_prior_local_opens_the_store_facade(self) -> None:
        store = Prior.local(self.path)
        self.addCleanup(store.close)
        self.assertIsInstance(store, PriorStore)
        self.assertEqual(store.record(case("case_local", WHEN)).id, "case_local")
        self.assertEqual(store.cases.show("case_local", as_of=WHEN).id, "case_local")

    def test_a_store_passed_first_comes_back_as_the_facade(self) -> None:
        raw = Store(self.path)
        self.addCleanup(raw.close)
        facade = Prior(raw)
        self.assertIsInstance(facade, PriorStore)
        self.assertIs(Prior(facade), facade)
        facade.record(case("case_wrapped", WHEN))
        self.assertEqual(raw.get_case("case_wrapped", WHEN).id, "case_wrapped")

    def test_the_facade_answers_store_shaped_and_spec_shaped_calls(self) -> None:
        store = Prior.local(self.path)
        self.addCleanup(store.close)
        store.record(case("case_spec", WHEN))
        store.record_outcome(outcome("case_spec", WHEN + timedelta(hours=25)))
        self.assertEqual([item.case_id for item in store.outcomes(WHEN + timedelta(days=2))], ["case_spec"])
        receipt = store.record(
            "buy",
            agent_id=AGENT,
            synthetic=True,
            instrument={"mint": MINT, "symbol": SYMBOL, "venue": "fixture"},
            facts={"top10_holders_pct": 70, "price_usd": 1, "sol_price_usd": 100},
            reasoning="Synthetic fixture. Not a real token.",
            size_usd=100.0,
            kind="spot",
            arm="prior",
            seen_at=WHEN,
            decided_at=WHEN,
            recorded_at=WHEN + timedelta(seconds=1),
        )
        self.assertIsInstance(receipt, RecordedCase)
        self.assertTrue(receipt.accepted, receipt.error)
        self.assertEqual(receipt.arm, "prior")
        self.assertEqual(len(store.cases(as_of=WHEN + timedelta(days=2))), 2)

    def test_closing_twice_is_harmless(self) -> None:
        store = PriorStore.local(self.path)
        store.record(case("case_close", WHEN))
        store.close()
        store.close()

    def test_the_spine_and_the_mcp_tools_still_import(self) -> None:
        from prior.mcp import tools
        from prior.services.consolidate import consolidate
        from prior.services.evals import walk_forward

        self.assertTrue(callable(tools.call_tool))
        self.assertTrue(callable(consolidate))
        self.assertTrue(callable(walk_forward))
        port = open_local(str(self.path))
        self.addCleanup(port.close)
        self.assertTrue(callable(port.list_cases))
