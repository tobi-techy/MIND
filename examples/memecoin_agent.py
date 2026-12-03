"""Record one memecoin decision twice: with Prior recall, and without.

The checklist is tracemind.decision.decide in both arms. This script does not
sign, does not send a transaction, and does not invent a price. A Jupiter
order is requested without ``taker``, so the response has no transaction to
sign. Entry price is the order's ``outUsdValue`` over whole tokens, using
``decimals`` from the Price API. If either is missing, ``price_usd`` is omitted.

Check-backs for a decision made now are left pending. A separate read of pool
hour candles shows a late read using the due candle, or marking the horizon
late when that candle is absent. It does not stamp 1h, 6h, and 24h with one
now-price. The store's check-back runner is not modified.
"""

from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from prior.adapters.horizons import read_horizons
from prior.adapters.jupiter import extract_jupiter
from prior.core.models import Case, Instrument, Recalled, Snapshot
from prior.core.time import as_utc
from prior.recall import recall
from prior.store.sqlite import Store
from tracemind.decision import decide
from tracemind.models import Context, Fact

SOL_MINT = "So11111111111111111111111111111111111111112"
TOKEN_PROGRAMS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
}
USER_AGENT = "prior-memecoin-record/0.1"
QUOTE_LAMPORTS = 10_000_000
JUPITER_GAP_SECONDS = 2.1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    client = Http()
    pools = trending_pools(client)
    checked: list[dict[str, Any]] = []
    accepted: dict[str, Any] | None = None
    for pool in pools:
        if len(checked) >= args.limit:
            break
        row = inspect_pool(client, pool, started)
        checked.append(row)
        if row.get("decision") == "accept" and accepted is None:
            accepted = row
    recorded = None
    if accepted is not None:
        recorded = record_pair(args.out / "cases.sqlite", accepted, client)
    horizon_demo = None
    if accepted is not None and accepted.get("pool"):
        horizon_demo = demonstrate_horizons(client, accepted["pool"], started)
    summary = {
        "started_at": started.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "quote_lamports": QUOTE_LAMPORTS,
        "signed": False,
        "tokens_checked": checked,
        "accepted": accepted["mint"] if accepted else None,
        "recorded": recorded,
        "horizon_demo": horizon_demo,
        "price_usd": None if not recorded else recorded.get("price_usd"),
        "sol_price_usd": None if not recorded else recorded.get("sol_price_usd"),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, default=str) + "\n")
    print(json.dumps({"accepted": summary["accepted"], "checked": len(checked), "out": str(args.out)}))
    return 0


class Http:
    def __init__(self) -> None:
        self._last_jupiter = 0.0

    def get_json(self, url: str, *, jupiter: bool = False) -> tuple[datetime, Any]:
        if jupiter:
            wait = JUPITER_GAP_SECONDS - (time.monotonic() - self._last_jupiter)
            if wait > 0:
                time.sleep(wait)
        fetched_at = datetime.now(timezone.utc)
        request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                body = json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", errors="replace")
            raise RuntimeError(f"{exc.code} {url} {detail}") from exc
        if jupiter:
            self._last_jupiter = time.monotonic()
        return fetched_at, body

    def rpc(self, method: str, params: list[Any]) -> tuple[datetime, Any]:
        fetched_at = datetime.now(timezone.utc)
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        request = urllib.request.Request(
            "https://api.mainnet-beta.solana.com",
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(request, timeout=25) as response:
            body = json.load(response)
        return fetched_at, body


def trending_pools(client: Http) -> list[dict[str, Any]]:
    _, body = client.get_json(
        "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1&include=base_token"
    )
    tokens = {
        item["id"]: item
        for item in body.get("included") or []
        if item.get("type") == "token"
    }
    rows = []
    for pool in body.get("data") or []:
        base_id = ((pool.get("relationships") or {}).get("base_token") or {}).get("data", {}).get("id")
        token = tokens.get(base_id) or {}
        rows.append({"pool": pool, "token": token})
    return rows


def inspect_pool(client: Http, row: dict[str, Any], started: datetime) -> dict[str, Any]:
    pool = row["pool"]["attributes"]
    token = (row["token"].get("attributes") or {})
    mint = token.get("address")
    symbol = token.get("symbol") or "?"
    finding: dict[str, Any] = {
        "symbol": symbol,
        "mint": mint,
        "pool": pool.get("address"),
        "pool_created_at": pool.get("pool_created_at"),
        "geckoterminal_reserve_usd": _float(pool.get("reserve_in_usd")),
    }
    if not isinstance(mint, str) or not mint:
        finding["decision"] = "unchecked"
        finding["reason"] = "trending pool had no base token address"
        return finding
    try:
        authority_at, authority = mint_authorities(client, mint)
    except Exception as exc:
        finding["decision"] = "unchecked"
        finding["reason"] = f"mint account unreadable: {exc.__class__.__name__}"
        return finding
    finding["authority"] = authority
    if authority.get("readable") is not True:
        finding["decision"] = "unchecked"
        finding["reason"] = authority.get("reason", "mint account unreadable")
        return finding
    try:
        price_at, prices = jupiter_prices(client, [mint, SOL_MINT])
    except Exception as exc:
        finding["decision"] = "unchecked"
        finding["reason"] = f"price source failed: {exc.__class__.__name__}"
        return finding
    token_price = prices.get(mint)
    sol_price = prices.get(SOL_MINT)
    finding["price_api"] = token_price
    finding["sol_price_usd"] = None if sol_price is None else sol_price.get("usdPrice")
    if token_price is None:
        finding["decision"] = "unchecked"
        finding["reason"] = "Jupiter price response omitted this mint; no liquidity or age invented"
        return finding
    created = _parse_time(token_price.get("createdAt"))
    age_hours = None if created is None else (price_at - created).total_seconds() / 3600
    liquidity = token_price.get("liquidity")
    facts = {
        "mint_authority_active": Fact(
            value=authority["mint_authority_active"],
            as_of=authority_at,
            source="solana getAccountInfo mint COption",
        ),
        "freeze_authority_active": Fact(
            value=authority["freeze_authority_active"],
            as_of=authority_at,
            source="solana getAccountInfo mint COption",
        ),
        "liquidity_usd": Fact(
            value=liquidity,
            as_of=price_at,
            source="https://api.jup.ag/price/v3 liquidity",
        ),
        "token_age_hours": Fact(
            value=age_hours,
            as_of=price_at,
            source="https://api.jup.ag/price/v3 createdAt",
        ),
    }
    if not isinstance(liquidity, (int, float)) or isinstance(liquidity, bool):
        facts.pop("liquidity_usd")
        finding["liquidity_usd"] = None
    else:
        finding["liquidity_usd"] = liquidity
    if age_hours is None:
        facts.pop("token_age_hours")
        finding["token_age_hours"] = None
    else:
        finding["token_age_hours"] = age_hours
    decision_time = max(authority_at, price_at, started)
    context = Context(mint=mint, synthetic=False, facts=facts, decision_time=decision_time)
    without = decide(context, [])
    finding["decision"] = without.action
    finding["reason"] = without.reason
    finding["decision_time"] = decision_time
    finding["authority_as_of"] = authority_at
    finding["price_as_of"] = price_at
    finding["decimals"] = token_price.get("decimals")
    finding["symbol"] = symbol
    return finding


def record_pair(path: Path, accepted: dict[str, Any], client: Http) -> dict[str, Any]:
    mint = accepted["mint"]
    order_at, order = client.get_json(
        "https://api.jup.ag/swap/v2/order"
        f"?inputMint={SOL_MINT}&outputMint={mint}&amount={QUOTE_LAMPORTS}",
        jupiter=True,
    )
    order = dict(order)
    transaction = order.get("transaction")
    decimals = accepted.get("decimals")
    if isinstance(decimals, int) and not isinstance(decimals, bool):
        order["outputDecimals"] = decimals
    fields = extract_jupiter(order)
    quote_price = fields.get("quote_price")
    sol_price = accepted.get("sol_price_usd")
    facts: dict[str, Any] = {
        "mint_authority_active": accepted["authority"]["mint_authority_active"],
        "freeze_authority_active": accepted["authority"]["freeze_authority_active"],
        "liquidity_usd": accepted.get("liquidity_usd"),
        "token_age_hours": accepted.get("token_age_hours"),
        "quote_in_amount": order.get("inAmount"),
        "quote_out_amount": order.get("outAmount"),
        "quote_out_usd": order.get("outUsdValue"),
        "quote_request_id": order.get("requestId"),
    }
    if isinstance(quote_price, float):
        facts["price_usd"] = quote_price
    if isinstance(sol_price, (int, float)) and not isinstance(sol_price, bool):
        facts["sol_price_usd"] = sol_price
    decided_at = order_at
    store = Store(path)
    try:
        visible = store.visible_at(decided_at)
        recalled_raw = recall(
            visible,
            Snapshot(seen_at=decided_at, facts=facts),
            decided_at,
            agent_id="memecoin-spot",
        )
        with_memory = decide(_context(accepted, decided_at), [])
        without_memory = decide(_context(accepted, decided_at), [])
        instrument = Instrument(mint=mint, symbol=str(accepted["symbol"]), venue="jupiter")
        without_case = _case(
            arm="without",
            instrument=instrument,
            facts=facts,
            seen_at=decided_at,
            action="buy" if without_memory.action == "accept" else "skip",
            recalled=None,
            reasoning="checklist with an empty memory list",
        )
        with_case = _case(
            arm="with",
            instrument=instrument,
            facts=facts,
            seen_at=decided_at,
            action="buy" if with_memory.action == "accept" else "skip",
            recalled=Recalled(
                trace_id=recalled_raw.trace_id,
                cutoff=recalled_raw.as_of,
                retrieved=recalled_raw.retrieved,
                max_known_at=recalled_raw.max_known_at,
            ),
            reasoning="same checklist; recall returned no current rule",
        )
        store.record_case(without_case)
        store.record_case(with_case)
    finally:
        store.close()
    execution = {
        "quote_price": fields.get("quote_price"),
        "fill_price": fields.get("fill_price"),
        "slippage_pct": fields.get("slippage_pct"),
        "fees_usd": fields.get("fees_usd"),
        "status": "not_sent",
        "signed": False,
        "tx_sig": None,
    }
    return {
        "without_case_id": without_case.id,
        "with_case_id": with_case.id,
        "without_action": without_case.action,
        "with_action": with_case.action,
        "without_decision": without_memory.action,
        "with_decision": with_memory.action,
        "recall_hint": recalled_raw.decision_hint,
        "recall_rules": len(recalled_raw.rules),
        "price_usd": facts.get("price_usd"),
        "sol_price_usd": facts.get("sol_price_usd"),
        "price_usd_source": "jupiter /swap/v2/order outUsdValue / outAmount" if "price_usd" in facts else "absent",
        "sol_price_usd_source": "jupiter /price/v3" if "sol_price_usd" in facts else "absent",
        "fill_price": execution["fill_price"],
        "execution": execution,
        "order_mode": order.get("mode"),
        "router": order.get("router"),
        "transaction_present": transaction not in (None, ""),
    }


def demonstrate_horizons(client: Http, pool: str, now: datetime) -> dict[str, Any]:
    fetched_at, body = client.get_json(
        f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/ohlcv/hour?aggregate=1&limit=48&currency=usd"
    )
    raw = ((body.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    candles = []
    for item in raw:
        if not isinstance(item, list) or len(item) < 5:
            continue
        candles.append(
            {
                "open_time": datetime.fromtimestamp(int(item[0]), timezone.utc),
                "close": item[4],
            }
        )
    candles.sort(key=lambda candle: candle["open_time"])
    if len(candles) < 25:
        return {"status": "unreadable", "candles": len(candles), "known_at": fetched_at}
    newest = candles[-1]["open_time"]
    decided_at = newest - timedelta(hours=24)
    readings = read_horizons(
        decided_at=decided_at,
        fetched_at=fetched_at,
        candles=candles,
        now_price=candles[-1]["close"],
    )
    return {
        "pool": pool,
        "decided_at": decided_at,
        "known_at": fetched_at,
        "now_price_not_used": candles[-1]["close"],
        "readings": readings,
        "prices_distinct": len({item["price_usd"] for item in readings}) == 3,
        "pending_for_a_decision_now": read_horizons(
            decided_at=now,
            fetched_at=fetched_at,
            candles=candles,
            now_price=candles[-1]["close"],
        ),
    }


def _case(
    *,
    arm: str,
    instrument: Instrument,
    facts: dict[str, Any],
    seen_at: datetime,
    action: str,
    recalled: Recalled | None,
    reasoning: str,
) -> Case:
    return Case(
        id=f"case_{arm}_{uuid4().hex[:12]}",
        agent_id="memecoin-spot",
        env="test",
        kind="spot",
        action=action,
        instrument=instrument,
        decided_at=seen_at,
        snapshot=Snapshot(seen_at=seen_at, facts=facts),
        reasoning=reasoning,
        recalled=recalled,
        recorded_at=seen_at,
        known_at=seen_at,
        synthetic=False,
    )


def _context(accepted: dict[str, Any], decision_time: datetime) -> Context:
    authority_as_of = accepted.get("authority_as_of") or decision_time
    price_as_of = accepted.get("price_as_of") or decision_time
    facts = {
        "mint_authority_active": Fact(
            value=accepted["authority"]["mint_authority_active"],
            as_of=authority_as_of,
            source="mint account",
        ),
        "freeze_authority_active": Fact(
            value=accepted["authority"]["freeze_authority_active"],
            as_of=authority_as_of,
            source="mint account",
        ),
    }
    if accepted.get("liquidity_usd") is not None:
        facts["liquidity_usd"] = Fact(
            value=accepted["liquidity_usd"],
            as_of=price_as_of,
            source="https://api.jup.ag/price/v3 liquidity",
        )
    if accepted.get("token_age_hours") is not None:
        facts["token_age_hours"] = Fact(
            value=accepted["token_age_hours"],
            as_of=price_as_of,
            source="https://api.jup.ag/price/v3 createdAt",
        )
    return Context(
        mint=accepted["mint"],
        synthetic=False,
        facts=facts,
        decision_time=decision_time,
    )


def mint_authorities(client: Http, mint: str) -> tuple[datetime, dict[str, Any]]:
    fetched_at, body = client.rpc("getAccountInfo", [mint, {"encoding": "base64"}])
    value = (body.get("result") or {}).get("value")
    if not value:
        return fetched_at, {"readable": False, "reason": "mint account missing"}
    owner = value.get("owner")
    if owner not in TOKEN_PROGRAMS:
        return fetched_at, {"readable": False, "reason": f"owner {owner} is not an SPL mint program"}
    raw = base64.b64decode(value["data"][0])
    if len(raw) < 82:
        return fetched_at, {"readable": False, "reason": f"mint data length {len(raw)}"}
    mint_option = int.from_bytes(raw[0:4], "little")
    freeze_option = int.from_bytes(raw[46:50], "little")
    if mint_option not in (0, 1) or freeze_option not in (0, 1):
        return fetched_at, {"readable": False, "reason": "COption was neither none nor some"}
    return fetched_at, {
        "readable": True,
        "owner": owner,
        "decimals": raw[44],
        "mint_authority_active": mint_option == 1,
        "freeze_authority_active": freeze_option == 1,
    }


def jupiter_prices(client: Http, mints: list[str]) -> tuple[datetime, dict[str, Any]]:
    fetched_at, body = client.get_json(
        "https://api.jup.ag/price/v3?ids=" + ",".join(mints),
        jupiter=True,
    )
    if not isinstance(body, dict):
        raise RuntimeError("price response was not an object")
    return fetched_at, body


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return as_utc(parsed)


if __name__ == "__main__":
    raise SystemExit(main())
