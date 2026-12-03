"""Append-only episode directory. An id that already exists is refused, not overwritten."""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from prior.checklist.models import Context, Episode, Fact
from prior.checklist.time import as_utc


class _IdLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.fd: int | None = None

    def __enter__(self) -> "_IdLock":
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *args: object) -> bool:
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
        return False


class EpisodeExistsError(FileExistsError):
    def __init__(self, episode_id: str, path: Path) -> None:
        self.episode_id = episode_id
        self.path = path
        super().__init__(f"episode id already exists: {episode_id} ({path})")


def write_episode(
    directory: Path | str,
    episode: Episode,
    context: Context | None = None,
    *,
    context_directory: Path | str | None = None,
    allow_synthetic: bool = False,
) -> Path:
    """Append one episode. Refuses an id that already exists. Does not overwrite."""
    episode_dir = Path(directory)
    if context is not None and context_directory is None:
        context_directory = episode_dir.parent / "contexts"
    return EpisodeStore(
        episode_dir,
        context_dir=None if context_directory is None else Path(context_directory),
        allow_synthetic=allow_synthetic,
    ).write(episode, context)


def list_episodes(directory: Path | str) -> list[Episode]:
    return EpisodeStore(directory).list_episodes()


def read_episode(directory: Path | str, episode_id: str) -> Episode:
    return EpisodeStore(directory).read(episode_id)


def read_context(directory: Path | str, episode: Episode) -> Context:
    return EpisodeStore(directory).read_context(episode)


class EpisodeStore:
    def __init__(
        self,
        episode_dir: Path | str,
        *,
        context_dir: Path | str | None = None,
        allow_synthetic: bool = False,
    ) -> None:
        self.episode_dir = Path(episode_dir)
        self.context_dir = None if context_dir is None else Path(context_dir)
        self.allow_synthetic = allow_synthetic

    def write(self, episode: Episode, context: Context | None = None) -> Path:
        supplied = context is not None
        if supplied:
            self._reject_fixture(episode.synthetic, context)
            self._validate_context(episode, context)
        self.episode_dir.mkdir(parents=True, exist_ok=True)
        with _IdLock(self.episode_dir / f".{episode.id}.lock"):
            if not supplied:
                context = self._load_referenced_context(episode)
                self._reject_fixture(episode.synthetic, context)
                self._validate_context(episode, context)
            existing = self._find_id(episode.id)
            if existing is not None:
                raise EpisodeExistsError(episode.id, existing)
            path = self.episode_dir / f"{episode.id}.json"
            if path.exists():
                raise EpisodeExistsError(episode.id, path)
            context_path = self._write_context(episode, context) if supplied else None
            try:
                self._create_exclusive(path, episode)
            except Exception:
                if (
                    context_path is not None
                    and context_path.is_file()
                    and not self._snapshot_is_referenced(context_path)
                ):
                    context_path.unlink()
                raise
            return path

    def list_episodes(self) -> list[Episode]:
        if not self.episode_dir.is_dir():
            return []
        episodes = [self._read_path(path) for path in sorted(self.episode_dir.glob("*.json"))]
        return sorted(episodes, key=lambda item: (item.decision_time, item.id))

    def read(self, episode_id: str) -> Episode:
        path = self._find_id(episode_id)
        if path is None:
            raise FileNotFoundError(f"no episode with id {episode_id}")
        return self._read_path(path)

    def read_context(self, episode: Episode) -> Context:
        return self._load_referenced_context(episode)

    def _load_referenced_context(self, episode: Episode) -> Context:
        path = self._resolve_ref(episode.context_ref)
        if not path.is_file():
            raise FileNotFoundError(f"context_ref does not resolve: {episode.context_ref}")
        return Context.model_validate_json(path.read_text(encoding="utf-8"))

    def _reject_fixture(self, synthetic: bool, context: Context | None) -> None:
        fixture_context = context is not None and (context.synthetic or context.mint == "fixture")
        if synthetic or fixture_context:
            if not self.allow_synthetic:
                raise ValueError(
                    "refusing to store a fixture episode; fixtures stay under tests/fixtures/"
                )

    def _validate_context(self, episode: Episode, context: Context) -> None:
        if context.decision_time is None or context.decision_time != episode.decision_time:
            raise ValueError("context.decision_time does not match the episode")
        if context.synthetic != episode.synthetic:
            raise ValueError("context.synthetic does not match the episode")
        for name, fact in context.facts.items():
            self._require_visible_fact(name, fact, episode.decision_time)

    def _require_visible_fact(self, name: str, fact: Fact, decision_time: datetime) -> None:
        if fact.as_of is None:
            raise ValueError(f"{name} has no as_of; omit the field instead of storing it as current")
        if fact.as_of > decision_time:
            raise ValueError(f"{name} as_of is after decision_time")

    def _write_context(self, episode: Episode, context: Context) -> Path:
        if self.context_dir is None:
            raise ValueError("context_directory is required to store a snapshot")
        expected = self._expected_ref(episode.id)
        if episode.context_ref != expected:
            raise ValueError(f"context_ref must be {expected}")
        self.context_dir.mkdir(parents=True, exist_ok=True)
        path = self.context_dir / f"{episode.id}.json"
        if path.exists():
            if self._snapshot_is_referenced(path):
                raise EpisodeExistsError(episode.id, path)
            path.unlink()
        self._create_exclusive(path, context)
        return path

    def _snapshot_is_referenced(self, path: Path) -> bool:
        if not self.episode_dir.is_dir():
            return False
        target = path.resolve()
        for episode_path in sorted(self.episode_dir.glob("*.json")):
            episode = self._read_path(episode_path)
            try:
                if self._resolve_ref(episode.context_ref) == target:
                    return True
            except ValueError:
                continue
        return False

    def _expected_ref(self, episode_id: str) -> str:
        if self.context_dir is None:
            raise ValueError("context_directory is not configured")
        relative = os.path.relpath(self.context_dir, self.episode_dir.parent)
        return str(Path(relative) / f"{episode_id}.json")

    def _resolve_ref(self, ref: str) -> Path:
        path = (self.episode_dir.parent / ref).resolve()
        root = self.episode_dir.parent.resolve()
        if not path.is_relative_to(root):
            raise ValueError("context_ref escapes the tree")
        return path

    def _find_id(self, episode_id: str) -> Path | None:
        if not self.episode_dir.is_dir():
            return None
        direct = self.episode_dir / f"{episode_id}.json"
        if direct.is_file():
            loaded = self._read_path(direct)
            if loaded.id != episode_id:
                raise ValueError(f"{direct.name} does not contain id {episode_id}")
            return direct
        for path in sorted(self.episode_dir.glob("*.json")):
            loaded = self._read_path(path)
            if loaded.id == episode_id:
                return path
        return None

    def _read_path(self, path: Path) -> Episode:
        return Episode.model_validate_json(path.read_text(encoding="utf-8"))

    def _create_exclusive(self, path: Path, model: BaseModel) -> None:
        encoded = json.dumps(model.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
        fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".partial", dir=path.parent)
        partial = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(partial, path)
            except FileExistsError as exc:
                raise EpisodeExistsError(path.stem, path) from exc
        finally:
            partial.unlink(missing_ok=True)
