import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { CoinGeckoClient } from "@mind/coingecko";
import { executePaperTrade } from "./stub.js";

const fakeClient = {} as CoinGeckoClient;

describe("executePaperTrade", () => {
  it("rejects NaN sizeUsd", async () => {
    await assert.rejects(
      () =>
        executePaperTrade(
          fakeClient,
          { tokenId: "bonk", side: "buy", sizeUsd: Number.NaN },
          { fillPriceUsd: 1 },
        ),
      /finite number/,
    );
  });

  it("rejects non-positive sizeUsd", async () => {
    await assert.rejects(
      () =>
        executePaperTrade(
          fakeClient,
          { tokenId: "bonk", side: "buy", sizeUsd: 0 },
          { fillPriceUsd: 1 },
        ),
      /finite number/,
    );
  });

  it("computes token amount from finite size and fill", async () => {
    const fill = await executePaperTrade(
      fakeClient,
      { tokenId: "bonk", symbol: "bonk", side: "buy", sizeUsd: 25 },
      { fillPriceUsd: 0.0000025, now: () => new Date("2026-12-01T12:00:00.000Z") },
    );
    assert.equal(fill.paper, true);
    assert.equal(fill.label, "PAPER_TRADE");
    assert.equal(fill.simulated_token_amount, 10_000_000);
    assert.equal(fill.price_source, "manual");
  });
});
