/** Subset of CoinGecko /coins/markets response fields we care about. */
export interface CoinMarket {
  id: string;
  symbol: string;
  name: string;
  image?: string;
  current_price: number | null;
  market_cap: number | null;
  market_cap_rank: number | null;
  fully_diluted_valuation: number | null;
  total_volume: number | null;
  high_24h: number | null;
  low_24h: number | null;
  price_change_24h: number | null;
  price_change_percentage_24h: number | null;
  market_cap_change_24h: number | null;
  market_cap_change_percentage_24h: number | null;
  circulating_supply: number | null;
  total_supply: number | null;
  max_supply: number | null;
  ath: number | null;
  ath_change_percentage: number | null;
  atl: number | null;
  atl_change_percentage: number | null;
  last_updated: string | null;
}

export interface SimplePriceMap {
  [coinId: string]: {
    usd?: number;
    usd_24h_change?: number;
    usd_24h_vol?: number;
    last_updated_at?: number;
  };
}

export interface CoinGeckoClientOptions {
  apiKey?: string;
  baseUrl?: string;
  /** Default cache TTL in ms (default 60s). */
  cacheTtlMs?: number;
  fetchImpl?: typeof fetch;
}
