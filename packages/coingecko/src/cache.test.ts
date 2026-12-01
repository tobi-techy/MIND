import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { TtlCache } from "./cache.js";

describe("TtlCache", () => {
  it("returns values before expiry", () => {
    const cache = new TtlCache(60_000);
    cache.set("k", 42);
    assert.equal(cache.get<number>("k"), 42);
  });

  it("expires values after TTL", async () => {
    const cache = new TtlCache(20);
    cache.set("k", "v", 20);
    assert.equal(cache.get<string>("k"), "v");
    await new Promise((r) => setTimeout(r, 35));
    assert.equal(cache.get<string>("k"), undefined);
  });
});
