import { TtlCache } from "./cache.js";
import type { CoinGeckoClientOptions, CoinMarket, SimplePriceMap } from "./types.js";

const DEFAULT_BASE_URL = "https://api.coingecko.com/api/v3";

export class CoinGeckoClient {
  private readonly baseUrl: string;
  private readonly apiKey?: string;
  private readonly cache: TtlCache;
  private readonly fetchImpl: typeof fetch;

  constructor(options: CoinGeckoClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? DEFAULT_BASE_URL).replace(/\/$/, "");
    this.apiKey = options.apiKey || process.env.COINGECKO_API_KEY || undefined;
    this.cache = new TtlCache(options.cacheTtlMs ?? 60_000);
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  /** Clear the in-memory cache (tests / forced refresh). */
  clearCache(): void {
    this.cache.clear();
  }

  /**
   * GET /coins/markets — Solana-ecosystem long-tail scan by default.
   */
  async getMarkets(
    params: {
      vsCurrency?: string;
      category?: string;
      order?: string;
      perPage?: number;
      page?: number;
      sparkline?: boolean;
      ids?: string[];
    } = {},
  ): Promise<CoinMarket[]> {
    const query = new URLSearchParams({
      vs_currency: params.vsCurrency ?? "usd",
      order: params.order ?? "volume_desc",
      per_page: String(params.perPage ?? 20),
      page: String(params.page ?? 1),
      sparkline: String(params.sparkline ?? false),
    });

    if (params.category) query.set("category", params.category);
    if (params.ids?.length) query.set("ids", params.ids.join(","));

    return this.request<CoinMarket[]>(`/coins/markets?${query.toString()}`);
  }

  /** GET /simple/price */
  async getSimplePrice(
    ids: string[],
    options: { include24hrChange?: boolean; include24hrVol?: boolean } = {},
  ): Promise<SimplePriceMap> {
    if (ids.length === 0) return {};

    const query = new URLSearchParams({
      ids: ids.join(","),
      vs_currencies: "usd",
      include_24hr_change: String(options.include24hrChange ?? true),
      include_24hr_vol: String(options.include24hrVol ?? true),
      include_last_updated_at: "true",
    });

    return this.request<SimplePriceMap>(`/simple/price?${query.toString()}`);
  }

  /** Convenience: one coin market row by CoinGecko id. */
  async getCoinMarket(id: string, vsCurrency = "usd"): Promise<CoinMarket | null> {
    const markets = await this.getMarkets({ ids: [id], vsCurrency, perPage: 1 });
    return markets[0] ?? null;
  }

  private async request<T>(path: string): Promise<T> {
    const url = `${this.baseUrl}${path.startsWith("/") ? path : `/${path}`}`;
    const cached = this.cache.get<T>(url);
    if (cached !== undefined) {
      return cached;
    }

    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (this.apiKey) {
      // Demo/Analyst keys use x-cg-demo-api-key; Pro uses x-cg-pro-api-key.
      // Demo header works for free Demo plan keys from CoinGecko.
      headers["x-cg-demo-api-key"] = this.apiKey;
    }

    const response = await this.fetchImpl(url, { headers });

    if (response.status === 429) {
      throw new Error("CoinGecko rate limit hit (429). Rely on cache or set COINGECKO_API_KEY.");
    }

    if (!response.ok) {
      const body = await response.text().catch(() => "");
      throw new Error(`CoinGecko ${response.status} ${response.statusText}: ${body.slice(0, 200)}`);
    }

    const data = (await response.json()) as T;
    this.cache.set(url, data);
    return data;
  }
}
