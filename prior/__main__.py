"""`python -m prior replay CASE --audit` and `python -m prior checkbacks run`."""

from __future__ import annotations

import argparse
import json
import os
import sys

from prior import Prior
from prior.core.errors import PriorError
from prior.services.runner import run_due


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="prior", description="Replay a decision and audit lookahead.")
    sub = parser.add_subparsers(dest="command", required=True)
    replay = sub.add_parser("replay", help="rebuild memory at the decision cutoff and audit it")
    replay.add_argument("case_id")
    replay.add_argument("--audit", action="store_true", help="print the lookahead audit")
    replay.add_argument("--db", default="prior.db", help="SQLite path")
    checkbacks = sub.add_parser("checkbacks", help="run due check-backs")
    check_sub = checkbacks.add_subparsers(dest="checkbacks_command", required=True)
    run = check_sub.add_parser("run", help="read due check-backs and append outcome versions")
    run.add_argument("--db", default="prior.db", help="SQLite path")
    args = parser.parse_args(argv)
    if args.command == "checkbacks":
        return _checkbacks(args.db)
    if args.command != "replay" or not args.audit:
        print("replay requires --audit", file=sys.stderr)
        return 2
    prior = Prior.local(args.db)
    try:
        audit = prior.replay(args.case_id)
    except PriorError as exc:
        print(exc.type, file=sys.stderr)
        return 1
    finally:
        prior.close()
    print(json.dumps(audit.model_dump(mode="json"), indent=2))
    return 0 if audit.passed else 1


def _checkbacks(path: str) -> int:
    api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if not api_key:
        print(
            "COINGECKO_API_KEY is not set. CoinGecko onchain price is live-only; this command does not invent a price.",
            file=sys.stderr,
        )
        return 2
    from datetime import datetime, timezone

    from prior.adapters.prices.coingecko import CoinGeckoOnchainPrice
    from prior.store.sqlite import Store

    store = Store(path)
    try:
        result = run_due(
            store,
            now=datetime.now(timezone.utc),
            spot=CoinGeckoOnchainPrice(api_key, tier=os.environ.get("COINGECKO_TIER", "demo")),
        )
    finally:
        store.close()
    print(
        f"ran\t{result.ran}\nsettled\t{result.settled}\nfailed\t{result.failed}\nskipped\t{result.skipped}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
