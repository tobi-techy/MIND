"""Console route parity: every path console/api.js calls is a path the app mounts."""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from prior.api.app import create_app
from prior.store.sqlite import Store

CONSOLE = Path(__file__).resolve().parent.parent / "console"
ROUTE_LINE = re.compile(r'^\s*\w+:\s*\[\s*"(GET|POST|PATCH|DELETE)"\s*,\s*"(/[^"]*)"\s*\],?\s*$')
STRING_PATH = re.compile(r'["`]((?:/|#/)[A-Za-z0-9_\-./{}$]*)["`]')
PARAM = re.compile(r"\{[^}]*\}")
IGNORED = frozenset({"/docs", "/openapi.json", "/redoc", "/mcp"})


def declared(entry: str = "api.js") -> set[tuple[str, str]]:
    """The (method, path) pairs the console declares, with path params normalised."""
    routes: set[tuple[str, str]] = set()
    for line in (CONSOLE / entry).read_text().splitlines():
        match = ROUTE_LINE.match(line)
        if match:
            routes.add((match.group(1), PARAM.sub("{}", match.group(2))))
    return routes


def mounted(store: Store) -> set[tuple[str, str]]:
    """The (method, path) pairs the app answers, minus the catch-all and the docs surface."""
    routes: set[tuple[str, str]] = set()
    for route in create_app(store).routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods or path.startswith("/{path:path}"):
            continue
        normalised = PARAM.sub("{}", path)
        if normalised in IGNORED:
            continue
        for method in methods:
            routes.add((method, normalised))
    return routes


def missing(declared_routes: set[tuple[str, str]], mounted_routes: set[tuple[str, str]]) -> list[str]:
    return sorted(f"{method} {path}" for method, path in declared_routes - mounted_routes)


class ConsoleRouteParity(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = Store(Path(self.dir.name) / "prior.db")
        self.addCleanup(self.store.close)

    def test_every_declared_route_is_mounted(self) -> None:
        routes = declared()
        self.assertGreaterEqual(len(routes), 20)
        self.assertEqual(missing(routes, mounted(self.store)), [])

    def test_parity_check_rejects_a_bogus_route(self) -> None:
        bogus = declared() | {("GET", "/cases/{}/explain")}
        self.assertEqual(missing(bogus, mounted(self.store)), ["GET /cases/{}/explain"])

    def test_only_api_js_names_a_route(self) -> None:
        for path in sorted(CONSOLE.rglob("*.js")):
            if path.name == "api.js":
                continue
            for literal in STRING_PATH.findall(path.read_text()):
                if len(literal) < 3:
                    continue
                self.assertTrue(
                    literal.startswith("#/"),
                    f"{path.relative_to(CONSOLE)} names the API path {literal!r}; routes live in api.js only",
                )

    def test_hash_links_point_at_known_pages(self) -> None:
        source = (CONSOLE / "app.js").read_text()
        block = re.search(r"const PAGES = \{(.*?)\n\};", source, re.S)
        assert block is not None
        pages = set(re.findall(r"^\s{2}(\w+):", block.group(1), re.M))
        self.assertGreaterEqual(len(pages), 10)
        links = set()
        for path in sorted(CONSOLE.rglob("*.js")):
            for literal in STRING_PATH.findall(path.read_text()):
                if literal.startswith("#/"):
                    links.add(literal[2:].split("?")[0].split("/")[0])
        self.assertTrue(links)
        self.assertEqual(sorted(links - pages), [])


if __name__ == "__main__":
    unittest.main()
