import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { CoinGeckoClient, CoinMarket } from "@mind/coingecko";
import { runResearchPaperCycle } from "./loop.js";

const market: CoinMarket = {
  id: "bonk",
  symbol: "bonk",
  name: "Bonk",
  current_price: 0.000002,
  market_cap: 100_000_000,
  market_cap_rank: 100,
  fully_diluted_valuation: null,
  total_volume: 5_000_000,
  high_24h: null,
  low_24h: null,
  price_change_24h: null,
  price_change_percentage_24h: 2,
  market_cap_change_24h: null,
  market_cap_change_percentage_24h: null,
  circulating_supply: null,
  total_supply: null,
  max_supply: null,
  ath: null,
  ath_change_percentage: null,
  atl: null,
  atl_change_percentage: null,
  last_updated: null,
};

const mockCoingecko = {
  getCoinMarket: async () => market,
} as unknown as CoinGeckoClient;

describe("runResearchPaperCycle", () => {
  it("emits a paper Trace without persisting when persist=false", async () => {
    const result = await runResearchPaperCycle({
      tokenId: "bonk",
      sizeUsd: 25,
      persist: false,
      coingecko: mockCoingecko,
    });

    assert.equal(result.persisted, false);
    assert.equal(result.trace.mode, "paper");
    assert.equal(result.paperFill.paper, true);
    assert.equal(result.paperFill.size_usd, 25);
    assert.ok(Number.isFinite(result.paperFill.simulated_token_amount));
  });

  it("rejects non-finite sizeUsd before acting", async () => {
    await assert.rejects(
      () =>
        runResearchPaperCycle({
          tokenId: "bonk",
          sizeUsd: Number.NaN,
          persist: false,
          coingecko: mockCoingecko,
        }),
      /finite number/,
    );
  });
});
