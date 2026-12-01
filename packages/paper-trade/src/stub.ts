import type { CoinGeckoClient, CoinMarket } from "@mind/coingecko";

export type PaperSide = "buy" | "sell";

export interface PaperTradeIntent {
  /** CoinGecko coin id (e.g. "bonk"). */
  tokenId: string;
  /** Human / ticker symbol when known. */
  symbol?: string;
  /** Solana mint address if known; optional in Phase 0. */
  mint?: string;
  side: PaperSide;
  /** Notional size in USD. */
  sizeUsd: number;
}

export interface PaperTradeFill {
  /** Always true — this module never submits live transactions. */
  paper: true;
  label: "PAPER_TRADE";
  token_id: string;
  symbol: string;
  mint: string | null;
  side: PaperSide;
  size_usd: number;
  /** Simulated fill price in USD from CoinGecko (or override). */
  simulated_fill_price_usd: number;
  /** Token amount implied by size / fill price. */
  simulated_token_amount: number;
  price_source: "coingecko" | "manual";
  filled_at: string;
  market: Pick<
    CoinMarket,
    | "id"
    | "symbol"
    | "name"
    | "current_price"
    | "total_volume"
    | "market_cap"
    | "price_change_percentage_24h"
  > | null;
  note: string;
}

export interface ExecutePaperTradeOptions {
  /** Override fill price instead of fetching CoinGecko. */
  fillPriceUsd?: number;
  now?: () => Date;
}

/**
 * Record an intended Solana action with a simulated fill.
 * Never touches a wallet, RPC, or private key.
 */
export async function executePaperTrade(
  client: CoinGeckoClient,
  intent: PaperTradeIntent,
  options: ExecutePaperTradeOptions = {},
): Promise<PaperTradeFill> {
  if (!Number.isFinite(intent.sizeUsd) || intent.sizeUsd <= 0) {
    throw new Error("Paper trade sizeUsd must be a finite number > 0");
  }

  const now = options.now ?? (() => new Date());
  let market: CoinMarket | null = null;
  let fillPrice = options.fillPriceUsd;
  let priceSource: PaperTradeFill["price_source"] = "manual";

  if (fillPrice === undefined) {
    market = await client.getCoinMarket(intent.tokenId);
    const price = market?.current_price;
    if (price == null || !Number.isFinite(price) || price <= 0) {
      throw new Error(
        `No CoinGecko USD price for token "${intent.tokenId}"; pass fillPriceUsd to simulate.`,
      );
    }
    fillPrice = price;
    priceSource = "coingecko";
  } else if (!Number.isFinite(fillPrice) || fillPrice <= 0) {
    throw new Error("Paper trade fillPriceUsd must be a finite number > 0");
  }

  const resolvedFillPrice = fillPrice;
  const simulatedTokenAmount = intent.sizeUsd / resolvedFillPrice;
  const symbol = (intent.symbol ?? market?.symbol ?? intent.tokenId).toUpperCase();

  return {
    paper: true,
    label: "PAPER_TRADE",
    token_id: intent.tokenId,
    symbol,
    mint: intent.mint ?? null,
    side: intent.side,
    size_usd: intent.sizeUsd,
    simulated_fill_price_usd: resolvedFillPrice,
    simulated_token_amount: simulatedTokenAmount,
    price_source: priceSource,
    filled_at: now().toISOString(),
    market: market
      ? {
          id: market.id,
          symbol: market.symbol,
          name: market.name,
          current_price: market.current_price,
          total_volume: market.total_volume,
          market_cap: market.market_cap,
          price_change_percentage_24h: market.price_change_percentage_24h,
        }
      : null,
    note: "Paper trade only — no on-chain transaction; simulated fill for later outcome scoring.",
  };
}
