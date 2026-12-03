"""`python -m prior replay CASE --audit`."""

from __future__ import annotations

import argparse
import json
import sys

from prior import Prior
from prior.core.errors import PriorError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="prior", description="Replay a decision and audit lookahead.")
    sub = parser.add_subparsers(dest="command", required=True)
    replay = sub.add_parser("replay", help="rebuild memory at the decision cutoff and audit it")
    replay.add_argument("case_id")
    replay.add_argument("--audit", action="store_true", help="print the lookahead audit")
    replay.add_argument("--db", default="prior.db", help="SQLite path")
    args = parser.parse_args(argv)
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


if __name__ == "__main__":
    raise SystemExit(main())
