import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { parseTrace, safeParseTrace } from "./schema.js";

const validTrace = {
  trace_id: "11111111-1111-4111-8111-111111111111",
  namespace: "agent:long-tail-researcher",
  agent_id: "phase0-research-agent",
  started_at: "2026-12-01T12:00:00.000Z",
  ended_at: "2026-12-01T12:00:01.000Z",
  mode: "paper" as const,
  market_snapshot: { coingecko: { token_id: "bonk" } },
  regime_tags: ["solana_ecosystem"],
  steps: [{ type: "thought" as const, content: { ok: true }, at: "2026-12-01T12:00:00.000Z" }],
  actions: [{ type: "research_note" as const, details: { note: "hi" } }],
  outcome: null,
};

describe("parseTrace", () => {
  it("accepts a valid paper Trace", () => {
    const trace = parseTrace(validTrace);
    assert.equal(trace.namespace, "agent:long-tail-researcher");
    assert.equal(trace.steps.length, 1);
  });

  it("rejects invalid namespace format", () => {
    const result = safeParseTrace({ ...validTrace, namespace: "!!not a namespace" });
    assert.equal(result.success, false);
  });

  it("rejects missing required arrays", () => {
    const { regime_tags: _r, steps: _s, actions: _a, ...rest } = validTrace;
    const result = safeParseTrace(rest);
    assert.equal(result.success, false);
  });

  it("rejects unknown top-level keys (strict)", () => {
    const result = safeParseTrace({ ...validTrace, extra: true });
    assert.equal(result.success, false);
  });

  it("rejects steps missing content", () => {
    const result = safeParseTrace({
      ...validTrace,
      steps: [{ type: "thought", at: "2026-12-01T12:00:00.000Z" }],
    });
    assert.equal(result.success, false);
  });
});
