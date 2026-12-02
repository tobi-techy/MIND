"""List and read an episode directory."""

from __future__ import annotations

import argparse
import json
import sys

from tracemind.store import list_episodes, read_context, read_episode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tracemind", description="Read append-only episode traces.")
    sub = parser.add_subparsers(dest="command", required=True)

    list_cmd = sub.add_parser("list", help="list episode JSON files in a directory")
    list_cmd.add_argument("directory")

    read_cmd = sub.add_parser("read", help="read one episode, and its context snapshot if it resolves")
    read_cmd.add_argument("directory")
    read_cmd.add_argument("episode_id")

    args = parser.parse_args(argv)
    if args.command == "list":
        episodes = list_episodes(args.directory)
        if not episodes:
            print(f"no episodes in {args.directory}")
            return 0
        for episode in episodes:
            reason = episode.decision.reason or ""
            flag = "synthetic" if episode.synthetic else "real"
            print(f"{episode.id}\t{episode.decision.action}\t{reason}\t{episode.outcome_label}\t{flag}")
        return 0

    episode = read_episode(args.directory, args.episode_id)
    print(json.dumps(episode.model_dump(mode="json"), indent=2, sort_keys=True))
    try:
        context = read_context(args.directory, episode)
    except FileNotFoundError:
        return 0
    print("---")
    print(json.dumps(context.model_dump(mode="json"), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
