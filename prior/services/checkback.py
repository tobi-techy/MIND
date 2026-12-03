"""Create check-backs when a case is recorded, and run them when due.

A check-back is a scheduled read at due_at. known_at is the time that read
happened. It is never copied from due_at. A later retry stores a later
known_at. An earlier clock is refused and does not change the record.

Spot reads go through a caller-supplied source. Tests pass a fake. The
CoinGecko onchain function lives in prior.adapters.prices and is not imported
here.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Protocol

from prior.services.models import (
    CaseRecord,
    CheckBack,
    require_utc,
)

TIMED_HORIZONS = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}
EVENT_HORIZONS = frozenset({"close", "resolution", "liquidation"})
DEFAULT_HORIZONS = {
    "spot": ("1h", "6h", "24h", "7d"),
    "perp": ("1h", "6h", "24h", "close"),
    "prediction": ("resolution",),
}
PRIMARY_HORIZON = {
    "spot": "24h",
    "perp": "close",
    "prediction": "resolution",
}
RESOLUTION_MAX = timedelta(days=30)
RESOLUTION_POLL = timedelta(hours=1)
MAX_RETRIES = 3
RETRY_BACKOFF = (
    timedelta(seconds=60),
    timedelta(seconds=300),
    timedelta(seconds=900),
)


class KnownAtBackdate(Exception):
    def __init__(self, previous: datetime, attempted: datetime) -> None:
        self.previous = previous
        self.attempted = attempted
        super().__init__("known_at cannot move earlier")


class CheckBackNotDue(Exception):
    def __init__(self, checkback_id: str, due_at: datetime) -> None:
        self.checkback_id = checkback_id
        self.due_at = due_at
        super().__init__(f"{checkback_id} is not due until {due_at.isoformat()}")


class CheckBackClosed(Exception):
    def __init__(self, checkback_id: str, status: str) -> None:
        self.checkback_id = checkback_id
        self.status = status
        super().__init__(f"{checkback_id} is {status}")


class MissingSource(Exception):
    def __init__(self, horizon: str) -> None:
        self.horizon = horizon
        super().__init__(f"no source for horizon {horizon}")


class SpotQuote(Protocol):
    price_usd: Decimal | None
    liquidity_usd: Decimal | None
    dead: bool
    source: str


class SpotPriceSource(Protocol):
    def fetch_spot_price(self, *, chain: str, mint: str) -> SpotQuote: ...


class ResolutionQuote(Protocol):
    resolved: bool
    outcome: str | None
    resolved_at: datetime | None
    source: str


class ResolutionSource(Protocol):
    def fetch_resolution(self, *, market_id: str) -> ResolutionQuote: ...


class CloseQuote(Protocol):
    closed: bool
    price_usd: Decimal | None
    reason: str | None
    funding_paid_usd: Decimal | None
    closed_at: datetime | None
    source: str


class CloseSource(Protocol):
    def fetch_close(self, *, market_id: str) -> CloseQuote: ...


def checkback_id(case_id: str, horizon: str) -> str:
    digest = sha256(f"{case_id}:{horizon}".encode()).hexdigest()[:20]
    return f"cb_{digest}"


def schedule_checkbacks(
    case: CaseRecord,
    *,
    horizons: tuple[str, ...] | None = None,
) -> list[CheckBack]:
    """Create the check-backs for a recorded case. A skip gets the same set."""

    decided_at = require_utc(case.decided_at, "decided_at")
    chosen = horizons if horizons is not None else DEFAULT_HORIZONS[case.kind]
    if not chosen:
        raise ValueError("horizon config is empty")
    created: list[CheckBack] = []
    seen: set[str] = set()
    for horizon in chosen:
        if horizon in seen:
            continue
        seen.add(horizon)
        created.append(_new_checkback(case.id, horizon, decided_at))
    return created


def is_due(checkback: CheckBack, now: datetime) -> bool:
    now = require_utc(now, "now")
    if checkback.status != "pending":
        return False
    if checkback.next_retry_at is not None:
        return now >= checkback.next_retry_at
    return now >= require_utc(checkback.due_at, "due_at")


def run_due(
    checkbacks: list[CheckBack],
    case: CaseRecord,
    *,
    now: datetime,
    spot: SpotPriceSource | None = None,
    resolution: ResolutionSource | None = None,
    close: CloseSource | None = None,
) -> list[CheckBack]:
    """Run every check-back that is due. Others are returned unchanged."""

    now = require_utc(now, "now")
    ran: list[CheckBack] = []
    for checkback in checkbacks:
        if is_due(checkback, now):
            ran.append(
                run_checkback(
                    checkback,
                    case,
                    now=now,
                    spot=spot,
                    resolution=resolution,
                    close=close,
                )
            )
        else:
            ran.append(checkback)
    return ran


def run_checkback(
    checkback: CheckBack,
    case: CaseRecord,
    *,
    now: datetime,
    spot: SpotPriceSource | None = None,
    resolution: ResolutionSource | None = None,
    close: CloseSource | None = None,
) -> CheckBack:
    """Read one due check-back. known_at is now, never due_at."""

    now = _read_clock(checkback, case, now)
    if checkback.status == "failed":
        raise CheckBackClosed(checkback.id, checkback.status)
    if checkback.status == "settled":
        raise CheckBackClosed(checkback.id, checkback.status)
    if not is_due(checkback, now):
        raise CheckBackNotDue(checkback.id, checkback.due_at)
    return _read(
        checkback,
        case,
        now=now,
        spot=spot,
        resolution=resolution,
        close=close,
    )


def retry_checkback(
    checkback: CheckBack,
    case: CaseRecord,
    *,
    now: datetime,
    spot: SpotPriceSource | None = None,
    resolution: ResolutionSource | None = None,
    close: CloseSource | None = None,
) -> CheckBack:
    """Retry a failed or pending read. A clock earlier than known_at is refused."""

    now = _read_clock(checkback, case, now)
    if checkback.status == "settled":
        raise CheckBackClosed(checkback.id, checkback.status)
    return _read(
        checkback,
        case,
        now=now,
        spot=spot,
        resolution=resolution,
        close=close,
    )


def _read_clock(checkback: CheckBack, case: CaseRecord, now: datetime) -> datetime:
    now = require_utc(now, "now")
    decided_at = require_utc(case.decided_at, "decided_at")
    if now < decided_at:
        raise ValueError("read time is before decided_at")
    if checkback.known_at is not None and now < require_utc(checkback.known_at, "known_at"):
        raise KnownAtBackdate(checkback.known_at, now)
    return now


def _read(
    checkback: CheckBack,
    case: CaseRecord,
    *,
    now: datetime,
    spot: SpotPriceSource | None,
    resolution: ResolutionSource | None,
    close: CloseSource | None,
) -> CheckBack:
    horizon = checkback.horizon
    try:
        if horizon in TIMED_HORIZONS:
            if spot is None:
                raise MissingSource(horizon)
            if not case.instrument.mint:
                raise MissingSource(horizon)
            quote = spot.fetch_spot_price(chain=case.instrument.chain, mint=case.instrument.mint)
            price = _exit_price(quote)
            if price is None:
                return _fail(checkback, now=now, error="missing_price")
            return _succeed(
                checkback,
                now=now,
                price=price,
                liquidity=quote.liquidity_usd,
                source=quote.source,
            )
        if horizon == "resolution":
            if resolution is None or not case.instrument.market_id:
                raise MissingSource(horizon)
            quote = resolution.fetch_resolution(market_id=case.instrument.market_id)
            return _resolution(checkback, now=now, quote=quote)
        if horizon in {"close", "liquidation"}:
            if close is None or not case.instrument.market_id:
                raise MissingSource(horizon)
            quote = close.fetch_close(market_id=case.instrument.market_id)
            return _close(checkback, now=now, quote=quote)
        raise ValueError(f"unknown horizon {horizon}")
    except (MissingSource, KnownAtBackdate, ValueError):
        raise
    except Exception as exc:
        return _fail(checkback, now=now, error=_safe_error(exc))


def _exit_price(quote: SpotQuote) -> Decimal | None:
    if quote.dead or (quote.liquidity_usd is not None and quote.liquidity_usd == 0):
        return Decimal(0)
    return quote.price_usd


def _succeed(
    checkback: CheckBack,
    *,
    now: datetime,
    price: Decimal | None,
    liquidity: Decimal | None,
    source: str,
    resolution: str | None = None,
    close_reason: str | None = None,
    funding_paid_usd: Decimal | None = None,
    event_at: datetime | None = None,
) -> CheckBack:
    return checkback.model_copy(
        update={
            "status": "settled",
            "known_at": now,
            "price_usd": price,
            "liquidity_usd": liquidity,
            "resolution": resolution,
            "close_reason": close_reason,
            "funding_paid_usd": funding_paid_usd,
            "event_at": event_at,
            "attempts": checkback.attempts + 1,
            "retries": checkback.retries,
            "next_retry_at": None,
            "error": None,
            "source": source,
        }
    )


def _fail(checkback: CheckBack, *, now: datetime, error: str) -> CheckBack:
    attempts = checkback.attempts + 1
    retries = max(0, attempts - 1)
    if retries >= MAX_RETRIES:
        return checkback.model_copy(
            update={
                "status": "failed",
                "known_at": now,
                "attempts": attempts,
                "retries": retries,
                "next_retry_at": None,
                "error": error,
            }
        )
    return checkback.model_copy(
        update={
            "status": "pending",
            "known_at": now,
            "attempts": attempts,
            "retries": retries,
            "next_retry_at": now + RETRY_BACKOFF[retries],
            "error": error,
        }
    )


def _still_open(checkback: CheckBack, *, now: datetime, source: str) -> CheckBack:
    return checkback.model_copy(
        update={
            "status": "pending",
            "known_at": now,
            "next_retry_at": now + RESOLUTION_POLL,
            "error": None,
            "source": source,
        }
    )


def _resolution(checkback: CheckBack, *, now: datetime, quote: ResolutionQuote) -> CheckBack:
    if not quote.resolved:
        if checkback.max_due_at is not None and now >= checkback.max_due_at:
            return checkback.model_copy(
                update={
                    "status": "failed",
                    "known_at": now,
                    "attempts": checkback.attempts + 1,
                    "next_retry_at": None,
                    "error": "resolution_timeout",
                    "source": quote.source,
                }
            )
        return _still_open(checkback, now=now, source=quote.source)
    if quote.outcome not in {"yes", "no"}:
        return _fail(checkback, now=now, error="resolution_missing")
    event_at = quote.resolved_at
    if event_at is not None:
        event_at = require_utc(event_at, "resolved_at")
    return _succeed(
        checkback,
        now=now,
        price=None,
        liquidity=None,
        source=quote.source,
        resolution=quote.outcome,
        event_at=event_at,
    )


def _close(checkback: CheckBack, *, now: datetime, quote: CloseQuote) -> CheckBack:
    if not quote.closed:
        return _still_open(checkback, now=now, source=quote.source)
    if quote.price_usd is None:
        return _fail(checkback, now=now, error="missing_price")
    reason = quote.reason if quote.reason in {"close", "liquidation"} else "close"
    event_at = quote.closed_at
    if event_at is not None:
        event_at = require_utc(event_at, "closed_at")
    return _succeed(
        checkback,
        now=now,
        price=quote.price_usd,
        liquidity=None,
        source=quote.source,
        close_reason=reason,
        funding_paid_usd=quote.funding_paid_usd,
        event_at=event_at,
    )


def _new_checkback(case_id: str, horizon: str, decided_at: datetime) -> CheckBack:
    if horizon in TIMED_HORIZONS:
        due_at = decided_at + TIMED_HORIZONS[horizon]
        max_due = None
    elif horizon in EVENT_HORIZONS:
        due_at = decided_at
        max_due = decided_at + RESOLUTION_MAX if horizon == "resolution" else None
    else:
        raise ValueError(f"unknown horizon {horizon}")
    return CheckBack(
        id=checkback_id(case_id, horizon),
        case_id=case_id,
        horizon=horizon,
        due_at=due_at,
        status="pending",
        max_due_at=max_due,
        inputs=(case_id,),
    )


def _safe_error(exc: Exception) -> str:
    text = str(exc).replace("\n", " ")
    return text[:200] if text else exc.__class__.__name__
