"""Empty, loading, and error as data. No presentation."""

from __future__ import annotations

from enum import Enum
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, model_validator

from console.models import ApiErrorBody

T = TypeVar("T")


class ViewStatus(str, Enum):
    empty = "empty"
    loading = "loading"
    ready = "ready"
    error = "error"


class View(BaseModel, Generic[T]):
    model_config = ConfigDict(extra="forbid")

    status: ViewStatus
    data: T | None = None
    error: ApiErrorBody | None = None

    @model_validator(mode="after")
    def _status_matches_payload(self) -> View[T]:
        if self.status is ViewStatus.loading:
            if self.data is not None or self.error is not None:
                raise ValueError("loading has no data and no error")
        elif self.status is ViewStatus.error:
            if self.error is None or self.data is not None:
                raise ValueError("error has an error body and no data")
        elif self.status is ViewStatus.ready:
            if self.data is None or self.error is not None:
                raise ValueError("ready has data and no error")
        elif self.error is not None:
            raise ValueError("empty has no error")
        return self

    @classmethod
    def loading(cls) -> View[T]:
        return cls(status=ViewStatus.loading)

    @classmethod
    def ready(cls, data: T) -> View[T]:
        return cls(status=ViewStatus.ready, data=data)

    @classmethod
    def empty(cls, data: T | None = None) -> View[T]:
        return cls(status=ViewStatus.empty, data=data)

    @classmethod
    def failed(cls, error: ApiErrorBody) -> View[T]:
        return cls(status=ViewStatus.error, error=error)
