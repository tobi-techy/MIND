"""Run the demo: rebuild the recorded case set into a fresh store, audit it, print the numbers."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Sequence

from evals.replay import build as build_set
from evals.report import measure, newest
from evals.set import ReplaySet, load as load_set
from prior.sdk.time import utc_now

from scripts.demo.audit import audit, leak
from scripts.demo.rebuild import fingerprint, rebuild
from scripts.demo.recorded import Recorded, fixture_path, load
from scripts.demo.report import ATTRIBUTION, as_dict, collect, render


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.dataset:
        return _dataset(args)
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


def _dataset(args: argparse.Namespace) -> int:
    """Read the frozen replay set: verify it rebuilds deterministically, then report its numbers."""

    frozen = load_set(args.dataset)
    clock = max(utc_now(), newest(frozen))
    if args.verify:
        code = _verify_set(frozen, clock)
        if code:
            return code
    report = measure(args.dataset, now=clock, seed=args.seed)
    report.write(args.out)
    print(f"wrote\t{args.out}")
    print(f"cases\t{report.cases}")
    print(f"settled\t{report.settled}")
    print(
        f"audit cases\t{report.audit.cases_audited}"
        f"\tviolations\t{len(report.audit.violations)}"
        f"\tpassed\t{'true' if report.audit.passed else 'false'}"
    )
    if args.json:
        print(json.dumps(report.as_dict(), sort_keys=True, indent=2))
    else:
        print(report.table())
    return 0 if report.audit.passed else 1


def _verify_set(frozen: ReplaySet, clock: datetime) -> int:
    """Rebuild the frozen set twice into temp stores at its newest knowledge, and compare."""

    with tempfile.TemporaryDirectory(prefix="prior-demo-verify-") as tmp:
        root = Path(tmp)
        first = fingerprint(build_set(frozen.items, root / "first.db", force=True), as_of=clock)
        second = fingerprint(build_set(frozen.items, root / "second.db", force=True), as_of=clock)
    print(f"fingerprint\t{first}")
    if first != second:
        print(f"fingerprint\t{second}")
        print(f"rebuild is not deterministic: {first} != {second}", file=sys.stderr)
        return 2
    return 0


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
    parser.add_argument(
        "--dataset",
        default=None,
        help="frozen replay set to read instead of the demo fixture, as written by evals.build",
    )
    parser.add_argument("--out", default="evals/report.json", help="where the dataset report is written")
    parser.add_argument("--seed", type=int, default=0, help="the eval's own seed")
    parser.add_argument("--json", action="store_true", help="print the reads as JSON")
    return parser


if __name__ == "__main__":
    sys.exit(main())
