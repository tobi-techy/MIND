"""Tool functions call the store. A proposal never becomes the current rule."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from prior.core.errors import PriorError
from prior.core.models import Outcome
from prior.mcp.server import handle
from prior.mcp.tools import (
    prior_get_rule,
    prior_list_cases,
    prior_propose_rule,
    prior_recall,
    prior_record_case,
)
from prior.store import Store
from tests.prior_factory import AGENT, MINT, SYMBOL, case, rule, utc

T0 = utc(2026, 11, 1, 12, 0, 0)
SKIP = {"all": [{"fact": "top10_holders_pct", "op": ">", "value": 60}]}


class ToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "prior.db"
        self.store = Store(self.path)

    def tearDown(self) -> None:
        self.store.close()
        self.dir.cleanup()

    def test_record_and_list_use_the_store(self) -> None:
        stored = prior_record_case(self.store, _case_body("case_mcp"))
        self.assertEqual(stored.id, "case_mcp")
        self.assertIsNotNone(stored.recalled)
        self.assertEqual(stored.recalled.cutoff, stored.decided_at)
        listed = prior_list_cases(self.store, agent_id=AGENT, as_of=T0)
        self.assertEqual([item.id for item in listed.items], ["case_mcp"])
        self.assertEqual(prior_list_cases(self.store, agent_id=AGENT, as_of=T0 - timedelta(seconds=1)).items, [])
        self.assertEqual(prior_list_cases(self.store, agent_id="ag_other", as_of=T0).items, [])
        self.assertEqual(self.store.get_case("case_mcp", T0).id, "case_mcp")

    def test_record_rejects_a_caller_supplied_memory(self) -> None:
        body = _case_body("case_fake")
        body["recalled"] = {"trace_id": "tr_fake", "cutoff": T0.isoformat()}
        with self.assertRaises(PriorError) as raised:
            prior_record_case(self.store, body)
        self.assertEqual(raised.exception.field, "recalled")
        self.assertIsNone(self.store.get_case("case_fake", T0))

    def test_proposal_is_not_a_current_rule(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        proposed = prior_propose_rule(self.store, _proposal("R-mcp", ("case_ev",)))
        self.assertEqual(proposed.status, "proposed")
        looked = prior_get_rule(self.store, agent_id=AGENT, rule_id="R-mcp", as_of=T0 + timedelta(hours=2))
        self.assertIsNone(looked.current_id)
        self.assertEqual(looked.versions[0].status, "proposed")
        recalled = prior_recall(
            self.store,
            agent_id=AGENT,
            snapshot={"seen_at": (T0 + timedelta(hours=2)).isoformat(), "facts": {"top10_holders_pct": 80}},
            as_of=T0 + timedelta(hours=2),
        )
        self.assertEqual(recalled.decision_hint, "proceed")
        self.assertEqual(recalled.retrieved, ())
        with self.assertRaises(PriorError) as raised:
            prior_get_rule(self.store, agent_id=AGENT, rule_id="R-mcp", as_of=T0)
        self.assertEqual(raised.exception.type, "not_found")

    def test_status_current_is_refused_and_writes_nothing(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        body = _proposal("R-nope", ("case_ev",))
        body["status"] = "current"
        with self.assertRaises(PriorError) as raised:
            prior_propose_rule(self.store, body)
        self.assertEqual(raised.exception.field, "status")
        self.assertEqual(self.store.memory_versions(T0 + timedelta(days=1)), ())
        self.assertEqual(_rule_change_count(self.path), 0)

    def test_proposal_does_not_replace_a_current_rule(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        current = rule("rv_current", T0 + timedelta(hours=1), ("case_ev",), handle="R-live")
        self.store.record_rule(current)
        prior_propose_rule(
            self.store,
            _proposal("R-live", ("case_ev",), version=2, rule_id="rv_current"),
        )
        looked = prior_get_rule(self.store, agent_id=AGENT, rule_id="R-live", as_of=T0 + timedelta(hours=2))
        self.assertEqual(looked.current_id, "rv_current")
        self.assertEqual([version.status for version in looked.versions], ["current", "proposed"])
        self.assertEqual(_rule_change_count(self.path), 0)
        recalled = prior_recall(
            self.store,
            agent_id=AGENT,
            snapshot={"seen_at": (T0 + timedelta(hours=2)).isoformat(), "facts": {"top10_holders_pct": 80}},
            as_of=T0 + timedelta(hours=2),
        )
        self.assertEqual(recalled.decision_hint, "skip")
        self.assertEqual([item.id for item in recalled.retrieved], ["rv_current"])

    def test_missing_as_of_is_an_error_and_now_is_not_used(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        with patch("prior.mcp.tools.datetime") as clock:
            clock.now.side_effect = AssertionError("as_of must not default to now")
            with self.assertRaises(PriorError) as raised:
                prior_list_cases(self.store, agent_id=AGENT)
            self.assertEqual(raised.exception.field, "as_of")
            with self.assertRaises(PriorError) as recalled:
                prior_recall(
                    self.store,
                    agent_id=AGENT,
                    snapshot={"seen_at": T0.isoformat(), "facts": {}},
                )
            self.assertEqual(recalled.exception.field, "as_of")
            with self.assertRaises(PriorError) as looked:
                prior_get_rule(self.store, agent_id=AGENT, rule_id="R-1")
            self.assertEqual(looked.exception.field, "as_of")
            clock.now.assert_not_called()

    def test_future_known_rule_is_not_recalled(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        self.store.record_rule(rule("rv_equal", T0, ("case_ev",), handle="R-eq"))
        self.store.record_rule(rule("rv_future", T0 + timedelta(days=5), ("case_ev",), handle="R-future"))
        recalled = prior_recall(
            self.store,
            agent_id=AGENT,
            snapshot={"seen_at": T0.isoformat(), "facts": {"top10_holders_pct": 80}},
            as_of=T0,
        )
        ids = [item.id for item in recalled.retrieved]
        self.assertEqual(ids, ["rv_equal"])
        self.assertTrue(all(item.known_at <= T0 for item in recalled.retrieved))
        undated = prior_recall(
            self.store,
            agent_id=AGENT,
            snapshot={
                "seen_at": T0.isoformat(),
                "facts": {"top10_holders_pct": {"value": 99, "known_at": None}},
            },
            as_of=T0,
        )
        self.assertEqual(undated.decision_hint, "proceed")
        self.assertFalse(undated.retrieved[0].matched)
        empty = prior_recall(
            self.store,
            agent_id=AGENT,
            snapshot={"seen_at": T0.isoformat(), "facts": {}},
            as_of=T0,
        )
        self.assertFalse(empty.retrieved[0].matched)

    def test_list_hides_a_future_case_and_a_future_outcome(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        self.store.record_case(case("case_later", T0 + timedelta(days=1)))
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
        listed = prior_list_cases(self.store, agent_id=AGENT, as_of=T0)
        self.assertEqual([item.id for item in listed.items], ["case_ev"])
        self.assertEqual(listed.items[0].outcome.status, "pending")
        self.assertFalse(hasattr(listed.items[0].outcome, "label"))

    def test_catch_all_condition_is_not_stored(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        body = _proposal("R-all", ("case_ev",))
        body["condition"] = {"all": [{"fact": "price_usd", "op": ">", "value": 0}]}
        with self.assertRaises(PriorError) as raised:
            prior_propose_rule(self.store, body)
        self.assertEqual(raised.exception.field, "condition")
        self.assertEqual(self.store.memory_versions(T0 + timedelta(days=1)), ())


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "prior.db"
        self.store = Store(self.path)

    def tearDown(self) -> None:
        self.store.close()
        self.dir.cleanup()

    def test_initialize_and_list_tools(self) -> None:
        opened = handle(self.store, _rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}))
        self.assertEqual(opened["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", opened["result"]["capabilities"])
        self.assertIsNone(handle(self.store, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})))
        listed = handle(self.store, _rpc("tools/list", {}))
        names = [tool["name"] for tool in listed["result"]["tools"]]
        self.assertEqual(
            names,
            ["prior_recall", "prior_record_case", "prior_list_cases", "prior_get_rule", "prior_propose_rule"],
        )

    def test_discover_names_both_eras(self) -> None:
        found = handle(
            self.store,
            _rpc(
                "server/discover",
                {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
            ),
        )
        self.assertEqual(found["result"]["supportedVersions"], ["2026-07-28", "2025-11-25"])
        self.assertEqual(found["result"]["resultType"], "complete")

    def test_call_propose_does_not_promote(self) -> None:
        prior_record_case(self.store, _case_body("case_ev"))
        response = handle(
            self.store,
            _rpc(
                "tools/call",
                {
                    "name": "prior_propose_rule",
                    "arguments": _proposal("R-wire", ("case_ev",)),
                    "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"},
                },
            ),
        )
        self.assertFalse(response["result"]["isError"])
        self.assertEqual(response["result"]["structuredContent"]["status"], "proposed")
        self.assertEqual(response["result"]["resultType"], "complete")
        refused = handle(
            self.store,
            _rpc(
                "tools/call",
                {"name": "prior_propose_rule", "arguments": {**_proposal("R-wire", ("case_ev",)), "status": "current"}},
            ),
        )
        self.assertTrue(refused["result"]["isError"])
        self.assertEqual(refused["result"]["structuredContent"]["error"]["field"], "status")
        self.assertEqual(_rule_change_count(self.path), 0)
        versions = self.store.memory_versions(T0 + timedelta(days=1))
        self.assertEqual([version.status for version in versions], ["proposed"])

    def test_missing_as_of_on_the_wire_is_an_error(self) -> None:
        response = handle(
            self.store,
            _rpc("tools/call", {"name": "prior_list_cases", "arguments": {"agent_id": AGENT}}),
        )
        self.assertTrue(response["result"]["isError"])
        self.assertEqual(response["result"]["structuredContent"]["error"]["field"], "as_of")

    def test_unsupported_modern_version(self) -> None:
        response = handle(
            self.store,
            _rpc(
                "tools/list",
                {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}},
            ),
        )
        self.assertEqual(response["error"]["code"], -32022)
        self.assertIn("2026-07-28", response["error"]["data"]["supported"])


def _case_body(case_id: str) -> dict:
    row = case(case_id, T0)
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "action": row.action,
        "instrument": {"mint": MINT, "symbol": SYMBOL, "venue": "fixture"},
        "decided_at": row.decided_at.isoformat(),
        "snapshot": {"seen_at": row.snapshot.seen_at.isoformat(), "facts": {"top10_holders_pct": 80}},
        "recorded_at": row.recorded_at.isoformat(),
        "known_at": row.known_at.isoformat(),
        "synthetic": True,
        "reasoning": "Synthetic fixture. Not a real token.",
    }


def _proposal(handle: str, evidence: tuple[str, ...], *, version: int = 1, rule_id: str | None = None) -> dict:
    when = (T0 + timedelta(hours=1)).isoformat()
    body = {
        "agent_id": AGENT,
        "handle": handle,
        "condition": SKIP,
        "effect": {"type": "skip"},
        "text": "Synthetic proposal. Not a market rule.",
        "evidence": list(evidence),
        "known_at": when,
        "valid_from": when,
        "synthetic": True,
        "version": version,
    }
    if rule_id is not None:
        body["rule_id"] = rule_id
    return body


def _rpc(method: str, params: dict, request_id: int = 1) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})


def _rule_change_count(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM rule_changes").fetchone()[0])
    finally:
        conn.close()


if __name__ == "__main__":
    unittest.main()
