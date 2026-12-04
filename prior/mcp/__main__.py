"""Run the stdio server: python -m prior.mcp --db prior.db"""

from __future__ import annotations

import argparse
import os
import sys

from prior.mcp.server import serve
from prior.store import Store


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m prior.mcp")
    parser.add_argument("--db", default=os.environ.get("PRIOR_DB"))
    args = parser.parse_args(argv)
    if not args.db:
        print("PRIOR_DB or --db is required", file=sys.stderr)
        raise SystemExit(2)
    store = Store(args.db)
    try:
        serve(store)
    finally:
        store.close()


if __name__ == "__main__":
    main()
