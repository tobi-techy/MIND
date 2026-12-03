"""Background record queue. The trade path waits at most record_budget_ms."""

from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from prior.sdk.errors import retryable
from prior.sdk.ports import MemoryPort, as_dict

try:
    import fcntl
except ImportError:  # pragma: no cover - not on this platform
    fcntl = None


class Slot:
    def __init__(self, body: dict[str, Any]) -> None:
        self.body = body
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.result: dict[str, Any] | None = None
        self.error: BaseException | None = None
        self.abandoned = False


class WriteQueue:
    def __init__(self, port: MemoryPort, spill_path: Path) -> None:
        self._port = port
        self.spill_path = spill_path
        self._queue: list[Slot | None] = []
        self._cond = threading.Condition()
        self._pending = 0
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="prior-record", daemon=True)
        self._thread.start()

    def submit(self, body: dict[str, Any]) -> Slot:
        slot = Slot(body)
        with self._cond:
            if self._closed:
                raise RuntimeError("record queue is closed")
            self._queue.append(slot)
            self._pending += 1
            self._cond.notify()
        return slot

    def wait_idle(self) -> None:
        with self._cond:
            while self._pending:
                self._cond.wait()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._queue.append(None)
            self._cond.notify()
        self._thread.join(timeout=5)

    def flush(self) -> int:
        """Retry spilled writes. Blocks. Not the trade path."""
        self.wait_idle()
        pending = read_spill(self.spill_path)
        remaining: list[dict[str, Any]] = []
        delivered = 0
        for item in pending:
            body = item.get("body")
            if not isinstance(body, dict):
                remaining.append(item)
                continue
            try:
                as_dict(self._port.record(body), what="record")
            except Exception as exc:
                item["error"] = type(exc).__name__
                remaining.append(item)
            else:
                delivered += 1
        replace_spill(self.spill_path, remaining)
        return delivered

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._queue:
                    self._cond.wait()
                slot = self._queue.pop(0)
            if slot is None:
                return
            try:
                self._execute(slot)
            finally:
                with self._cond:
                    self._pending -= 1
                    self._cond.notify_all()

    def _execute(self, slot: Slot) -> None:
        try:
            result = as_dict(self._port.record(slot.body), what="record")
            error: BaseException | None = None
        except Exception as exc:
            result = None
            error = exc
        with slot.lock:
            slot.result = result
            slot.error = error
            abandoned = slot.abandoned
            slot.done.set()
        if abandoned and error is not None and retryable(error):
            append_spill(self.spill_path, slot.body, type(error).__name__)


def mark_abandoned(slot: Slot) -> bool:
    """Return True if the write already finished and the caller should handle it."""
    with slot.lock:
        if slot.done.is_set():
            return True
        slot.abandoned = True
        return False


@contextmanager
def _spill_guard(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        yield
        return
    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def append_spill(path: Path, body: dict[str, Any], error: str) -> None:
    line = json.dumps({"id": body.get("id"), "body": body, "error": error[:200]}) + "\n"
    with _spill_guard(path):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()


def read_spill(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    items: list[dict[str, Any]] = []
    with _spill_guard(path):
        text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        if not line.strip():
            continue
        parsed = json.loads(line)
        if isinstance(parsed, dict):
            items.append(parsed)
    return items


def replace_spill(path: Path, items: list[dict[str, Any]]) -> None:
    with _spill_guard(path):
        if not items:
            if path.exists():
                path.unlink()
            return
        path.write_text(
            "".join(json.dumps(item) + "\n" for item in items),
            encoding="utf-8",
        )
