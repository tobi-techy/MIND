"""Live spot price from CoinGecko onchain token price by mint.

Endpoint, checked 3 Dec 2026 against
https://docs.coingecko.com/reference/onchain-simple-price :

    GET /onchain/simple/networks/{network}/token_price/{addresses}

Pro base is https://pro-api.coingecko.com/api/v3 with header x-cg-pro-api-key.
Demo base is https://api.coingecko.com/api/v3 with header x-cg-demo-api-key.
Network id `solana` is the GeckoTerminal id, not an invented ticker.

The response is the live pool price GeckoTerminal picks for that mint. It is
not a historical candle. Callers stamp known_at with the time this function
returns, and must not substitute due_at. Tests pass a transport; this module
does not invent a price when the address is missing.
"""

import json
from decimal import Decimal
from typing import Callable
from urllib import error, parse, request

from pydantic import BaseModel, ConfigDict

PRO_BASE = "https://pro-api.coingecko.com/api/v3"
DEMO_BASE = "https://api.coingecko.com/api/v3"
SOURCE = "coingecko_onchain"
NETWORK_IDS = {
    "solana": "solana",
    "ethereum": "eth",
    "eth": "eth",
}


class PriceSourceError(Exception):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"coingecko onchain price failed: {status}")


class SpotPrice(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    price_usd: Decimal | None
    liquidity_usd: Decimal | None
    dead: bool
    source: str


class HttpRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str
    headers: dict[str, str]


class HttpResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: int
    body: str


Transport = Callable[[HttpRequest], HttpResponse]


class CoinGeckoOnchainPrice:
    def __init__(
        self,
        api_key: str,
        *,
        tier: str = "pro",
        transport: Transport | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key is required")
        if tier not in {"pro", "demo"}:
            raise ValueError("tier must be pro or demo")
        self._api_key = api_key
        self._tier = tier
        self._transport = transport or _urllib_transport

    def fetch_spot_price(self, *, chain: str, mint: str) -> SpotPrice:
        if not mint:
            raise ValueError("mint is required")
        network = NETWORK_IDS.get(chain, chain)
        url = token_price_url(_base(self._tier), network, mint)
        response = self._transport(HttpRequest(url=url, headers=_headers(self._tier, self._api_key)))
        if response.status != 200:
            raise PriceSourceError(response.status)
        return parse_token_price(response.body, mint)


def token_price_url(base: str, network: str, mint: str) -> str:
    path = (
        f"{base}/onchain/simple/networks/{parse.quote(network, safe='')}"
        f"/token_price/{parse.quote(mint, safe='')}"
    )
    query = parse.urlencode(
        {
            "include_total_reserve_in_usd": "true",
            "include_inactive_source": "true",
        }
    )
    return f"{path}?{query}"


def parse_token_price(body: str, mint: str) -> SpotPrice:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise PriceSourceError(200) from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    attributes = data.get("attributes") if isinstance(data, dict) else None
    if not isinstance(attributes, dict):
        raise PriceSourceError(200)
    prices = attributes.get("token_prices") or {}
    reserves = attributes.get("total_reserve_in_usd") or {}
    if not isinstance(prices, dict):
        raise PriceSourceError(200)
    key = _match(prices, mint)
    if key is None:
        return SpotPrice(price_usd=None, liquidity_usd=None, dead=True, source=SOURCE)
    reserve_map = reserves if isinstance(reserves, dict) else {}
    reserve_key = key if key in reserve_map else _match(reserve_map, mint)
    liquidity = _decimal(reserve_map.get(reserve_key)) if reserve_key else None
    return SpotPrice(
        price_usd=_decimal(prices.get(key)),
        liquidity_usd=liquidity,
        dead=liquidity == 0,
        source=SOURCE,
    )


def _base(tier: str) -> str:
    return PRO_BASE if tier == "pro" else DEMO_BASE


def _headers(tier: str, api_key: str) -> dict[str, str]:
    name = "x-cg-pro-api-key" if tier == "pro" else "x-cg-demo-api-key"
    return {"accept": "application/json", name: api_key}


def _match(values: dict, mint: str) -> str | None:
    if mint in values:
        return mint
    if mint.lower().startswith("0x"):
        folded = mint.lower()
        for key in values:
            if key.lower() == folded:
                return key
    return None


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lower() in {"", "null"}:
        return None
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise PriceSourceError(200) from exc


def _urllib_transport(outgoing: HttpRequest) -> HttpResponse:
    req = request.Request(outgoing.url, headers=outgoing.headers, method="GET")
    try:
        with request.urlopen(req, timeout=10) as resp:
            return HttpResponse(status=resp.status, body=resp.read().decode())
    except error.HTTPError as exc:
        exc.read()
        return HttpResponse(status=exc.code, body="")
