"""Run the demo: rebuild the recorded case set into a fresh store, audit it, print the numbers."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from prior.sdk.time import utc_now

from scripts.demo.audit import audit, leak
from scripts.demo.rebuild import fingerprint, rebuild
from scripts.demo.recorded import Recorded, fixture_path, load
from scripts.demo.report import ATTRIBUTION, as_dict, collect, render


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    recorded = load(args.fixture)
    clock = max(utc_now(), recorded.known_at)
    if args.verify:
        code = _verify(recorded)
        if code:
            return code
    path = rebuild(recorded, args.store, force=True, discard=args.discard)
    replay = audit(path, recorded.case_ids)
    numbers = collect(path, recorded, now=clock)
    honesty = leak(path)
    if args.json:
        print(json.dumps(as_dict(numbers, replay, honesty, recorded.dataset), sort_keys=True, indent=2))
    else:
        print(render(numbers, replay, honesty, recorded.dataset, ATTRIBUTION))
    return 0 if replay.passed else 1


def _verify(recorded: Recorded) -> int:
    """Rebuild twice into temp stores at the fixture's newest knowledge, and compare."""
    with tempfile.TemporaryDirectory(prefix="prior-demo-verify-") as tmp:
        root = Path(tmp)
        first = fingerprint(rebuild(recorded, root / "first.db"), as_of=recorded.known_at)
        second = fingerprint(rebuild(recorded, root / "second.db"), as_of=recorded.known_at)
    print(f"fingerprint\t{first}")
    if first != second:
        print(f"fingerprint\t{second}")
        print(f"rebuild is not deterministic: {first} != {second}", file=sys.stderr)
        return 2
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.demo",
        description="Rebuild the recorded demo cases into a store, audit them, and print the delta.",
    )
    parser.add_argument(
        "--fixture",
        default=str(fixture_path()),
        help="recorded case set to replay (default: the memecoin-bb84 fixture)",
    )
    parser.add_argument(
        "--store",
        default="demo.db",
        help="SQLite path to rebuild, replaced on every run (default: demo.db)",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="rebuild twice into temp stores and compare their fingerprints",
    )
    parser.add_argument(
        "--discard",
        action="store_true",
        help="replace a store holding cases or outcomes the fixture cannot rebuild",
    )
    parser.add_argument("--json", action="store_true", help="print the reads as JSON")
    return parser


if __name__ == "__main__":
    sys.exit(main())
