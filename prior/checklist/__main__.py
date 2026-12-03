"""Read traces, run the checklist, and retrieve with a point-in-time log."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from prior.checklist.decision import decide
from prior.checklist.models import Context
from prior.checklist.retrieve import retrieve
from prior.checklist.skills import SkillLoadError, load_skill
from prior.checklist.store import list_episodes, read_context, read_episode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="prior.checklist",
        description="Point-in-time traces and a deterministic checklist. Does not place trades.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    list_cmd = sub.add_parser("list", help="list episode JSON files in a directory")
    list_cmd.add_argument("directory")

    read_cmd = sub.add_parser("read", help="read one episode, and its context snapshot if it resolves")
    read_cmd.add_argument("directory")
    read_cmd.add_argument("episode_id")

    decide_cmd = sub.add_parser("decide", help="run decide on a context JSON file")
    decide_cmd.add_argument("context", help="path to a context JSON file")
    decide_cmd.add_argument(
        "--memory",
        action="append",
        default=[],
        help="skill markdown or a JSON memory file; repeatable. Omit for memories=[]",
    )

    retrieve_cmd = sub.add_parser("retrieve", help="time-filter a JSON list and write a retrieval log")
    retrieve_cmd.add_argument("items", help="path to a JSON list of memory items; [] is valid")
    retrieve_cmd.add_argument("--decision-time", required=True, help="ISO-8601 decision time")
    retrieve_cmd.add_argument("--query", default="", help="recorded on the log; does not select items")
    retrieve_cmd.add_argument("--episode-id", default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            return _list(args.directory)
        if args.command == "read":
            return _read(args.directory, args.episode_id)
        if args.command == "decide":
            return _decide(args.context, args.memory)
        return _retrieve(args.items, args.decision_time, args.query, args.episode_id)
    except (SkillLoadError, ValidationError, ValueError, OSError, json.JSONDecodeError, TypeError) as exc:
        print(exc, file=sys.stderr)
        return 1


def _list(directory: str) -> int:
    episodes = list_episodes(directory)
    if not episodes:
        print(f"no episodes in {directory}")
        return 0
    for episode in episodes:
        reason = episode.decision.reason or ""
        flag = "synthetic" if episode.synthetic else "real"
        print(f"{episode.id}\t{episode.decision.action}\t{reason}\t{episode.outcome_label}\t{flag}")
    return 0


def _read(directory: str, episode_id: str) -> int:
    episode = read_episode(directory, episode_id)
    print(json.dumps(episode.model_dump(mode="json"), indent=2, sort_keys=True))
    try:
        context = read_context(directory, episode)
    except FileNotFoundError:
        return 0
    print("---")
    print(json.dumps(context.model_dump(mode="json"), indent=2, sort_keys=True))
    return 0


def _decide(context_path: str, memory_paths: list[str]) -> int:
    context = Context.model_validate_json(Path(context_path).read_text(encoding="utf-8"))
    memories = _load_memories(memory_paths)
    result = decide(context, memories)
    print(json.dumps(result.model_dump(mode="json"), indent=2, sort_keys=True))
    return 0


def _retrieve(items_path: str, decision_time: str, query: str, episode_id: str | None) -> int:
    payload = json.loads(Path(items_path).read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("items file must be a JSON list; an empty list is a valid store")
    result = retrieve(query, decision_time, payload, episode_id=episode_id)
    body = {
        "items": [_jsonable(item) for item in result.items],
        "log": result.log.model_dump(mode="json"),
    }
    print(json.dumps(body, indent=2, sort_keys=True))
    return 0


def _load_memories(paths: list[str]) -> list[Any]:
    loaded: list[Any] = []
    for raw in paths:
        path = Path(raw)
        suffix = path.suffix.lower()
        if suffix in {".md", ".markdown"}:
            loaded.append(load_skill(path))
            continue
        if suffix != ".json":
            raise ValueError(f"{path.name} is not a skill markdown file or a JSON memory file")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            loaded.extend(payload)
        else:
            loaded.append(payload)
    return loaded


def _jsonable(item: Any) -> Any:
    if isinstance(item, BaseModel):
        return item.model_dump(mode="json")
    return item


if __name__ == "__main__":
    sys.exit(main())
