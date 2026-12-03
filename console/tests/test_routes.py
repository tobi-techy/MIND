import json
from datetime import datetime, timezone

import unittest

from console.client import ConsoleClient
from console.models import ApiErrorBody, CaseFilters, MemoryFilters, ReadQuery
from console.routes import load_case, load_cases, load_eval_summary, load_keys, load_memory
from console.views import View, ViewStatus

AS_OF = datetime(2026, 11, 30, tzinfo=timezone.utc)
KEY = "pr_test_fixture"


def case_body():
    return {
        "id": "case_fixture",
        "agent_id": "ag_fixture",
        "env": "test",
        "kind": "spot",
        "action": "skip",
        "instrument": {"chain": "solana", "venue": "jupiter", "symbol": "FIXTURE"},
        "decided_at": "2026-11-30T00:00:00Z",
        "snapshot": {"seen_at": "2026-11-30T00:00:00Z", "facts": {}},
        "recorded_at": "2026-11-30T00:00:01Z",
    }


class FakeTransport:
    def __init__(self, status=200, body=b"{}"):
        self.status = status
        self.body = body
        self.calls = []

    def send(self, method, url, headers, timeout):
        self.calls.append(url)
        return self.status, self.body


def http(status=200, body=b"{}"):
    transport = FakeTransport(status, body)
    return ConsoleClient(KEY, "http://localhost", transport=transport), transport


class RouteTests(unittest.TestCase):
    def test_loading_is_data_and_rejects_a_payload(self):
        loading = View.loading()
        self.assertEqual(
            loading.model_dump(mode="json"),
            {"status": "loading", "data": None, "error": None},
        )
        with self.assertRaises(ValueError):
            View(status=ViewStatus.loading, data={"items": []})
        with self.assertRaises(ValueError):
            View(status=ViewStatus.ready)
        with self.assertRaises(ValueError):
            View(status=ViewStatus.error)
        with self.assertRaises(ValueError):
            View(status=ViewStatus.empty, error=ApiErrorBody(type="not_found", message="missing"))

    def test_empty_ready_and_error_for_each_list(self):
        empty_page = json.dumps({"items": [], "next_cursor": None}).encode()
        ready_page = json.dumps({"items": [case_body()], "next_cursor": "cur_next"}).encode()
        query = ReadQuery(as_of=AS_OF, subject="sub_fixture")
        client, transport = http(body=empty_page)
        screen = load_cases(client, query)
        self.assertEqual(screen.status, ViewStatus.empty)
        self.assertEqual(screen.data.items, [])
        self.assertIn("as_of=2026-11-30T00%3A00%3A00Z", transport.calls[0])
        self.assertIn("subject=sub_fixture", transport.calls[0])

        client, transport = http(body=ready_page)
        screen = load_cases(client, ReadQuery(as_of=AS_OF))
        self.assertEqual(screen.status, ViewStatus.ready)
        self.assertEqual(screen.data.items[0].id, "case_fixture")
        self.assertEqual(screen.data.next_cursor, "cur_next")
        self.assertNotIn("subject=", transport.calls[0])

        client, _transport = http(status=403, body=json.dumps(
            {"error": {"type": "forbidden_scope", "message": "read required", "field": None}}
        ).encode())
        screen = load_cases(client, ReadQuery(as_of=AS_OF))
        self.assertEqual(screen.status, ViewStatus.error)
        self.assertIsNone(screen.data)
        self.assertEqual(screen.error.type, "forbidden_scope")
        self.assertEqual(screen.error.message, "read required")

    def test_one_case_is_ready_or_error_never_empty(self):
        client, transport = http(body=json.dumps(case_body()).encode())
        screen = load_case(client, ReadQuery(as_of=AS_OF, subject="sub_fixture"), "case_fixture")
        self.assertEqual(screen.status, ViewStatus.ready)
        self.assertNotIn("subject=", transport.calls[0])
        self.assertIn("as_of=", transport.calls[0])
        client, _transport = http(status=404, body=b"")
        missing = load_case(client, ReadQuery(as_of=AS_OF), "case_missing")
        self.assertEqual(missing.status, ViewStatus.error)
        self.assertEqual(missing.error.type, "not_found")

    def test_memory_subject_conflict_does_not_call(self):
        client, transport = http()
        with self.assertRaises(ValueError):
            load_memory(
                client,
                ReadQuery(as_of=AS_OF, subject="sub_a"),
                MemoryFilters(subject="sub_b"),
            )
        self.assertEqual(transport.calls, [])
        client, transport = http(body=json.dumps({"items": [], "next_cursor": None}).encode())
        screen = load_memory(client, ReadQuery(as_of=AS_OF), MemoryFilters(status="current"))
        self.assertEqual(screen.status, ViewStatus.empty)
        self.assertIn("as_of=", transport.calls[0])
        self.assertIn("status=current", transport.calls[0])

    def test_eval_summary_empty_and_ready(self):
        client, transport = http(body=json.dumps({"id": "ev_fixture"}).encode())
        screen = load_eval_summary(client, ReadQuery(as_of=AS_OF, subject="sub_fixture"))
        self.assertEqual(screen.status, ViewStatus.empty)
        self.assertEqual(screen.data.id, "ev_fixture")
        self.assertNotIn("subject=", transport.calls[0])
        self.assertTrue(transport.calls[0].split("?")[0].endswith("/evals/latest"))
        body = {
            "id": "ev_fixture",
            "dataset": "ds_fixture",
            "arms": [{"name": "prior", "metrics": {}}],
            "disagreements": [{"case_id": "case_fixture", "label": "loss", "arms": {"prior": "skip"}}],
        }
        client, transport = http(body=json.dumps(body).encode())
        screen = load_eval_summary(client, ReadQuery(as_of=AS_OF), "ev_fixture")
        self.assertEqual(screen.status, ViewStatus.ready)
        self.assertEqual(screen.data.arms[0].name, "prior")
        self.assertIn("/evals/ev_fixture?", transport.calls[0])
        self.assertIn("as_of=", transport.calls[0])

    def test_keys_ignore_subject_and_empty(self):
        client, transport = http(body=json.dumps({"items": [], "next_cursor": None}).encode())
        screen = load_keys(client, ReadQuery(as_of=AS_OF, subject="sub_fixture"))
        self.assertEqual(screen.status, ViewStatus.empty)
        self.assertNotIn("subject=", transport.calls[0])
        self.assertIn("as_of=", transport.calls[0])
        body = {
            "items": [{
                "id": "key_fixture",
                "name": "fixture",
                "prefix": "pr_test_fix",
                "env": "test",
                "scopes": ["read"],
                "secret": "pr_test_should_not_stick",
            }],
            "next_cursor": None,
        }
        client, _transport = http(body=json.dumps(body).encode())
        screen = load_keys(client, ReadQuery(as_of=AS_OF))
        self.assertEqual(screen.status, ViewStatus.ready)
        dumped = screen.data.items[0].model_dump()
        self.assertNotIn("secret", dumped)
        self.assertEqual(dumped["prefix"], "pr_test_fix")

    def test_case_filters_disagreeing_subject(self):
        client, transport = http()
        with self.assertRaises(ValueError):
            load_cases(
                client,
                ReadQuery(as_of=AS_OF, subject="sub_a"),
                CaseFilters(subject="sub_b", needs_review=True),
            )
        self.assertEqual(transport.calls, [])


if __name__ == "__main__":
    unittest.main()
