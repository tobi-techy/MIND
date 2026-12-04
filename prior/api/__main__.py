"""`python -m prior.api --db ./prior.db`."""

from __future__ import annotations

import argparse

import uvicorn

from prior.api.app import create_app
from prior.store.sqlite import Store


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="prior.api", description="Serve the Prior API on SQLite.")
    parser.add_argument("--db", default="prior.db")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    store = Store(args.db)
    uvicorn.run(create_app(store), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
