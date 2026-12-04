# prior-sdk

Thin ESM client for the Prior HTTP API. Node 18+. It does not open SQLite, and it does not reimplement consolidation, the eval harness, or the time filter.

`prior` is already an unrelated package on npm. This package is named `prior-sdk` because that name was free on 4 Dec 2026. It is not published.

```ts
import { Prior } from "prior-sdk";

const prior = new Prior({ apiKey: process.env.PRIOR_API_KEY ?? "", baseUrl: "http://127.0.0.1:8000" });

const mem = await prior.recall({
  asOf: "2026-11-15T12:00:00Z",
  facts: { top10_holders_pct: 41.2 },
  seenAt: "2026-11-15T12:00:00Z",
});

const recorded = await prior.record({
  action: "skip",
  synthetic: true,
  instrument: { mint: "<mint>", symbol: "MOODENG", venue: "jupiter" },
  facts: {},
  seenAt: "2026-11-15T11:59:59Z",
  decidedAt: "2026-11-15T12:00:00Z",
  recordedAt: "2026-11-15T12:00:01Z",
  reasoning: "R-14 fired",
  recall: mem,
});

const swap = prior.adapters.jupiter.wrap(mySwapFn);
const fill = await swap({ case: recorded, inputMint: USDC, outputMint: mint, amount: 50_000_000 });
```

Reads take `asOf`. A missing `asOf` throws. It is never filled with the current time.

`record` returns within `recordBudgetMs` (default 50). If the API is down and `strict` is false, the case is spilled to disk and `flush()` retries it. `strict: true` raises `RecordError`.

`recall` times out at `timeoutMs` (default 300) and returns an empty `degraded: true` result. That result is not a server trace: `reason` is `timeout` and `trace_id` starts with `tr_client_`.

`consolidate()`, `evals.run()`, and `leakTest()` throw `RouteUnavailable`. Those routes are not on this API, and this package does not run them locally.

`adapters.jupiter.wrap` calls your function and does not sign. A signer in the arguments stays in your function. It is not copied into the request. The wrapper reads only execution fields your function returned. It does not invent a price. Persisting that execution needs `POST /cases/{id}/execution`, which this API does not serve, so `lastRecording.recorded` is false and `lastRecording.error` is `RouteUnavailable`. A thrown swap error is re-raised.

Record does not send `Idempotency-Key`. This API stores a hash of method, route, and body, then compares a retry to a hash of the body alone, so a retry with the header 409s forever. A flush that finds `conflict` on `id` counts as delivered, because the case id was already stored.

Response fields match the JSON the server returns (`trace_id`, `items`, `next_cursor`). List rows are `items`, not a renamed `cases` array.
