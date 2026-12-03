import inspect
import json
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import unittest

from console.client import (
    DEFAULT_BASE_URL,
    ApiError,
    ConsoleClient,
    TransportError,
    UrllibTransport,
    build_query,
    is_public_read,
)
from console.models import CaseFilters, MemoryFilters

AS_OF = datetime(2026, 11, 30, tzinfo=timezone.utc)
AS_OF_TEXT = "2026-11-30T00:00:00Z"
KEY = "pr_test_fixture"


def case_body():
    return {
        "id": "case_fixture",
        "agent_id": "ag_fixture",
        "env": "test",
        "kind": "spot",
        "action": "skip",
        "instrument": {"chain": "solana", "venue": "jupiter", "symbol": "FIXTURE"},
        "decided_at": "2026-12-01T00:00:00Z",
        "snapshot": {"seen_at": "2026-12-01T00:00:00Z", "facts": {}},
        "recorded_at": "2026-12-01T00:00:01Z",
    }


class FakeTransport:
    def __init__(self, status=200, body=b"{}"):
        self.status = status
        self.body = body
        self.calls = []

    def send(self, method, url, headers, timeout):
        self.calls.append(
            {"method": method, "url": url, "headers": dict(headers), "timeout": timeout}
        )
        return self.status, self.body


def client(transport, **kwargs):
    return ConsoleClient(KEY, "http://localhost", transport=transport, **kwargs)


def query(url):
    return parse_qs(urlsplit(url).query)


def page(items):
    return json.dumps({"items": items, "next_cursor": None}).encode()


class ClientTests(unittest.TestCase):
    def test_every_public_read_requires_and_sends_as_of(self):
        methods = {
            name: getattr(ConsoleClient, name)
            for name in dir(ConsoleClient)
            if not name.startswith("_") and callable(getattr(ConsoleClient, name))
        }
        self.assertEqual(
            set(methods),
            {"list_cases", "get_case", "list_memory", "eval_summary", "list_keys"},
        )
        calls = {
            "list_cases": lambda http: http.list_cases(as_of=AS_OF),
            "get_case": lambda http: http.get_case("case_fixture", as_of=AS_OF),
            "list_memory": lambda http: http.list_memory(as_of=AS_OF),
            "eval_summary": lambda http: http.eval_summary(as_of=AS_OF),
            "list_keys": lambda http: http.list_keys(as_of=AS_OF),
        }
        bodies = {
            "list_cases": page([]),
            "get_case": json.dumps(case_body()).encode(),
            "list_memory": page([]),
            "eval_summary": json.dumps({"id": "ev_fixture"}).encode(),
            "list_keys": page([]),
        }
        expected_paths = {
            "list_cases": "/cases",
            "get_case": "/cases/case_fixture",
            "list_memory": "/memory",
            "eval_summary": "/evals/latest",
            "list_keys": "/keys",
        }
        for name, method in methods.items():
            parameter = inspect.signature(method).parameters["as_of"]
            self.assertIs(parameter.default, inspect.Parameter.empty, name)
            self.assertEqual(parameter.kind, inspect.Parameter.KEYWORD_ONLY, name)
            transport = FakeTransport(body=bodies[name])
            calls[name](client(transport))
            self.assertEqual(transport.calls[0]["method"], "GET", name)
            parsed = urlsplit(transport.calls[0]["url"])
            self.assertEqual(parsed.path, expected_paths[name], name)
            self.assertEqual(query(transport.calls[0]["url"])["as_of"], [AS_OF_TEXT], name)
            self.assertNotIn("agent_id", query(transport.calls[0]["url"]), name)
            self.assertNotIn(KEY, parsed.query, name)
            self.assertEqual(transport.calls[0]["headers"]["Authorization"], f"Bearer {KEY}")
            self.assertNotIn(KEY, transport.calls[0]["url"])

    def test_missing_as_of_does_not_call_transport(self):
        transport = FakeTransport()
        http = client(transport)
        with self.assertRaises(TypeError):
            http.list_cases()
        with self.assertRaises(TypeError):
            http.get_case("case_fixture")
        with self.assertRaises(TypeError):
            http.list_memory()
        with self.assertRaises(TypeError):
            http.eval_summary()
        with self.assertRaises(TypeError):
            http.list_keys()
        self.assertEqual(transport.calls, [])

    def test_naive_as_of_is_rejected_before_the_request(self):
        transport = FakeTransport()
        with self.assertRaises(ValueError):
            client(transport).list_cases(as_of=datetime(2026, 11, 30))
        with self.assertRaises(ValueError):
            client(transport).list_cases(as_of="2026-11-30T00:00:00")
        self.assertEqual(transport.calls, [])

    def test_as_of_is_normalized_to_utc(self):
        transport = FakeTransport(body=page([]))
        offset = timezone(timedelta(hours=1))
        client(transport).list_keys(as_of=datetime(2026, 11, 30, 1, tzinfo=offset))
        self.assertEqual(query(transport.calls[0]["url"])["as_of"], [AS_OF_TEXT])
        client(transport).list_keys(as_of="2026-11-30")
        self.assertEqual(query(transport.calls[1]["url"])["as_of"], [AS_OF_TEXT])

    def test_filters_keep_as_of_and_map_from_to(self):
        transport = FakeTransport(body=page([]))
        filters = CaseFilters(
            kind="spot",
            action="skip",
            symbol="FIXTURE",
            mint="fixture-mint",
            subject="sub_fixture",
            outcome="loss",
            label="strategy",
            from_time=AS_OF,
            to_time=AS_OF,
            needs_review=True,
            limit=50,
            cursor="cur_fixture",
        )
        client(transport).list_cases(as_of=AS_OF, filters=filters)
        parsed = query(transport.calls[0]["url"])
        self.assertEqual(parsed["as_of"], [AS_OF_TEXT])
        self.assertEqual(len(parsed["as_of"]), 1)
        self.assertEqual(parsed["from"], [AS_OF_TEXT])
        self.assertEqual(parsed["to"], [AS_OF_TEXT])
        self.assertEqual(parsed["needs_review"], ["true"])
        self.assertEqual(parsed["limit"], ["50"])
        self.assertEqual(parsed["cursor"], ["cur_fixture"])
        self.assertNotIn("from_time", parsed)
        self.assertNotIn("agent_id", parsed)

    def test_needs_review_false_and_memory_filters(self):
        transport = FakeTransport(body=page([]))
        http = client(transport)
        http.list_cases(as_of=AS_OF, filters=CaseFilters(needs_review=False))
        self.assertEqual(query(transport.calls[0]["url"])["needs_review"], ["false"])
        http.list_memory(
            as_of=AS_OF,
            filters=MemoryFilters(kind="rule", scope="subject", subject="sub_fixture", status="proposed"),
        )
        parsed = query(transport.calls[1]["url"])
        self.assertEqual(parsed["as_of"], [AS_OF_TEXT])
        self.assertEqual(parsed["kind"], ["rule"])
        self.assertEqual(parsed["scope"], ["subject"])
        self.assertEqual(parsed["status"], ["proposed"])

    def test_eval_by_id_still_sends_as_of(self):
        transport = FakeTransport(body=json.dumps({"id": "ev_fixture"}).encode())
        client(transport).eval_summary(as_of=AS_OF, eval_id="ev?fixture")
        parsed = urlsplit(transport.calls[0]["url"])
        self.assertEqual(parsed.path, "/evals/ev%3Ffixture")
        self.assertEqual(query(transport.calls[0]["url"])["as_of"], [AS_OF_TEXT])

    def test_case_id_cannot_escape_the_case_path(self):
        transport = FakeTransport()
        with self.assertRaises(ValueError):
            client(transport).get_case("../keys", as_of=AS_OF)
        with self.assertRaises(ValueError):
            client(transport).get_case("case/lineage", as_of=AS_OF)
        with self.assertRaises(ValueError):
            client(transport).eval_summary(as_of=AS_OF, eval_id="")
        self.assertEqual(transport.calls, [])

    def test_client_does_not_drop_a_later_case(self):
        transport = FakeTransport(body=json.dumps(case_body()).encode())
        found = client(transport).get_case("case_fixture", as_of=AS_OF)
        self.assertGreater(found.decided_at, AS_OF)
        self.assertEqual(query(transport.calls[0]["url"])["as_of"], [AS_OF_TEXT])

    def test_error_body_is_preserved(self):
        body = json.dumps(
            {"error": {"type": "time_order_violation", "message": "seen_at is later", "field": "snapshot.seen_at"}}
        ).encode()
        transport = FakeTransport(status=400, body=body)
        with self.assertRaises(ApiError) as caught:
            client(transport).list_cases(as_of=AS_OF)
        self.assertEqual(caught.exception.type, "time_order_violation")
        self.assertEqual(caught.exception.field, "snapshot.seen_at")
        self.assertEqual(caught.exception.status, 400)

    def test_status_maps_when_the_body_has_no_error(self):
        transport = FakeTransport(status=404, body=b"")
        with self.assertRaises(ApiError) as missing:
            client(transport).get_case("case_fixture", as_of=AS_OF)
        self.assertEqual(missing.exception.type, "not_found")
        transport.status = 401
        with self.assertRaises(ApiError) as denied:
            client(transport).list_keys(as_of=AS_OF)
        self.assertEqual(denied.exception.type, "unauthorized")
        transport.status = 503
        with self.assertRaises(ApiError) as down:
            client(transport).list_memory(as_of=AS_OF)
        self.assertEqual(down.exception.type, "upstream_unavailable")

    def test_transport_failure_and_bad_json(self):
        class Down:
            def send(self, method, url, headers, timeout):
                raise TransportError("down")

        with self.assertRaises(ApiError) as caught:
            client(Down()).list_cases(as_of=AS_OF)
        self.assertEqual(caught.exception.type, "upstream_unavailable")
        transport = FakeTransport(body=b"not-json")
        with self.assertRaises(ApiError) as bad:
            client(transport).list_keys(as_of=AS_OF)
        self.assertEqual(bad.exception.type, "invalid_request")

    def test_shape_mismatch_is_an_api_error(self):
        transport = FakeTransport(body=b'{"items": []}')
        with self.assertRaises(ApiError) as caught:
            client(transport).list_cases(as_of=AS_OF)
        self.assertEqual(caught.exception.type, "invalid_request")

    def test_redirect_is_not_followed(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1/keys")
                self.end_headers()

            def log_message(self, format, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            http = ConsoleClient(KEY, f"http://127.0.0.1:{server.server_address[1]}", timeout=2)
            with self.assertRaises(ApiError) as caught:
                http.list_cases(as_of=AS_OF)
            self.assertEqual(caught.exception.type, "invalid_request")
            self.assertEqual(caught.exception.message, "redirects are not followed")
            self.assertEqual(len(seen), 1)
            self.assertTrue(seen[0].startswith("/cases?"))
            self.assertIn("as_of=", seen[0])
        finally:
            server.shutdown()
            server.server_close()

    def test_default_transport_reads_json(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if "as_of=" not in self.path:
                    self.send_response(500)
                    self.end_headers()
                    return
                body = page([])
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            http = ConsoleClient(KEY, f"http://127.0.0.1:{server.server_address[1]}", timeout=2)
            found = http.list_keys(as_of=AS_OF)
            self.assertEqual(found.items, [])
            self.assertIsNone(found.next_cursor)
        finally:
            server.shutdown()
            server.server_close()

    def test_urllib_transport_refuses_post(self):
        with self.assertRaises(Exception):
            UrllibTransport().send("POST", "http://127.0.0.1/cases", {}, 1)

    def test_constructor_rejects_secrets_in_the_base_url_and_hides_the_key(self):
        with self.assertRaises(ValueError):
            ConsoleClient(KEY, "https://user:password@api.prior.dev/v1")
        with self.assertRaises(ValueError):
            ConsoleClient("   ")
        http = ConsoleClient(KEY)
        self.assertEqual(http.base_url, DEFAULT_BASE_URL)
        self.assertEqual(DEFAULT_BASE_URL, "https://api.prior.dev/v1")
        self.assertNotIn(KEY, repr(http))
        transport = FakeTransport(body=page([]))
        client(transport, timeout=3).list_keys(as_of=AS_OF)
        self.assertEqual(transport.calls[0]["timeout"], 3)

    def test_build_query_drops_agent_id_and_always_sets_as_of(self):
        pairs = build_query(AS_OF, {"agent_id": "ag_fixture", "as_of": "nope", "symbol": "FIXTURE"})
        self.assertEqual(pairs, [("as_of", AS_OF_TEXT), ("symbol", "FIXTURE")])

    def test_public_read_allowlist(self):
        self.assertTrue(is_public_read("/cases"))
        self.assertTrue(is_public_read("/cases/case_fixture"))
        self.assertTrue(is_public_read("/memory"))
        self.assertTrue(is_public_read("/evals/latest"))
        self.assertTrue(is_public_read("/evals/ev_fixture"))
        self.assertTrue(is_public_read("/keys"))
        for path in ("/auth", "/session", "/cases/case_fixture/replay", "/memory/R-14", "/evals", "/keys/create"):
            self.assertFalse(is_public_read(path), path)

    def test_import_boundary(self):
        root = Path(__file__).resolve().parents[1]
        for path in root.glob("*.py"):
            text = path.read_text()
            self.assertNotIn("import prior", text, path.name)
            self.assertNotIn("from prior", text, path.name)
            self.assertNotIn("import tracemind", text, path.name)
            self.assertNotIn("from tracemind", text, path.name)


if __name__ == "__main__":
    unittest.main()
