"""Build the replay set from public history: Jupiter Predict resolutions and CoinGecko spot.

Every number in the output comes from one cached HTTP response whose url and fetch time
travel with the case. Nothing is inferred forward: decision facts are read at or before the
decision time, outcomes from documents published after it.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time as clock_time, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Sequence

from evals.replay import build as build_store
from evals.set import ReplayItem, ReplaySet, ReplaySetError, Source
from prior.adapters.jupiter_predict import Market, facts_for
from prior.core.models import Case, CheckBackReading, Execution, Instrument, Size, Snapshot
from prior.core.time import as_utc
from prior.services.checkback import checkback_id

ATTRIBUTION = "Data by Coingecko API"
JUPITER_EVENTS = (
    "https://api.jup.ag/prediction/v1/events"
    "?status=resolved&category={category}&limit=50&start={start}&end={end}"
)
PREDICTION_CATEGORIES = ("crypto",)
POLYMARKET_HISTORY = (
    "https://clob.polymarket.com/prices-history"
    "?market={token}&startTs={start}&endTs={end}&fidelity=60"
)
POLYMARKET_EVENT = "https://polymarket.com/event/{slug}"
COINGECKO_MARKETS = (
    "https://api.coingecko.com/api/v3/coins/markets"
    "?vs_currency=usd&category=solana-meme-coins&order=market_cap_desc&per_page=250&page=1"
)
COINGECKO_RANGE = (
    "https://api.coingecko.com/api/v3/coins/{coin}/market_chart/range"
    "?vs_currency=usd&from={start}&to={end}"
)
SOL = "solana"
WINDOWS = (
    (datetime(2026, 9, 1, tzinfo=timezone.utc), datetime(2026, 11, 1, tzinfo=timezone.utc)),
    (datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 12, 3, tzinfo=timezone.utc)),
)
WINDOW_LO = WINDOWS[0][0]
WINDOW_HI = datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc)
GRID_START = date(2026, 9, 7)
GRID_WEEKS = 13
ENTRY_TOLERANCE = timedelta(hours=1)
READ_TOLERANCE = timedelta(hours=2)
MAX_PAGES = 512
MIN_HISTORY_POINTS = 8
HISTORY_DAYS = 7
PREDICTION_HORIZON = "resolution"
SPOT_PRIMARY = "24h"
SPOT_HORIZONS = {"1h": timedelta(hours=1), "6h": timedelta(hours=6), "24h": timedelta(hours=24), "7d": timedelta(days=7)}
SPOT_AGENT = "ag_replay_spot"
PREDICTION_AGENT = "ag_replay_prediction"
PRE_DECISION_READS = ("1h", "24h", "7d")
DEFAULT_PANEL = 40
PACE = {"api.jup.ag": 1.1, "clob.polymarket.com": 0.3, "api.coingecko.com": 3.0}
MAX_TRIES = 6
USER_AGENT = "prior-replay-set/1.0"


class BuildError(RuntimeError):
    """Public history did not give the set a case it could defend."""


class _Pacer:
    """One clock per host: sleep out the gap, and widen it when the host pushes back."""

    def __init__(self) -> None:
        self._floor = dict(PACE)
        self._pace = dict(PACE)
        self._last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        gap = self._pace.get(host, 1.0) - (time.monotonic() - self._last.get(host, 0.0))
        if gap > 0:
            time.sleep(gap)
        self._last[host] = time.monotonic()

    def slow(self, host: str) -> None:
        self._pace[host] = min(self._pace.get(host, 1.0) * 2.0, 60.0)

    def ease(self, host: str) -> None:
        self._pace[host] = max(self._pace.get(host, 1.0) * 0.9, self._floor.get(host, 1.0))


@dataclass(frozen=True, slots=True)
class Fetched:
    body: Any
    url: str
    fetched_at: datetime


class Cache:
    """One response per url, kept on disk so a rebuild never needs the network."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._pacer = _Pacer()

    def get(self, url: str, name: str) -> Fetched:
        path = self.root / name
        if path.exists():
            return Fetched(json.loads(path.read_text(encoding="utf-8")), url, _mtime(path))
        host = urllib.parse.urlsplit(url).netloc
        body = self._read(url, host)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body, sort_keys=True), encoding="utf-8")
        return Fetched(body, url, _mtime(path))

    def _read(self, url: str, host: str) -> Any:
        delay = 4.0
        for attempt in range(MAX_TRIES):
            self._pacer.wait(host)
            request = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
            )
            try:
                with urllib.request.urlopen(request, timeout=90) as response:
                    body = json.loads(response.read().decode())
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504):
                    self._pacer.slow(host)
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise BuildError(f"{url} answered {exc.code}") from exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                time.sleep(delay)
                delay *= 2
                continue
            self._pacer.ease(host)
            return body
        raise BuildError(f"{url} did not answer after {MAX_TRIES} tries")


def prediction_items(
    cache: Cache,
    *,
    categories: Sequence[str] = PREDICTION_CATEGORIES,
    window: tuple[datetime, datetime] = (WINDOW_LO, WINDOW_HI),
    limit: int | None = None,
) -> tuple[list[ReplayItem], list[str]]:
    """One case per resolved Jupiter Predict market that had a tradable price 24h before it resolved."""

    events, pages = _events(cache, categories)
    items: list[ReplayItem] = []
    dropped: dict[str, int] = {}
    for category, event, market in _resolved_markets(events, window_lo=window[0], window_hi=window[1]):
        resolve_at = _epoch(market["resolveAt"])
        decided_at = resolve_at - timedelta(hours=24)
        if market["openTime"] and _epoch(market["openTime"]) > decided_at:
            dropped["opened_after_cutoff"] = dropped.get("opened_after_cutoff", 0) + 1
            continue
        tokens = market.get("clobTokenIds") or []
        if not tokens:
            dropped["no_clob_token"] = dropped.get("no_clob_token", 0) + 1
            continue
        history = _history(cache, tokens[0], decided_at)
        points = _points(history)
        entry = _at_or_before(points, decided_at, ENTRY_TOLERANCE)
        dense = _between(points, decided_at - timedelta(days=HISTORY_DAYS), decided_at)
        if entry is None or len(dense) < MIN_HISTORY_POINTS:
            dropped["thin_price_history"] = dropped.get("thin_price_history", 0) + 1
            continue
        probability = entry[1]
        if not 0.0 < probability < 1.0:
            dropped["price_outside_contract"] = dropped.get("price_outside_contract", 0) + 1
            continue
        items.append(
            _prediction_item(cache, category, event, market, decided_at, probability, entry[0], dense, tokens[0])
        )
        if limit is not None and len(items) >= limit:
            break
    return items, _prediction_notes(items, dropped, pages, categories)


def _prediction_notes(
    items: Sequence[ReplayItem],
    dropped: dict[str, int],
    pages: int,
    categories: Sequence[str],
) -> list[str]:
    """Name every drop and every category drawn on, so a short set is not read as the whole source."""

    counted: dict[str, int] = {}
    for item in items:
        name = str(item.case.snapshot.facts.get("category") or "untagged")
        counted[name] = counted.get(name, 0) + 1
    drawn = ", ".join(f"{name}: {count}" for name, count in sorted(counted.items()))
    return [
        *_dropped(dropped),
        f"pages: {pages}",
        f"categories queried: {', '.join(categories)}",
        f"cases by event category: {drawn or 'none'}",
    ]


def _prediction_item(
    cache: Cache,
    category: str,
    event: dict[str, Any],
    market: dict[str, Any],
    decided_at: datetime,
    probability: float,
    entry_at: datetime,
    dense: tuple[tuple[datetime, float], ...],
    token: str,
) -> ReplayItem:
    market_id = market["marketId"]
    case_id = f"case_replay_pred_{_slug(market_id)}"
    resolve_at = _epoch(market["resolveAt"])
    slug = (event.get("metadata") or {}).get("slug")
    event_url = POLYMARKET_EVENT.format(slug=slug) if slug else ""
    row = Market(
        market_id=market_id,
        event_id=event.get("eventId"),
        title=market.get("title") or market_id,
        event_title=(event.get("metadata") or {}).get("title"),
        category=event.get("category"),
        status=market.get("status"),
        result=market.get("result"),
        close_time=_epoch(market["closeTime"]) if market.get("closeTime") else None,
        resolve_at=resolve_at,
        resolve_at_raw=market.get("resolveAt"),
        buy_yes_micro=round(probability * 1_000_000),
        buy_no_micro=None,
        provider=market.get("provider"),
        rules_primary=market.get("rulesPrimary"),
        raw_status_present="status" in market,
        raw_result_present="result" in market,
    )
    facts = facts_for(row, None)
    prior_day = _at_or_before(dense, decided_at - timedelta(hours=24), ENTRY_TOLERANCE)
    facts.update(
        {
            "implied_probability_source": "polymarket clob prices-history mid at the decision",
            "implied_probability_at": _iso(entry_at),
            "hours_to_close": round((row.close_time - decided_at).total_seconds() / 3600.0, 3)
            if row.close_time
            else None,
            "days_open": round((decided_at - _epoch(market["openTime"])).total_seconds() / 86400.0, 3)
            if market.get("openTime")
            else None,
            "price_history_points_7d": len(dense),
        }
    )
    if prior_day is not None:
        facts["implied_probability_24h_ago"] = prior_day[1]
    instrument = Instrument(
        chain="solana",
        mint=market_id,
        symbol=row.title,
        market_id=market_id,
        venue="polymarket",
    )
    case = Case(
        id=case_id,
        agent_id=PREDICTION_AGENT,
        env="test",
        kind="prediction",
        action="bet_yes",
        instrument=instrument,
        decided_at=decided_at,
        snapshot=Snapshot(seen_at=entry_at, facts=facts),
        reasoning="Replay case: hold the YES side at the market's own implied price, 24h before resolution.",
        recorded_at=decided_at,
        known_at=decided_at,
        synthetic=False,
        size=Size(quote_ccy="USDC", quote_amount=10.0, probability=probability),
    )
    execution = Execution(
        case_id=case_id,
        version=1,
        status="not_sent",
        quote_price=probability,
        recorded_by="evals.build",
        known_at=decided_at,
        synthetic=False,
    )
    reading = CheckBackReading(
        id=_reading_id(case_id, PREDICTION_HORIZON),
        checkback_id=checkback_id(case_id, PREDICTION_HORIZON),
        case_id=case_id,
        horizon=PREDICTION_HORIZON,
        due_at=decided_at,
        status="settled",
        known_at=resolve_at,
        attempts=1,
        resolution=market["result"],
        source=event_url or JUPITER_EVENTS.format(category=category, start=0, end=50),
        synthetic=False,
    )
    sources = (
        Source(
            kind="polymarket_price_history",
            url=_history_url(token, decided_at),
            fetched_at=cache.get(_history_url(token, decided_at), _history_path(token, decided_at)).fetched_at,
            observed_at=entry_at,
            used_for="decision",
        ),
        Source(
            kind="jupiter_predict_events",
            url=JUPITER_EVENTS.format(category=category, start=0, end=50),
            fetched_at=cache.get(
                JUPITER_EVENTS.format(category=category, start=0, end=50), f"events/{category}-p0.json"
            ).fetched_at,
            observed_at=resolve_at,
            used_for="outcome",
        ),
    )
    return ReplayItem(case=case, execution=execution, readings=(reading,), sources=sources)


def spot_items(cache: Cache, *, panel: int = DEFAULT_PANEL, limit: int | None = None) -> tuple[list[ReplayItem], list[str]]:
    """One case per (memecoin, Monday) on the 13-week grid, bought at the bucket price and read 24h later."""

    coins = _coins(cache)[:panel]
    symbols = _symbols(cache)
    sol_chart = _chart(cache, SOL)
    if sol_chart is None:
        raise BuildError("no cached SOL history, so no spot case can be read")
    sol = sol_chart[0]
    items: list[ReplayItem] = []
    dropped: dict[str, int] = {}
    for coin in coins:
        chart = _chart(cache, coin)
        if chart is None:
            dropped["no_coin_history"] = dropped.get("no_coin_history", 0) + 1
            continue
        prices, caps, volumes = chart
        for week in range(GRID_WEEKS):
            decided_at = datetime.combine(GRID_START + timedelta(weeks=week), clock_time(), tzinfo=timezone.utc)
            item = _spot_item(
                cache,
                coin,
                decided_at,
                prices,
                caps,
                volumes,
                sol,
                symbols.get(coin, coin.upper()),
                dropped,
            )
            if item is not None:
                items.append(item)
                if limit is not None and len(items) >= limit:
                    return items, _spot_notes(items, dropped)
    return items, _spot_notes(items, dropped)


def _spot_notes(items: list[ReplayItem], dropped: dict[str, int]) -> list[str]:
    """Say which horizons a case could not be read at, so a short series is not mistaken for a full one."""

    notes = _dropped(dropped)
    absent = {
        horizon: sum(1 for item in items if horizon not in {row.horizon for row in item.readings})
        for horizon in SPOT_HORIZONS
    }
    gaps = ", ".join(f"{horizon}: {count}" for horizon, count in absent.items() if count)
    if gaps:
        notes.append(
            f"readings: {sum(1 for item in items if len(item.readings) < len(SPOT_HORIZONS))} of {len(items)} "
            f"spot cases carry fewer than {len(SPOT_HORIZONS)} readings, because the series holds no point inside "
            f"the {READ_TOLERANCE} read tolerance ({gaps})"
        )
    return notes


def _spot_item(
    cache: Cache,
    coin: str,
    decided_at: datetime,
    prices: tuple[tuple[datetime, float], ...],
    caps: dict[datetime, float],
    volumes: dict[datetime, float],
    sol: tuple[tuple[datetime, float], ...],
    symbol: str,
    dropped: dict[str, int],
) -> ReplayItem | None:
    entry = _at_or_before(prices, decided_at, ENTRY_TOLERANCE)
    sol_entry = _at_or_before(sol, decided_at, ENTRY_TOLERANCE)
    ios = _at_or_after(sol, decided_at + SPOT_HORIZONS[SPOT_PRIMARY], READ_TOLERANCE)
    if entry is None or entry[1] <= 0 or sol_entry is None or ios is None:
        dropped["no_hourly_window"] = dropped.get("no_hourly_window", 0) + 1
        return None
    readings: list[CheckBackReading] = []
    for horizon, span in SPOT_HORIZONS.items():
        point = _at_or_after(prices, decided_at + span, READ_TOLERANCE)
        sol_point = _at_or_after(sol, decided_at + span, READ_TOLERANCE)
        if point is None:
            continue
        readings.append(
            CheckBackReading(
                id=_reading_id(f"case_replay_spot_{_slug(coin)}_{decided_at:%Y%m%d}", horizon),
                checkback_id=checkback_id(f"case_replay_spot_{_slug(coin)}_{decided_at:%Y%m%d}", horizon),
                case_id=f"case_replay_spot_{_slug(coin)}_{decided_at:%Y%m%d}",
                horizon=horizon,
                due_at=decided_at + span,
                status="settled",
                known_at=point[0],
                attempts=1,
                price_usd=point[1],
                sol_price_usd=sol_point[1] if sol_point else None,
                source=_range_url(coin, point[0]),
                synthetic=False,
            )
        )
    if not any(row.horizon == SPOT_PRIMARY for row in readings):
        dropped["no_24h_read"] = dropped.get("no_24h_read", 0) + 1
        return None
    case_id = f"case_replay_spot_{_slug(coin)}_{decided_at:%Y%m%d}"
    facts: dict[str, Any] = {
        "price_usd": entry[1],
        "price_usd_status": "present",
        "price_usd_source": "coingecko market_chart/range hourly bucket at the decision",
        "price_usd_at": _iso(entry[0]),
        "sol_price_usd": sol_entry[1],
        "sol_price_usd_status": "present",
        "sol_price_usd_source": "coingecko market_chart/range hourly bucket at the decision",
        "sol_price_attribution": ATTRIBUTION,
        "market_cap_usd": caps.get(entry[0]),
        "volume_usd": volumes.get(entry[0]),
        "volume_usd_meaning": "coingecko hourly bucket volume, not a rolling 24h",
        "execution": "paper",
        "history_points_7d": len(_between(prices, decided_at - timedelta(days=HISTORY_DAYS), decided_at)),
    }
    for name in PRE_DECISION_READS:
        span = SPOT_HORIZONS[name]
        back = _at_or_before(prices, decided_at - span, ENTRY_TOLERANCE)
        if back is not None and back[1] > 0:
            facts[f"return_{name}_pct"] = (entry[1] - back[1]) / back[1] * 100.0
    sol_back = _at_or_before(sol, decided_at - SPOT_HORIZONS[SPOT_PRIMARY], ENTRY_TOLERANCE)
    if sol_back is not None and sol_back[1] > 0:
        facts["sol_return_24h_pct"] = (sol_entry[1] - sol_back[1]) / sol_back[1] * 100.0
    case = Case(
        id=case_id,
        agent_id=SPOT_AGENT,
        env="test",
        kind="spot",
        action="buy",
        instrument=Instrument(
            chain="solana",
            mint=coin,
            symbol=symbol,
            market_id=coin,
            venue="coingecko",
        ),
        decided_at=decided_at,
        snapshot=Snapshot(seen_at=entry[0], facts=facts),
        reasoning="Replay case: buy the token at its decision-time bucket price and read it 24h later.",
        recorded_at=decided_at,
        known_at=decided_at,
        synthetic=False,
        size=Size(quote_ccy="USDC", quote_amount=100.0),
    )
    execution = Execution(
        case_id=case_id,
        version=1,
        status="not_sent",
        quote_price=entry[1],
        recorded_by="evals.build",
        known_at=decided_at,
        synthetic=False,
    )
    sources = (
        Source(
            kind="coingecko_coin_market_chart_range",
            url=_range_url(coin, entry[0]),
            fetched_at=_series_fetched_at(cache, coin),
            observed_at=entry[0],
            used_for="decision",
        ),
        Source(
            kind="coingecko_solana_market_chart_range",
            url=_range_url(SOL, sol_entry[0]),
            fetched_at=_series_fetched_at(cache, SOL),
            observed_at=sol_entry[0],
            used_for="decision",
        ),
        Source(
            kind="coingecko_coin_market_chart_range",
            url=_range_url(coin, readings[-1].known_at),
            fetched_at=_series_fetched_at(cache, coin),
            observed_at=max(row.known_at for row in readings),
            used_for="outcome",
        ),
    )
    return ReplayItem(case=case, execution=execution, readings=tuple(readings), sources=sources)


def _events(
    cache: Cache, categories: Sequence[str] = PREDICTION_CATEGORIES
) -> tuple[list[tuple[str, dict[str, Any]]], int]:
    """Every resolved page of each category, paged to exhaustion, each event tagged with its query."""

    events: list[tuple[str, dict[str, Any]]] = []
    pages = 0
    for category in categories:
        found, read = _category_events(cache, category)
        events.extend(found)
        pages += read
    if not events:
        raise BuildError("no Jupiter Predict events in the cache")
    return events, pages


def _category_events(cache: Cache, category: str) -> tuple[list[tuple[str, dict[str, Any]]], int]:
    events: list[tuple[str, dict[str, Any]]] = []
    read = 0
    for page in range(MAX_PAGES):
        start = page * 50
        url = JUPITER_EVENTS.format(category=category, start=start, end=start + 50)
        try:
            body = cache.get(url, f"events/{category}-p{page}.json").body
        except BuildError:
            break
        read += 1
        rows = [row for row in body.get("data") or () if isinstance(row, dict)]
        events.extend((category, row) for row in rows)
        if not rows or not (body.get("pagination") or {}).get("hasNext"):
            break
    return events, read


def _resolved_markets(
    events: Sequence[tuple[str, dict[str, Any]]],
    *,
    window_lo: datetime = WINDOW_LO,
    window_hi: datetime = WINDOW_HI,
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    rows: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for category, event in events:
        for market in event.get("markets") or ():
            if not isinstance(market, dict):
                continue
            if market.get("status") != "closed" or market.get("result") not in ("yes", "no"):
                continue
            raw = market.get("resolveAt")
            if not raw:
                continue
            if not (window_lo <= _epoch(raw) <= window_hi):
                continue
            rows.append((category, event, market))
    return sorted(rows, key=lambda row: (_epoch(row[2]["resolveAt"]), row[2].get("marketId") or ""))


def _history_window(decided_at: datetime) -> tuple[int, int]:
    """The series window ends at the decision instant: interval=max answers a trailing 30 days, not the market's life."""

    return (
        int((decided_at - timedelta(days=HISTORY_DAYS)).timestamp()),
        int(decided_at.timestamp()),
    )


def _history_url(token: str, decided_at: datetime) -> str:
    start, end = _history_window(decided_at)
    return POLYMARKET_HISTORY.format(token=token, start=start, end=end)


def _history_path(token: str, decided_at: datetime) -> str:
    start, end = _history_window(decided_at)
    return f"hist/{token}-{start}-{end}.json"


def _history(cache: Cache, token: str, decided_at: datetime) -> Any:
    return cache.get(_history_url(token, decided_at), _history_path(token, decided_at)).body


def _points(body: Any) -> tuple[tuple[datetime, float], ...]:
    rows: list[tuple[datetime, float]] = []
    for row in (body or {}).get("history") or ():
        try:
            at = datetime.fromtimestamp(float(row["t"]), tz=timezone.utc)
            value = float(row["p"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        rows.append((at, value))
    return tuple(sorted(rows, key=lambda row: row[0]))


def _coins(cache: Cache) -> tuple[str, ...]:
    body = cache.get(COINGECKO_MARKETS, "cg/coins.json").body
    rows = [row for row in body or () if isinstance(row, dict) and row.get("id")]
    if not rows:
        raise BuildError("no memecoin panel in the cache")
    return tuple(row["id"] for row in rows)


def _chart(
    cache: Cache, coin: str
) -> tuple[tuple[tuple[datetime, float], ...], dict[datetime, float], dict[datetime, float]] | None:
    """One pass over a coin's cached windows: prices, market caps, and volumes, all at once."""

    rows: list[tuple[datetime, float]] = []
    caps: dict[datetime, float] = {}
    volumes: dict[datetime, float] = {}
    for index, (start, end) in enumerate(WINDOWS):
        url = COINGECKO_RANGE.format(coin=coin, start=int(start.timestamp()), end=int(end.timestamp()))
        try:
            body = cache.get(url, f"cg/{coin}-w{index + 1}.json").body
        except BuildError:
            return None
        for key, target in (("prices", rows), ("market_caps", caps), ("total_volumes", volumes)):
            for row in (body or {}).get(key) or ():
                try:
                    at = datetime.fromtimestamp(float(row[0]) / 1000.0, tz=timezone.utc)
                    value = float(row[1])
                except (IndexError, TypeError, ValueError, OverflowError):
                    continue
                if key == "prices":
                    rows.append((at, value))
                else:
                    target[at] = value
    if not rows:
        return None
    return tuple(sorted(rows, key=lambda row: row[0])), caps, volumes


def _symbols(cache: Cache) -> dict[str, str]:
    symbols: dict[str, str] = {}
    for row in cache.get(COINGECKO_MARKETS, "cg/coins.json").body or ():
        if isinstance(row, dict) and row.get("id") and row.get("symbol"):
            symbols[row["id"]] = str(row["symbol"]).upper()
    return symbols


def _series_fetched_at(cache: Cache, coin: str) -> datetime:
    times = [
        _mtime(cache.root / f"cg/{coin}-w{index + 1}.json")
        for index in range(len(WINDOWS))
        if (cache.root / f"cg/{coin}-w{index + 1}.json").exists()
    ]
    if not times:
        raise BuildError(f"no cached CoinGecko history for {coin}")
    return max(times)


def _range_url(coin: str, at: datetime) -> str:
    for start, end in WINDOWS:
        if start <= at < end:
            return COINGECKO_RANGE.format(coin=coin, start=int(start.timestamp()), end=int(end.timestamp()))
    raise BuildError(f"{at.isoformat()} is outside every CoinGecko window")


def _at_or_before(
    points: tuple[tuple[datetime, float], ...], target: datetime, tolerance: timedelta
) -> tuple[datetime, float] | None:
    best: tuple[datetime, float] | None = None
    for at, value in points:
        if at > target:
            break
        best = (at, value)
    if best is None or target - best[0] > tolerance:
        return None
    return best


def _at_or_after(
    points: tuple[tuple[datetime, float], ...], target: datetime, tolerance: timedelta
) -> tuple[datetime, float] | None:
    for at, value in points:
        if at >= target:
            return (at, value) if at - target <= tolerance else None
    return None


def _between(
    points: tuple[tuple[datetime, float], ...], start: datetime, end: datetime
) -> tuple[tuple[datetime, float], ...]:
    return tuple((at, value) for at, value in points if start <= at <= end)


def _reading_id(case_id: str, horizon: str) -> str:
    return f"rd_{sha256(f'{case_id}:{horizon}:replay'.encode()).hexdigest()[:24]}"


def _epoch(raw: Any) -> datetime:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return datetime.fromtimestamp(float(raw), tz=timezone.utc)
    if isinstance(raw, str):
        text = raw.strip()
        if text.replace(".", "", 1).isdigit():
            return datetime.fromtimestamp(float(text), tz=timezone.utc)
        return as_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    raise BuildError(f"{raw!r} is not a timestamp")


def _mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def _slug(value: str) -> str:
    kept = [ch.lower() if ch.isalnum() else "_" for ch in value]
    return "".join(kept).strip("_")[:48] or sha256(value.encode()).hexdigest()[:12]


def _iso(value: datetime) -> str:
    return as_utc(value).isoformat().replace("+00:00", "Z")


def _dropped(dropped: dict[str, int]) -> list[str]:
    return [f"{key}: {value}" for key, value in sorted(dropped.items())]


def build(cache: str | Path, *, panel: int = DEFAULT_PANEL, prediction_limit: int | None = None,
          spot_limit: int | None = None, prediction_categories: Sequence[str] = PREDICTION_CATEGORIES,
          prediction_window: tuple[datetime, datetime] = (WINDOW_LO, WINDOW_HI),
          predictions_only: bool = False) -> tuple[ReplaySet, list[str]]:
    """Assemble the set, recall every case at its own cutoff through a temp store, and return it."""

    cached = Cache(cache)
    predictions, prediction_notes = prediction_items(
        cached, categories=prediction_categories, window=prediction_window, limit=prediction_limit
    )
    spots, spot_notes = ([], []) if predictions_only else spot_items(cached, panel=panel, limit=spot_limit)
    items = tuple(predictions + spots)
    if not items:
        raise BuildError("public history produced no case")
    with tempfile.TemporaryDirectory(prefix="prior-replay-build-") as tmp:
        path = build_store(items, Path(tmp) / "build.db", force=True)
        from prior.store import Store

        store = Store(path)
        try:
            recalled = {case.id: case.recalled for case in store.cases(as_of=datetime.now(timezone.utc))}
        finally:
            store.close()
    filled: list[ReplayItem] = []
    for item in items:
        memory = recalled.get(item.case.id)
        if memory is None:
            raise BuildError(f"{item.case.id} was not recalled by the rebuild")
        filled.append(
            ReplayItem(
                case=item.case.model_copy(update={"recalled": memory}),
                execution=item.execution,
                readings=item.readings,
                sources=item.sources,
            )
        )
    built_at = datetime.now(timezone.utc)
    name = f"Prior replay set, {len(filled)} cases, Sep to Nov 2026"
    notes = (
        f"spot {len(spots)} cases on the {GRID_WEEKS}-week Monday grid, {len({i.case.instrument.mint for i in spots})} "
        "memecoins chosen by market cap at build time: the panel is a survivor frame, so tokens that died before it "
        "was drawn are absent",
        f"prediction {len(predictions)} cases, each decided 24h before a resolved Jupiter Predict market in "
        f"{', '.join(prediction_categories)} closed",
        "execution is paper: every case records status not_sent, a quote price, and no fill",
        "no on-chain facts: mint and freeze authority and pool liquidity are not in this set, because no Solana RPC "
        "was reachable, so the checklist's hard declines never fire on a replay case",
        "every decision fact is read at or before decided_at, every outcome from a document published after it",
        "spot prices, market caps and volumes come from the CoinGecko API, prediction markets and their resolutions "
        "from Jupiter Predict's public API. Data by Coingecko API",
        *prediction_notes,
        *spot_notes,
    )
    return (
        ReplaySet(name=name, items=tuple(filled), built_at=built_at, attribution=ATTRIBUTION, notes=notes),
        list(notes),
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    categories = tuple(name.strip() for name in args.categories.split(",") if name.strip())
    if not categories:
        raise BuildError("no prediction category was named")
    dataset, notes = build(
        args.cache,
        panel=args.panel,
        prediction_limit=args.predictions,
        spot_limit=args.spot,
        prediction_categories=categories,
        prediction_window=(
            datetime.combine(args.since, clock_time(), tzinfo=timezone.utc),
            datetime.combine(args.until, clock_time(23, 59, 59), tzinfo=timezone.utc),
        ),
        predictions_only=args.predictions_only,
    )
    path = dataset.write(args.out)
    counts: dict[str, int] = {}
    for item in dataset.items:
        counts[item.case.kind] = counts.get(item.case.kind, 0) + 1
    print(f"wrote\t{path}")
    print(f"cases\t{len(dataset.items)}")
    for kind, count in sorted(counts.items()):
        print(f"{kind}\t{count}")
    for note in notes:
        print(f"note\t{note}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m evals.build",
        description="Build the replay set from cached public history.",
    )
    parser.add_argument("--cache", default=str(Path.home() / ".capy/work/mim102"), help="response cache root")
    parser.add_argument("--out", default="evals/dataset.json", help="where to write the frozen set")
    parser.add_argument("--panel", type=int, default=DEFAULT_PANEL, help="memecoins to draw cases from")
    parser.add_argument("--predictions", type=int, default=None, help="stop after this many prediction cases")
    parser.add_argument("--spot", type=int, default=None, help="stop after this many spot cases")
    parser.add_argument(
        "--categories",
        default=",".join(PREDICTION_CATEGORIES),
        help="comma-separated Jupiter Predict categories to draw prediction cases from",
    )
    parser.add_argument("--since", type=date.fromisoformat, default=WINDOW_LO.date(), help="first resolve date")
    parser.add_argument("--until", type=date.fromisoformat, default=WINDOW_HI.date(), help="last resolve date")
    parser.add_argument(
        "--predictions-only",
        action="store_true",
        help="write a set of prediction cases alone, without the spot grid",
    )
    return parser


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (BuildError, ReplaySetError) as error:
        print(f"evals.build: {error}", file=sys.stderr)
        sys.exit(1)
