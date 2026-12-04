import assert from "node:assert/strict";
import { createServer, type Socket } from "node:net";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { Prior, PriorValidationError, RouteUnavailable, TransportError } from "../src/index.js";

const AS_OF = "2026-11-15T12:00:00Z";

test("a missing asOf throws and does not call the API", async () => {
  let called = 0;
  const prior = new Prior({
    apiKey: "pr_test_unused",
    baseUrl: "http://127.0.0.1:9",
    retryIntervalMs: null,
    fetch: async () => {
      called += 1;
      throw new Error("fetch should not run");
    },
  });
  await assert.rejects(() => prior.recall({ asOf: undefined as unknown as string }), PriorValidationError);
  await assert.rejects(() => prior.cases.list({ asOf: undefined as unknown as string }), PriorValidationError);
  await assert.rejects(() => prior.cases.show("case_x", undefined as unknown as string), PriorValidationError);
  await assert.rejects(() => prior.memory.get("R-1", undefined as unknown as string), PriorValidationError);
  assert.equal(called, 0);
  prior.close();
});

test("date-only asOf is midnight UTC, not now", async () => {
  let sent = "";
  const prior = new Prior({
    apiKey: "pr_test_unused",
    retryIntervalMs: null,
    fetch: async (url) => {
      sent = String(url);
      return new Response(JSON.stringify({ items: [], next_cursor: null, trace_id: "tr_fixture" }), { status: 200 });
    },
  });
  await prior.cases.list({ asOf: "2026-11-30" });
  assert.match(sent, /as_of=2026-11-30T00%3A00%3A00Z/);
  assert.doesNotMatch(sent, /as_of=2026-12/);
  prior.close();
});

test("recall timeout returns an empty degraded result and does not invent cases", async () => {
  const prior = new Prior({
    apiKey: "pr_test_unused",
    timeoutMs: 30,
    retryIntervalMs: null,
    fetch: (_url, init) =>
      new Promise((_resolve, reject) => {
        const onAbort = () => {
          reject(new DOMException("The operation was aborted due to timeout", "TimeoutError"));
        };
        if (init?.signal?.aborted) {
          onAbort();
          return;
        }
        init?.signal?.addEventListener("abort", onAbort, { once: true });
      }),
  });
  const result = await prior.recall({ asOf: AS_OF, facts: { top10_holders_pct: 41.2 }, seenAt: AS_OF });
  assert.equal(result.degraded, true);
  assert.equal(result.reason, "timeout");
  assert.equal(result.decision_hint, null);
  assert.deepEqual(result.rules, []);
  assert.deepEqual(result.similar_cases, []);
  assert.equal(result.as_of, AS_OF);
  assert.match(result.trace_id, /^tr_client_/);
  prior.close();
});

test("a hanging socket aborts recall instead of blocking the caller", async () => {
  const sockets = new Set<Socket>();
  const server = createServer((socket) => {
    sockets.add(socket);
    socket.on("error", () => undefined);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("no port");
  const prior = new Prior({
    apiKey: "pr_test_unused",
    baseUrl: `http://127.0.0.1:${address.port}`,
    timeoutMs: 100,
    retryIntervalMs: null,
  });
  try {
    const result = await Promise.race([
      prior.recall({ asOf: AS_OF, seenAt: AS_OF }),
      new Promise<never>((_resolve, reject) => {
        setTimeout(() => reject(new Error("abort did not fire")), 2_000);
      }),
    ]);
    assert.equal(result.degraded, true);
    assert.equal(result.reason, "timeout");
    assert.deepEqual(result.similar_cases, []);
  } finally {
    prior.close();
    for (const socket of sockets) socket.destroy();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

test("record against a closed port spills and does not throw", async () => {
  const dir = await mkdtemp(join(tmpdir(), "prior-spill-"));
  const spillPath = join(dir, "spill.jsonl");
  const prior = new Prior({
    apiKey: "pr_test_unused",
    baseUrl: "http://127.0.0.1:9",
    recordBudgetMs: 2_000,
    retryIntervalMs: null,
    spillPath,
    strict: false,
  });
  const receipt = await prior.record(recordInput());
  assert.equal(receipt.accepted, false);
  assert.equal(receipt.spilled, true);
  assert.equal(receipt.queued, true);
  const lines = (await readFile(spillPath, "utf8")).trim().split("\n");
  assert.equal(lines.length, 1);
  const spilled = JSON.parse(lines[0] ?? "") as { body: { id: string; synthetic: boolean } };
  assert.equal(spilled.body.id, receipt.id);
  assert.equal(spilled.body.synthetic, true);
  prior.close();
  await rm(dir, { recursive: true, force: true });
});

test("strict record throws when the API is down", async () => {
  const prior = new Prior({
    apiKey: "pr_test_unused",
    baseUrl: "http://127.0.0.1:9",
    recordBudgetMs: 2_000,
    retryIntervalMs: null,
    spillPath: join(tmpdir(), "prior-strict-unused.jsonl"),
    strict: true,
  });
  await assert.rejects(() => prior.record(recordInput()), (error: unknown) => {
    assert.equal((error as Error).name, "RecordError");
    return true;
  });
  prior.close();
});

test("missing routes throw RouteUnavailable and do not call fetch", async () => {
  let called = 0;
  const prior = new Prior({
    apiKey: "pr_test_unused",
    retryIntervalMs: null,
    fetch: async () => {
      called += 1;
      throw new Error("fetch should not run");
    },
  });
  assert.throws(() => prior.consolidate(), RouteUnavailable);
  assert.throws(() => prior.evals.run(), RouteUnavailable);
  assert.throws(() => prior.leakTest(), RouteUnavailable);
  assert.throws(() => prior.subjects(), RouteUnavailable);
  assert.throws(() => Prior.local(), RouteUnavailable);
  assert.equal(called, 0);
  prior.close();
});

test("a secret in facts is refused before any request", async () => {
  let called = 0;
  const prior = new Prior({
    apiKey: "pr_test_unused",
    retryIntervalMs: null,
    fetch: async () => {
      called += 1;
      throw new Error("fetch should not run");
    },
  });
  await assert.rejects(
    () => prior.record({ ...recordInput(), facts: { private_key: "nope" } }),
    PriorValidationError,
  );
  assert.equal(called, 0);
  prior.close();
});

test("recall does not send k and does not default as_of", async () => {
  const prior = new Prior({
    apiKey: "pr_test_unused",
    retryIntervalMs: null,
    fetch: async () => new Response("{}", { status: 200 }),
  });
  await assert.rejects(
    () => prior.recall({ asOf: AS_OF, k: 5, seenAt: AS_OF }),
    PriorValidationError,
  );
  prior.close();
});

test("jupiter wrap calls the user function and does not send a signer", async () => {
  let body = "";
  const prior = new Prior({
    apiKey: "pr_test_unused",
    retryIntervalMs: null,
    fetch: async (_url, init) => {
      body = String(init?.body ?? "");
      return new Response(JSON.stringify({ error: { type: "not_found", message: "unknown route" } }), { status: 404 });
    },
  });
  const swap = prior.adapters.jupiter.wrap(async (input) => ({
    status: "filled",
    txSig: "sig",
    private_key: "do-not-store",
    echoed: input.private_key,
  }));
  const fill = await swap({ caseId: "case_fixture", private_key: "signer-stays-local", amount: 1 });
  assert.equal(fill.echoed, "signer-stays-local");
  assert.equal(body.includes("signer-stays-local"), false);
  assert.equal(body.includes("do-not-store"), false);
  assert.equal(body.includes("quote_price"), false);
  assert.equal(swap.lastRecording?.recorded, false);
  assert.equal(swap.lastRecording?.error instanceof RouteUnavailable, true);
  assert.deepEqual(swap.lastRecording?.execution, { status: "filled", tx_sig: "sig" });
  prior.close();
});

test("TransportError is the down-API type", () => {
  const error = new TransportError("upstream_unavailable");
  assert.equal(error.message, "upstream_unavailable");
});

function recordInput() {
  return {
    action: "skip" as const,
    synthetic: true,
    instrument: { mint: "fixture-mint", symbol: "FIXTURE", venue: "fixture" },
    facts: { note: "synthetic fixture, not a price" },
    seenAt: "2026-11-15T11:59:59Z",
    decidedAt: AS_OF,
    recordedAt: "2026-11-15T12:00:01Z",
    reasoning: "Synthetic fixture. Not a real token.",
    kind: "spot" as const,
  };
}
