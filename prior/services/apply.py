"""Record, run, retry, and settle through a case store.

The functions call the port. They do not open a database. A missing prior.store
is expected until the spine lands; pass any object that implements CaseStore.
"""

from datetime import datetime
from decimal import Decimal

from prior.services.checkback import (
    CloseSource,
    ResolutionSource,
    SpotPriceSource,
    retry_checkback,
    run_due,
    schedule_checkbacks,
)
from prior.services.models import CaseRecord, CheckBack, Outcome, SkipThresholds
from prior.services.ports import CaseStore
from prior.services.settle import settle


def record_checkbacks(
    store: CaseStore,
    case: CaseRecord,
    *,
    horizons: tuple[str, ...] | None = None,
) -> list[CheckBack]:
    """Create check-backs for a recorded case and save them. A skip is included."""

    created = schedule_checkbacks(case, horizons=horizons)
    store.save_checkbacks(created)
    return created


def run_stored(
    store: CaseStore,
    case_id: str,
    *,
    now: datetime,
    spot: SpotPriceSource | None = None,
    resolution: ResolutionSource | None = None,
    close: CloseSource | None = None,
) -> list[CheckBack]:
    case = store.get_case(case_id)
    current = store.list_checkbacks(case_id)
    updated = run_due(
        current,
        case,
        now=now,
        spot=spot,
        resolution=resolution,
        close=close,
    )
    store.save_checkbacks(updated)
    return updated


def retry_stored(
    store: CaseStore,
    checkback_id: str,
    *,
    now: datetime,
    spot: SpotPriceSource | None = None,
    resolution: ResolutionSource | None = None,
    close: CloseSource | None = None,
) -> CheckBack:
    current = store.get_checkback(checkback_id)
    case = store.get_case(current.case_id)
    updated = retry_checkback(
        current,
        case,
        now=now,
        spot=spot,
        resolution=resolution,
        close=close,
    )
    store.save_checkbacks([updated])
    return updated


def settle_stored(
    store: CaseStore,
    case_id: str,
    *,
    thresholds: SkipThresholds | None = None,
    benchmark: str | None = None,
    benchmark_return_pct: Decimal | None = None,
) -> Outcome:
    """Append one outcome version. The previous version is not updated."""

    case = store.get_case(case_id)
    previous = store.latest_outcome(case_id)
    bench = benchmark_return_pct
    outcome = settle(
        case,
        store.list_checkbacks(case_id),
        previous=previous,
        thresholds=thresholds,
        benchmark=benchmark,
        benchmark_return_pct=bench,
    )
    store.append_outcome(outcome)
    return outcome
