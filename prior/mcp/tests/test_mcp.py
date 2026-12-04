"""MCP-lite over a local SQLite file. The clock is frozen. Fixtures are synthetic."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mcp import Client

from prior.core.models import Outcome
from prior.core.time import format_utc
from prior.mcp import TOOL_NAMES, build_server
from prior.mcp.server import Clock
from prior.store import Store
from tests.prior_factory import AGENT, case, rule

T0 = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


class Frozen(Clock):
    def __init__(self, when: datetime) -> None:
        self.when = when
        self.calls = 0

    def now(self) -> datetime:
        self.calls += 1
        return self.when


class McpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.dir.name) / "prior.db")
        self.clock = Frozen(T0)
        self.server = build_server(self.store, self.clock)
        self.store.record_case(case("case_ev", T0 - timedelta(days=1)))

    def tearDown(self) -> None:
        self.store.close()
        self.dir.cleanup()

    def test_tool_list_is_exactly_the_spec(self) -> None:
        listed = asyncio.run(self._list_tools())
        self.assertEqual(listed, list(TOOL_NAMES))

    def test_future_known_rule_is_not_recalled(self) -> None:
        self.store.record_rule(rule("rv_now", T0, ("case_ev",), handle="R-now"))
        self.store.record_rule(rule("rv_future", T0 + timedelta(days=5), ("case_ev",), handle="R-future"))
        body = asyncio.run(
            self._call(
                "prior_recall",
                {
                    "agent_id": AGENT,
                    "as_of": format_utc(T0),
                    "seen_at": format_utc(T0),
                    "facts": {"top10_holders_pct": 90},
                },
            )
        )
        ids = [item["id"] for item in body["retrieved"]]
        self.assertIn("rv_now", ids)
        self.assertNotIn("rv_future", ids)
        self.assertTrue(all(item["known_at"] <= format_utc(T0) for item in body["retrieved"]))
        self.assertEqual(self.clock.calls, 0)

    def test_equal_known_at_stays_eligible(self) -> None:
        self.store.record_rule(rule("rv_equal", T0, ("case_ev",), handle="R-eq"))
        body = asyncio.run(
            self._call(
                "prior_recall",
                {
                    "agent_id": AGENT,
                    "as_of": format_utc(T0),
                    "seen_at": format_utc(T0),
                    "facts": {"top10_holders_pct": 90},
                },
            )
        )
        self.assertEqual([item["id"] for item in body["retrieved"]], ["rv_equal"])

    def test_missing_fact_does_not_match(self) -> None:
        self.store.record_rule(rule("rv_skip", T0 - timedelta(hours=1), ("case_ev",)))
        body = asyncio.run(
            self._call(
                "prior_recall",
                {
                    "agent_id": AGENT,
                    "as_of": format_utc(T0),
                    "seen_at": format_utc(T0),
                    "facts": {},
                },
            )
        )
        self.assertEqual(body["decision_hint"], "proceed")
        self.assertFalse(body["retrieved"][0]["matched"])
        undated = asyncio.run(
            self._call(
                "prior_recall",
                {
                    "agent_id": AGENT,
                    "as_of": format_utc(T0),
                    "seen_at": format_utc(T0),
                    "facts": {"top10_holders_pct": {"value": 99, "known_at": None}},
                },
            )
        )
        self.assertFalse(undated["retrieved"][0]["matched"])
        self.assertEqual(undated["decision_hint"], "proceed")

    def test_missing_as_of_is_an_error(self) -> None:
        error = asyncio.run(
            self._error(
                "prior_list_cases",
                {"agent_id": AGENT},
            )
        )
        self.assertIn("as_of", error)
        self.assertEqual(self.clock.calls, 0)

    def test_list_and_get_hide_a_future_rule_and_a_future_outcome(self) -> None:
        self.store.record_case(case("case_later", T0 + timedelta(days=1)))
        self.store.record_rule(rule("rv_future", T0 + timedelta(days=2), ("case_ev",), handle="R-future"))
        self.store.record_outcome(
            Outcome(
                case_id="case_ev",
                version=1,
                settled_at=T0 + timedelta(days=1),
                label="loss",
                known_at=T0 + timedelta(days=1),
                synthetic=True,
                inputs=("case_ev",),
            )
        )
        listed = asyncio.run(self._call("prior_list_cases", {"agent_id": AGENT, "as_of": format_utc(T0)}))
        self.assertEqual([row["id"] for row in listed["cases"]], ["case_ev"])
        self.assertEqual(listed["cases"][0]["outcome"]["status"], "pending")
        self.assertNotIn("label", listed["cases"][0]["outcome"])
        missing = asyncio.run(self._error("prior_get_rule", {"agent_id": AGENT, "handle": "R-future", "as_of": format_utc(T0)}))
        self.assertIn("not_found", missing)
        self.assertNotIn("R-future", missing)

    def test_propose_does_not_promote(self) -> None:
        when = format_utc(T0)
        proposed = asyncio.run(
            self._call(
                "prior_propose_rule",
                {
                    "agent_id": AGENT,
                    "handle": "R-prop",
                    "text": "Synthetic proposal. Not a market rule.",
                    "condition": {"all": [{"fact": "top10_holders_pct", "op": ">", "value": 60}]},
                    "effect": {"type": "skip"},
                    "evidence": ["case_ev"],
                    "known_at": when,
                    "valid_from": when,
                    "synthetic": True,
                },
            )
        )
        self.assertEqual(proposed["status"], "proposed")
        recalled = asyncio.run(
            self._call(
                "prior_recall",
                {
                    "agent_id": AGENT,
                    "as_of": when,
                    "seen_at": when,
                    "facts": {"top10_holders_pct": 90},
                },
            )
        )
        self.assertEqual(recalled["rules"], [])
        visible = asyncio.run(self._call("prior_get_rule", {"agent_id": AGENT, "handle": "R-prop", "as_of": when}))
        self.assertEqual([row["status"] for row in visible["versions"]], ["proposed"])

    def test_record_uses_the_fake_clock_and_not_a_key(self) -> None:
        body = asyncio.run(
            self._call(
                "prior_record_case",
                {
                    "agent_id": AGENT,
                    "action": "skip",
                    "mint": "fixture-mint",
                    "symbol": "FIXTURE",
                    "decided_at": format_utc(T0 - timedelta(hours=1)),
                    "seen_at": format_utc(T0 - timedelta(hours=1, seconds=1)),
                    "known_at": format_utc(T0 - timedelta(hours=1)),
                    "synthetic": True,
                    "facts": {},
                    "case_id": "case_mcp",
                },
            )
        )
        self.assertEqual(body["recorded_at"], format_utc(T0))
        self.assertEqual(self.clock.calls, 1)
        self.assertNotIn("pr_live_", str(body))
        self.assertNotIn("pr_test_", str(body))

    async def _list_tools(self) -> list[str]:
        async with Client(self.server, raise_exceptions=True) as client:
            result = await client.list_tools()
            return [tool.name for tool in result.tools]

    async def _call(self, name: str, arguments: dict) -> dict:
        async with Client(self.server, raise_exceptions=True) as client:
            result = await client.call_tool(name, arguments)
            self.assertFalse(result.is_error, result.content)
            return result.structured_content

    async def _error(self, name: str, arguments: dict) -> str:
        async with Client(self.server, raise_exceptions=True) as client:
            result = await client.call_tool(name, arguments)
            self.assertTrue(result.is_error)
            return result.content[0].text
