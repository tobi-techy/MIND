"""Error types named in the spec."""

from __future__ import annotations


class PriorError(Exception):
    def __init__(self, error_type: str, message: str, field: str | None = None) -> None:
        self.type = error_type
        self.field = field
        super().__init__(message)
