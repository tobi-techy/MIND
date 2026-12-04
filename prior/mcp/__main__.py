"""stdio entry point. `prior-mcp` and `python -m prior.mcp`."""

from __future__ import annotations

import os
import sys

from prior.mcp.server import SystemClock, build_server
from prior.store import Store


def main() -> None:
    path = os.environ.get("PRIOR_DB")
    if not path or not path.strip():
        print("PRIOR_DB is required", file=sys.stderr)
        raise SystemExit(2)
    store = Store(path)
    try:
        build_server(store, SystemClock()).run(transport="stdio")
    finally:
        store.close()


if __name__ == "__main__":
    main()
