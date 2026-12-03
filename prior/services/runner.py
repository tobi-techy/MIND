"""Run due check-backs. known_at is the clock after the read, never due_at."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import uuid4

from prior.core.errors import PriorError
from prior.core.models import CheckBack, CheckBackReading
from prior.core.time import as_utc
from prior.services.benchmark import SOL_MINT
from prior.services.checkback import MAX_ATTEMPTS, RETRY_BACKOFF
from prior.services.settle import NotSettleable, settle_from_readings
from prior.store.ports import CaseStore


class SpotQuote(Protocol):
    price_usd: float | None
    liquidity_usd: float | None
    dead: bool
    source: str


class SpotPriceSource(Protocol):
    def fetch_spot_price(self, *, chain: str, mint: str) -> SpotQuote: ...


class ResolutionQuote(Protocol):
    resolved: bool
    outcome: str | None
    source: str


class ResolutionSource(Protocol):
    def fetch_resolution(self, *, market_id: str) -> ResolutionQuote: ...


@dataclass(frozen=True)
class RunResult:
    ran: int
    settled: int
    failed: int
    skipped: int


def run_due(
    store: CaseStore,
    *,
    now: datetime,
    spot: SpotPriceSource | None = None,
    resolution: ResolutionSource | None = None,
) -> RunResult:
    clock = as_utc(now)
    ran = settled = failed = skipped = 0
    for checkback in store.due_checkbacks(clock):
        case = store.decision_record(checkback.case_id)
        if case.kind == "spot":
            if spot is None:
                skipped += 1
                continue
            ran += 1
            if _read_spot(store, case_id=case.id, checkback=checkback, spot=spot, now=clock):
                settled += 1
            else:
                failed += 1
            continue
        if case.kind == "prediction":
            if resolution is None or not case.instrument.market_id:
                skipped += 1
                continue
            ran += 1
            if _read_resolution(store, case, checkback, resolution, clock):
                settled += 1
            else:
                failed += 1
            continue
        skipped += 1
    return RunResult(ran=ran, settled=settled, failed=failed, skipped=skipped)


def _read_spot(store: CaseStore, *, case_id: str, checkback: CheckBack, spot: SpotPriceSource, now: datetime) -> bool:
    case = store.decision_record(case_id)
    try:
        quote = spot.fetch_spot_price(chain=case.instrument.chain, mint=case.instrument.mint)
        sol = spot.fetch_spot_price(chain="solana", mint=SOL_MINT)
    except Exception as exc:
        _fail(store, checkback, now, str(exc) or type(exc).__name__)
        return False
    read_at = _read_clock(now, checkback)
    price = quote.price_usd
    if quote.dead and price is None:
        price = 0.0
    if price is None:
        _fail(store, checkback, read_at, "price source returned no price")
        return False
    _succeed(
        store,
        checkback,
        read_at,
        price_usd=price,
        liquidity_usd=quote.liquidity_usd,
        sol_price_usd=sol.price_usd,
        source=quote.source,
    )
    return True


def _read_resolution(store: CaseStore, case, checkback: CheckBack, resolution: ResolutionSource, now: datetime) -> bool:
    try:
        quote = resolution.fetch_resolution(market_id=case.instrument.market_id or "")
    except Exception as exc:
        _fail(store, checkback, now, str(exc) or type(exc).__name__)
        return False
    read_at = _read_clock(now, checkback)
    if not quote.resolved or quote.outcome not in {"yes", "no"}:
        _fail(store, checkback, read_at, "market is not resolved")
        return False
    _succeed(store, checkback, read_at, resolution=quote.outcome, source=quote.source)
    return True


def _read_clock(now: datetime, checkback: CheckBack) -> datetime:
    read_at = as_utc(now)
    if read_at < as_utc(checkback.due_at):
        raise PriorError("time_order_violation", "check-back read is before due_at", field="known_at")
    return read_at


def _succeed(
    store: CaseStore,
    checkback: CheckBack,
    read_at: datetime,
    *,
    price_usd: float | None = None,
    liquidity_usd: float | None = None,
    sol_price_usd: float | None = None,
    resolution: str | None = None,
    source: str | None = None,
) -> None:
    previous = store.checkback_readings(checkback.id)
    attempts = len(previous) + 1
    reading = CheckBackReading(
        id=f"cbr_{uuid4().hex}",
        checkback_id=checkback.id,
        case_id=checkback.case_id,
        horizon=checkback.horizon,
        due_at=checkback.due_at,
        status="settled",
        known_at=read_at,
        attempts=attempts,
        price_usd=price_usd,
        liquidity_usd=liquidity_usd,
        sol_price_usd=sol_price_usd,
        resolution=resolution,  # type: ignore[arg-type]
        source=source,
        synthetic=checkback.synthetic,
    )
    store.append_checkback_reading(reading)
    _append_outcome(store, checkback.case_id)


def _fail(store: CaseStore, checkback: CheckBack, read_at: datetime, error: str) -> None:
    previous = store.checkback_readings(checkback.id)
    attempts = len(previous) + 1
    retry = None
    if attempts < MAX_ATTEMPTS:
        retry = read_at + RETRY_BACKOFF[min(attempts - 1, len(RETRY_BACKOFF) - 1)]
    reading = CheckBackReading(
        id=f"cbr_{uuid4().hex}",
        checkback_id=checkback.id,
        case_id=checkback.case_id,
        horizon=checkback.horizon,
        due_at=checkback.due_at,
        status="failed",
        known_at=read_at,
        attempts=attempts,
        error=error,
        next_retry_at=retry,
        synthetic=checkback.synthetic,
    )
    store.append_checkback_reading(reading)


def _append_outcome(store: CaseStore, case_id: str) -> None:
    case = store.decision_record(case_id)
    readings = tuple(
        row
        for checkback in store.case_checkbacks(case_id)
        for row in store.checkback_readings(checkback.id)
        if row.status == "settled"
    )
    previous = store.latest_outcome(case_id)
    try:
        outcome = settle_from_readings(case, readings, previous=previous)
    except NotSettleable:
        return
    if outcome is None:
        return
    if previous is not None and previous.version == outcome.version:
        return
    store.record_outcome(outcome)
