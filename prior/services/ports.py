"""Case-store port for check-backs and settlement.

prior.store is not on main. These methods are what that store must provide.
This module does not open a database and does not keep a cache.
"""

from typing import Protocol

from prior.services.models import CaseRecord, CheckBack, Outcome


class CaseStore(Protocol):
    def get_case(self, case_id: str) -> CaseRecord: ...

    def get_checkback(self, checkback_id: str) -> CheckBack: ...

    def list_checkbacks(self, case_id: str) -> list[CheckBack]: ...

    def save_checkbacks(self, checkbacks: list[CheckBack]) -> None: ...

    def latest_outcome(self, case_id: str) -> Outcome | None: ...

    def append_outcome(self, outcome: Outcome) -> None: ...
