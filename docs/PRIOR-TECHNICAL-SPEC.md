# Prior: Technical Requirements and MVP Spec

Version 0.2, 3 Dec 2026 (v0.2 answers an external review: two clocks, lineage, deterministic replay, outcome attribution, rule confidence and expiry, ablations). Owner: Tobi. Audience: the build agent working in `github.com/tobi-techy/MIND`.

> **The one proof that matters:** a deterministic replay of any decision showing that the agent saw no data, embedding, outcome or consolidated memory whose knowledge time is later than the decision. Build that first (section 3.4). Everything else is framing.

> Prior gives trading agents a memory that learns. The agent records every decision as a **Case**. Prior checks the result later (**check-back**). Settled Cases become **Rules** (from losses) and **Playbooks** (from wins). Before each trade, the agent **recalls** only what it could have known at that moment. Every step is traced and can be audited.

Working name: Prior (not final). Package names below use `prior`. If the name changes, rename them in one pass.

---

## 0. How to read this doc

- Section 1 covers the idea and the non-negotiables. Read it first.
- Sections 2 to 4 cover the domain model, the time model and multi-tenancy, which everything else depends on.
- Sections 5 to 11 cover the services and surfaces: backend, API, SDK, CLI, MCP, adapters and dashboard.
- Section 12 covers evals. Section 13 covers security and ops.
- **Section 14 is the MVP cut for the hackathon (deadline Tue 8 Dec 2026, 10:00 pm WAT).** If you're short on time, build only what it lists.
- Section 15 lists the acceptance tests. The build is done when they pass.

Each requirement is tagged **[MVP]** (must ship by 8 Dec), **[V1]** (next) or **[LATER]**.

---

## 1. The idea and the non-negotiables

### 1.1 The problem
Trading agents make the same mistake again and again. They have no memory of what happened after a trade. When they do have memory, it usually leaks the future (lookahead), so backtests lie. Nobody can audit why an agent made a trade.

### 1.2 The loop, with two clocks
Every object carries two times. **Event time** is when something happened in the market. **Knowledge time** (`known_at`) is when Prior, or the agent, could first have known it. Recall filters on knowledge time only.
```
EVENT TIME ─────────────────────────────────────────────────────────────────────────▶
  t0 decide                     t0+24h price moves           t0+24h+δ outcome settles
     │                                                          │
KNOWLEDGE TIME ─────────────────────────────────────────────────┼────────────────────▶
     │ record Case (known_at = t0)                              │ Outcome (known_at = settle)
     │                                                          │ consolidate → Rule vN (known_at = run time)
     ▼                                                          ▼
  recall(cutoff = t0)  ◀── sees ONLY objects with known_at ≤ t0. Outcomes, rules and
                           embeddings created later are invisible, in live use and in replay.
```
Consolidation sits to the right of the outcome. In replay, a Rule created after a decision did not exist for that decision, and the storage layer enforces this (`known_at <= cutoff`), not a convention.

### 1.3 Non-negotiables (break any of these and the product is wrong)
1. **Time-honest, with lineage.** Every stored object (snapshot fact, data vintage, Case, Outcome, embedding, rule version, model version, prompt template) has a `known_at`. Recall at cutoff T returns only objects with `known_at <= T`, and **every derived object inherits the max `known_at` of its inputs** (an embedding of a Case with a settled outcome is known only at settlement). This is enforced in one storage function, and the lookahead audit (section 3.4) proves it per decision.
2. **Append-only.** Cases, outcomes and rule versions are never updated in place. A change creates a new version, and an old version is closed with `valid_to`.
3. **Evidence-linked.** Every rule and playbook version lists the Case IDs it came from. Prior has no rules without evidence.
4. **Refusals are re-checked.** A skipped trade is still a Case and is still checked back. This stops rules from becoming too cautious: a rule that skips good trades gets flagged as "missed".
5. **Non-custodial.** Prior never holds private keys and never signs or sends transactions. Adapters wrap the developer's own calls and only record what happened.
6. **Scoped.** Memory belongs to an agent, and optionally to a subject (end user) within that agent. Nothing crosses scope without an explicit action (section 4).
7. **Replayable, not just traced.** A trace is logging. Prior stores what is needed to re-run a decision and get the same answer: the immutable decision record, data snapshot and vintages, model and prompt versions, the full retrieval set with scores, the ignored candidates, execution assumptions and the seed (section 3.3).
8. **Decision quality, not P&L.** Memory learns from attributed decision quality (section 2.4), never from raw win or loss. A loss can be a good decision with bad luck.

### 1.4 What "memory that learns" means here
Two mechanisms, named so their failure modes are clear:
1. **Episodic case retrieval.** Similar past Cases, with outcomes known at the cutoff, are recalled as context. Risk: overfitting to recent anecdotes. Mitigation: similarity floor, recency balance, `n` shown with every recall, and an ablation arm.
2. **Rule induction.** Recurring patterns in attributed outcomes become explicit, testable rules (constraints) and playbooks (preferred actions), each with sample size, confidence, regime tags and expiry. Risk: systematised superstition. Mitigation: holdout validation and false-discovery control (section 5.2).

Prior does **no policy learning** (no weight updates, no RL). The agent's model is unchanged, and Prior only shapes its context and constraints.

### 1.5 What Prior does not claim
"No lookahead" does not make a backtest honest. Execution modelling, market impact, capacity, survivorship (dead tokens), selection bias, multiple testing and regime shift can still lie. Section 12 handles each one explicitly, and the console shows the caveats next to every eval.

### 1.6 Not in scope
Prior doesn't predict prices, fine-tune models, execute or custody trades, or give signals to end users.

---

## 2. Domain model

### 2.1 Entities

| Entity | What it is | Key |
|---|---|---|
| Org | The developer's team or account | `org_…` |
| Agent | One trading bot, which works like a workspace. Its keys, memory and evals are isolated | `ag_…` |
| Subject | An end user or portfolio the agent trades for (optional) | `sub_…` (the dev's own ID is stored as `external_id`) |
| Case | One decision: buy, sell, bet, open, close or **skip** | `case_…` |
| Snapshot | The market facts the agent saw at decision time | inside the Case |
| Execution | The fill, slippage and fees, recorded by an adapter | inside the Case |
| Check-back | A scheduled re-read of price or state after the decision | `cb_…` |
| Outcome | The settled result of a Case | inside the Case, versioned |
| Rule | A learned constraint ("Skip when…"), mostly from losses | `R-14` per agent, `rule_…` globally |
| Playbook | A learned action pattern ("Buy early when…"), mostly from wins | `P-02`, `pb_…` |
| Version | One immutable version of a rule or playbook | `rv_…` |
| Trace | A tree of spans for one operation | `tr_…` |
| Dataset / Eval run | A frozen set of Cases plus the arms compared on it | `ds_…`, `ev_…` |
| Adapter | A venue integration (Jupiter, Jupiter Predict, Phoenix, custom) | `jupiter`, `phoenix`… |
| API key | A credential scoped to one agent | `pr_live_…`, `pr_test_…` |

### 2.2 Case types (market kinds)
- `spot`: memecoin and spot swaps (Jupiter). Check-backs at fixed horizons.
- `prediction`: YES/NO markets (Jupiter Predict). The check-back is **resolution**. Scored with Brier and calibration.
- `perp`: perpetual positions (Phoenix). Check-backs at fixed horizons plus close or liquidation. Funding is included.

### 2.3 Case schema (canonical JSON)
```json
{
  "id": "case_01JE6Q…",
  "agent_id": "ag_launchscout",
  "subject_id": "sub_9f2…",            // null when the agent trades for itself
  "env": "test",                         // test | live
  "kind": "spot",                        // spot | prediction | perp
  "action": "buy",                       // buy | sell | skip | bet_yes | bet_no | open_long | open_short | close
  "instrument": {
    "chain": "solana",
    "mint": "ED5nyyWEzpPPiWimP8vYm7sD7TD3LAt3Q3gRTWHzPJBY",
    "symbol": "MOODENG",
    "market_id": null,                    // prediction market or perp market id
    "venue": "jupiter"
  },
  "size": { "quote_ccy": "USDC", "quote_amount": 50.0, "leverage": null, "probability": null },
  "decided_at": "2026-12-03T08:12:04.120Z",
  "snapshot": {
    "seen_at": "2026-12-03T08:12:03.900Z",
    "facts": {
      "price_usd": 0.1842, "liquidity_usd": 412000, "pool_age_min": 38,
      "top10_holders_pct": 41.2, "dev_sold": false, "volume_5m_usd": 88000
    },
    "sources": [{ "name": "coingecko_onchain", "fetched_at": "2026-12-03T08:12:03.700Z" }]
  },
  "reasoning": "Clean holders, deep pool, P-02 matched.",
  "intent": { "thesis": "early clean launch", "horizon": "24h", "target_pct": 40, "stop_pct": -20, "confidence": 0.62 },
  "risk": { "max_position_usd": 100, "constraints_applied": ["subject.max_position_usd"] },
  "model": { "provider": "anthropic", "id": "claude-sonnet-4.5", "version": "2026-10", "temperature": 0, "seed": 42 },
  "prompt": { "template_id": "launch-scout@7", "hash": "sha256:9f2c…", "context_hash": "sha256:41ab…" },
  "data_vintages": [{ "source": "coingecko_onchain", "dataset": "pool", "vintage": "2026-12-03T08:12:03.700Z", "revision": 1 }],
  "recalled": {
    "trace_id": "tr_…", "cutoff": "2026-12-03T08:12:04.120Z",
    "retrieved": [
      { "type": "rule", "id": "rv_r14_v3", "known_at": "2026-11-29T00:00:03Z", "matched": false, "score": null },
      { "type": "playbook", "id": "rv_p02_v2", "known_at": "2026-11-21T00:00:02Z", "matched": true, "score": null },
      { "type": "case", "id": "case_…", "known_at": "2026-12-01T10:00:00Z", "score": 0.83, "embedding_id": "emb_…" }
    ],
    "ignored": [{ "type": "case", "id": "case_…", "score": 0.79, "reason": "below_floor|outcome_not_known|same_mint" }],
    "max_known_at": "2026-12-01T10:00:00Z"
  },
  "execution": {
    "status": "filled",                   // filled | failed | partial | not_sent
    "fills": [{ "qty": 236400, "price": 0.1855, "at": "2026-12-03T08:12:06Z" }],
    "filled_pct": 100,
    "tx_sig": "5x…", "quote_price": 0.1840, "fill_price": 0.1855,
    "slippage_pct": 0.8, "fees_usd": 0.12, "recorded_by": "adapter:jupiter"
  },
  "check_backs": [{ "id": "cb_…", "horizon": "6h", "due_at": "…", "status": "pending" }],
  "outcome": null,                        // filled by settlement, versioned
  "labels": { "strategy": "launch-scout-v2" },
  "cluster_id": "clu_…",                  // groups overlapping, correlated decisions (same hour, same narrative)
  "regime": { "tags": ["memecoin_hot", "sol_uptrend"], "known_at": "2026-12-03T08:12:03Z" },
  "recorded_at": "2026-12-03T08:12:04.300Z"
}
```
Rules:
- Every snapshot fact carries its own `known_at` when it differs from `seen_at` (for example, a holder count from an indexer that lags). Vendor revisions are stored as new vintages and never overwrite.
- `snapshot.seen_at <= decided_at <= recorded_at`. The API rejects a Case that breaks this, with error `time_order_violation`.
- `snapshot.facts` is free-form, but each key is indexed so rules can filter on it. Store typed values: numbers as numbers.
- A `skip` Case has no `execution`, but it **still gets check-backs** (non-negotiable 4).

### 2.4 Outcome schema
```json
{
  "case_id": "case_…", "version": 1,
  "settled_at": "2026-12-04T08:12:00Z",
  "settled_by": "checkback:24h",          // checkback:<horizon> | resolution | close | liquidation | manual
  "label": "loss",                        // win | loss | flat | dump_avoided | runner_missed | rug | resolved_yes | resolved_no
  "pnl_usd": -9.10, "pnl_pct": -18.2,
  "price_path": { "1h": 0.171, "6h": 0.160, "24h": 0.150 },
  "brier": null, "funding_paid_usd": null,
  "counterfactual_pnl_usd": null,         // for skips: what would have happened
  "known_at": "2026-12-04T08:12:05Z",     // when this label became knowable; recall never sees it earlier
  "status": "settled",                    // open | partially_settled | settled | superseded
  "attribution": {
    "benchmark": "SOL",                   // or a memecoin basket index, or "no_trade"
    "benchmark_return_pct": -3.1,
    "excess_return_pct": -15.1,           // decision edge vs the benchmark
    "execution_cost_pct": 1.1,            // (fill − quote) slippage + fees, separated from decision quality
    "decision_return_pct": -17.1,         // return at the quote price, i.e. with perfect execution
    "intent_met": false,                  // hit target before stop, within the intended horizon
    "luck_flag": "unclear",               // good_decision_bad_outcome | bad_decision_good_outcome | consistent | unclear
    "decision_quality": -0.4              // −1..1 score from excess return, intent and the information available at t0
  },
  "disputed": false
}
```
Attribution rules:
- **Decision quality ≠ outcome.** Consolidation reads `attribution.decision_quality` and `excess_return_pct`, never raw `pnl_usd`. Execution cost is learned separately (as adapter and slippage rules), not blamed on the thesis.
- **Luck.** A Case is flagged `good_decision_bad_outcome` when, at t0, its features matched a historically positive-edge set and the loss stayed within the expected spread (for example, inside the 1-sigma band of similar Cases), and the reverse for wins. These Cases are down-weighted in induction.
- **Horizons.** The primary label uses the intended horizon from `intent.horizon`. Other horizons enrich `price_path` but do not relabel. An open position has `status: open` and is invisible to recall and consolidation as an outcome.
- **Partial fills.** Return is computed on the filled quantity. The unfilled part becomes a separate counterfactual leg.
- **Overlap and correlation.** Cases in one `cluster_id` count as one effective sample (weighted 1/size) in rule statistics, so ten correlated trades are not ten independent proofs.
- **Survivorship.** Tokens that die (no pool, zero liquidity) settle at the last executable price, or at 0 if no exit route existed. They are never dropped.
Labels for skips: `dump_avoided` when price fell more than X (default 50%) within 24h, and `runner_missed` when price rose more than Y (default 2x). Both thresholds are configurable per agent.

### 2.5 Rule and Playbook schema
```json
{
  "id": "rule_…", "handle": "R-14", "agent_id": "ag_…",
  "scope": { "level": "agent", "subject_id": null },   // subject | agent | org_library
  "kind": "rule",                          // rule | playbook
  "title": "Skip when 10 wallets hold over 60%",
  "versions": [{
    "id": "rv_r14_v3", "version": 3, "status": "current",   // proposed | current | replaced | revoked
    "condition": { "all": [{ "fact": "top10_holders_pct", "op": ">", "value": 60 }] },
    "effect": { "type": "skip" },          // skip | size_multiplier | max_leverage | exit_at | prefer
    "text": "Skip when top 10 wallets hold over 60%.",
    "evidence": ["case_…", "case_…"],
    "author": "consolidation",             // consolidation | human:<email> | import
    "valid_from": "2026-11-29T00:00:00Z", "valid_to": null,
    "created_at": "2026-11-29T00:00:03Z",
    "stats": { "fired": 1204, "saved_usd": 1870, "missed_usd": 630, "hit_rate": 0.94 },
    "evidence_stats": { "n": 41, "n_effective": 23.5, "edge_mean": 0.31, "ci95": [0.18, 0.44], "holdout_n": 12, "holdout_edge": 0.27, "fdr_q": 0.03 },
    "regime_tags": ["memecoin_hot"],      // where it was learned; recall warns or disables outside these
    "review_at": "2026-12-29T00:00:00Z",  // must be re-validated by then or it pauses
    "expires_at": null,
    "kill_switch": { "enabled": true, "pause_if": "rolling_30d_edge < 0 or ci95.high < 0" },
    "known_at": "2026-11-29T00:00:03Z"
  }]
}
```
- Status adds `paused` (auto, kill switch or overdue review) and `revoked` (human). A paused rule is never returned by recall.
- **Conflict resolution** is deterministic: subject beats agent, then the stricter effect wins for `skip` and `max_leverage`, and the smaller one wins for `size_multiplier`. Every conflict is logged in the trace.
- A version whose `regime_tags` do not match the current regime is returned with `regime_mismatch: true`, and an agent setting decides whether to apply it.
- `condition` is a small JSON logic: `all`, `any`, `not`, plus ops `> >= < <= == != in`. Conditions must be evaluated deterministically, with no LLM at recall time.
- `text` is the human sentence the LLM writes, and `condition` is what runs. They must agree, and consolidation validates this by evaluating `condition` against the evidence Cases.

---

## 3. Time model: two clocks

### 3.1 Fields and the as-of contract
| Field | Clock | Meaning |
|---|---|---|
| `event_at` | event | When it happened in the market (trade, price, resolution) |
| `seen_at` | knowledge | When the agent's feed delivered a fact |
| `decided_at` | knowledge | When the agent decided (= the recall cutoff) |
| `known_at` | knowledge | When the object could first be known. **On every object.** Derived objects inherit the max of their inputs |
| `recorded_at` | system | When Prior stored it |
| `settled_at` | event | When the outcome's horizon ended. Its `known_at` is when the read happened |
| `valid_from` / `valid_to` | knowledge | When a rule version was in force |

**As-of contract.** Every read accepts `as_of` (cutoff T, defaulting to now). At T, an object is visible only if `known_at <= T`, rule versions also need `valid_from <= T < valid_to`, and outcomes with `known_at > T` show as `pending`. Consolidation at T reads only outcomes with `known_at <= T`, and its output has `known_at` equal to the run time, so it is invisible to every earlier decision during replay.

Implementation: one repository function, `visible_at(T)`, that every query passes through, with no exceptions and no raw SQL elsewhere. Write paths compute `known_at` from lineage (3.2) and cannot set it lower than any input's. The leak test calls every public read with a past `as_of`, and the per-decision proof is the lookahead audit (3.4).

**LLM contamination guard [V1].** Eval datasets record `model_cutoff`, and the dashboard warns when a dataset starts before the model's cutoff. An option to anonymise tokens (swap symbols and mints for random IDs) in eval runs comes later [LATER].

### 3.2 Lineage
Every retrievable object stores `inputs: [object ids]` and `known_at = max(own time, inputs' known_at)`. Examples:
- An embedding of a Case is versioned (`emb_…`, model id, created_at). If the text embedded includes the outcome, its `known_at` is the outcome's `known_at`. MVP embeds **pre-decision fields only**, and the outcome is joined at query time under the cutoff.
- A rule version's inputs are its evidence Cases and their outcomes. Its `known_at` is the consolidation run time, which is always ≥ every input.
- Model and prompt versions have `known_at` (release time). Replay pins the version used at t0.
- Vendor data is stored as vintages. Replay reads the vintage that was current at t0, never the latest revision.
- Regime tags are computed only from data with `known_at <= t0`.

### 3.3 Decision record (what makes replay deterministic)
Stored immutably for every recall plus decision: cutoff, request body, snapshot plus vintages, retrieval candidates with scores (kept and ignored, with reasons), rule evaluations (each clause result), model id, version, temperature and seed, prompt template id and hash, full rendered context (or its hash plus a blob ref), tool and API responses (cached, so replay never calls live APIs), execution assumptions (slippage model, fee schedule) and the final action. Retention is 2 years by default, with blobs content-addressed.

### 3.4 Deterministic replay and the lookahead audit (the core proof) [MVP]
`POST /v1/cases/{id}/replay` re-runs a decision from its decision record:
1. Rebuild memory **as of the cutoff** from storage (not from cache).
2. Re-run retrieval and rule evaluation. The result must match the stored retrieval set and scores byte for byte.
3. Re-run the model with the pinned version, seed and cached tool responses. The deterministic parts must match exactly, and the LLM text is compared by hash and flagged if the provider isn't deterministic.
4. Produce the **lookahead audit**: every object touched, its `known_at`, and `max_known_at`. The audit passes only if `max_known_at <= cutoff` and the replay matches.
```json
{ "case_id": "case_…", "cutoff": "2026-12-03T08:12:04.120Z", "replay_match": true,
  "objects_touched": 58, "max_known_at": "2026-12-01T10:00:00Z", "violations": [],
  "excluded_as_future": { "outcomes": 3, "rule_versions": 1, "cases": 212 },
  "model": "claude-sonnet-4.5@2026-10", "seed": 42, "prompt_hash": "sha256:9f2c…" }
```
"excluded_as_future" is shown on purpose. It proves the filter actually removed things that existed at replay time.
The CLI command is `prior replay case_… --audit`. The console shows it as a button on every Case. The demo for judges starts here.

### 3.5 Adversarial questions the audit must answer
What did the agent know? What did it retrieve? What did it ignore, and why? Which rule versions existed then? Who promoted them and when? Would the same inputs produce the same action today? Each one is a query over the decision record and lineage, exposed in the API and console.

## 4. Multi-tenancy: agents and subjects (new, 3 Dec)

Tobi's point: one agent often trades for **many different people**, each with their own risk and style. Memory must respect that.

### 4.1 Hierarchy
```
Org
 └─ Agent  (workspace: keys, adapters, evals, agent-level memory)
     └─ Subject  (optional: one end user / portfolio; subject-level memory)
```

### 4.2 Memory scopes
| Scope | Learned from | Applies to |
|---|---|---|
| `subject` | That subject's Cases only | Only that subject |
| `agent` | Promoted from subjects, or learned from Cases with no subject | Every subject of that agent |
| `org_library` [LATER] | Explicitly copied by a human | Agents that opt in |

### 4.3 Recall precedence
When `subject_id` is given, recall returns, in this order:
1. Subject rules and playbooks
2. Agent rules and playbooks **not overridden** by a subject version with the same `handle` lineage
3. Each item is tagged with its scope, so the agent and the trace can show where it came from.

Conflicts: a subject-level rule beats the agent-level rule of the same lineage. If two rules have conflicting effects, the stricter one wins for `skip` and `max_leverage`, and the smaller one wins for `size_multiplier`. The conflict is logged in the trace.

### 4.4 Subject profile
```json
{ "id": "sub_…", "external_id": "user_4821", "agent_id": "ag_…",
  "profile": { "risk": "low", "max_position_usd": 100, "max_leverage": 3, "venues": ["jupiter"] },
  "created_at": "…" }
```
The profile holds **hard limits** set by the developer. They are applied before rules and cannot be relaxed by learning.

### 4.5 Promotion (subject to agent)
- When a rule with the same normalised condition exists, or is proposed, in at least **N subjects** (default 3, configurable) with a combined hit rate ≥ 0.8 and ≥ 20 evidence Cases, Prior proposes an **agent-level** version.
- Promotion is always a `proposed` version. A human promotes it, or auto-promote can be turned on per agent [V1].
- Privacy: an agent-level rule stores evidence Case IDs, but the dashboard shows other subjects' Cases only to org members, never through a subject-scoped key.

### 4.6 Keys and subjects
Keys stay per agent. The SDK passes `subject` on each call. An optional `subject`-bound key (a key that can only read and write one subject) is [V1], for when a dev lets end users hit Prior directly.

### 4.7 Dashboard impact
Add a **Subjects** screen and a subject filter in the shell (section 10).

---

## 5. Core services (backend)

| Service | Job | Tag |
|---|---|---|
| `ingest` | Validate and store Cases, executions and traces | MVP |
| `checkback-scheduler` | Create check-backs on record, run them when due, retry failures | MVP |
| `settler` | Turn check-back readings or resolutions into Outcomes | MVP |
| `consolidator` | Turn settled Cases into proposed rule and playbook versions | MVP (batch, manual trigger and nightly) |
| `recall` | Deterministic as-of retrieval plus condition evaluation | MVP |
| `eval-runner` | Replay a dataset across arms, walk-forward | MVP (CLI-driven) |
| `adapters` | Venue wrappers and price sources | MVP: Jupiter spot, Jupiter Predict. V1: Phoenix |
| `webhooks` | Push events to the developer | V1 |

### 5.1 Check-back
- When a Case is recorded, create check-backs from the agent's horizon config. Defaults: spot `1h, 6h, 24h, 7d`; perp `1h, 6h, 24h` + close; prediction = resolution (poll the market until resolved, with a max of 30 days).
- Price source: CoinGecko onchain (pool price by mint) for spot; Jupiter Predict market status for prediction; Phoenix market data for perp.
- Failures: 3 retries with backoff, then `status: failed`. The failure shows in the dashboard with a Retry button (`POST /v1/check-backs/{id}/retry`).
- **Timing is explicit**: a check-back is a scheduled read at `due_at`, and its result's `known_at` is the time the read actually happened (never `due_at`). A late or retried read moves `known_at` later, never earlier.
- Open positions stay `open` until exit or the max horizon. Recall can return the Case as context (what was decided) but never its unsettled outcome.
- A Case's outcome is settled at its **primary horizon**: 24h for spot, resolution for prediction, close for perp. Other horizons only enrich `price_path`.

### 5.2 Consolidation
Input: settled Cases (`settled_at <= run_time`), current rules and playbooks.
Inputs are attributed outcomes (`decision_quality`, `excess_return_pct`), never raw P&L.
Steps:
0. Split settled history by knowledge time into **train** (older) and **holdout** (the most recent 25%, at least 10 effective samples). Rules are learned on train and must also hold on holdout.
1. Cluster Cases by shared snapshot facts and regime tags, weighting by cluster (`1/cluster size`) and down-weighting luck-flagged Cases (start simple with feature buckets; a decision tree or rule mining comes later).
2. For each cluster with at least `min_evidence` (default 8), the LLM drafts `text` and a JSON `condition`.
3. **Validate**: evaluate `condition` on train and holdout. Compute n, n_effective, mean edge vs benchmark, 95% CI (bootstrap), fired, saved, missed and hit rate. Reject if n_effective < 15, the CI crosses 0, the holdout edge has the opposite sign, or the text contradicts the condition.
3b. **False-discovery control**: every candidate tested in a run counts. Apply Benjamini-Hochberg at q = 0.1 across all candidates in the run, store `fdr_q`, and drop the rest. Log the number of candidates tried, so multiple testing is visible.
4. Compare with current versions: write a new `proposed` version (for example, threshold 60% → 65%) or a new rule.
4b. **Review and expiry**: set `review_at` (default 30 days) and attach a kill switch. A nightly job re-validates current versions on the newest knowable outcomes and pauses any that fail.
5. **Too-cautious check**: for each current skip rule, count `runner_missed` Cases it caused. If missed exceeds saved over the last 30 days, propose a loosened version.
6. Write a consolidation trace.

Output: only `proposed` versions. Promotion is explicit (human or auto flag). Promotion sets the old version's `valid_to = now` and the new version's `valid_from = now`, and never backdates.

### 5.3 Recall
`recall(agent, subject?, snapshot, as_of)`:
1. Load the visible rule and playbook versions (scope + time).
2. Evaluate each `condition` against `snapshot.facts`. Missing facts → the condition is **not matched**, never a crash (bug seen in PR #3: a None clause crashed decide).
3. Return matched rules and playbooks with their effects, evidence and `evidence_stats` (n, CI), plus the top-k similar Cases **whose outcome `known_at` ≤ cutoff** (Cases still open come back without a label) (vector or feature similarity, `settled_at <= as_of`, same `mint` excluded by default to avoid self-leak).
4. Compute an advisory `decision_hint`: `skip | proceed | size_x0.5 | max_leverage_3`. The agent stays in control, and Prior only advises.
5. Write the decision record (section 3.3), including ignored candidates.

---

## 6. REST API

Base: `https://api.prior.dev/v1` (placeholder). JSON only. Auth: `Authorization: Bearer pr_live_…` or `pr_test_…`. The key decides the agent and env, so a request never passes `agent_id`.

### 6.1 Conventions
- Idempotency: `Idempotency-Key` header on all POSTs. Replays within 24h return the original response.
- Pagination: cursor-based, with `?limit=50&cursor=…` and a `next_cursor` in the response.
- Every GET accepts `as_of`.
- Errors: `{ "error": { "type": "time_order_violation", "message": "…", "field": "snapshot.seen_at" } }`. Types: `invalid_request`, `unauthorized`, `forbidden_scope`, `not_found`, `time_order_violation`, `conflict`, `rate_limited`, `upstream_unavailable`.
- Rate limit (MVP): 50 req/s per key, returned in `X-RateLimit-*` headers.

### 6.2 Scopes
`record` (write Cases and executions), `recall` (recall endpoint), `read` (all GETs), `admin` (keys, adapters, promote rules; dashboard sessions only).

### 6.3 Endpoints

**Cases** [MVP]
```
POST   /cases                       record a Case (scope: record)
POST   /cases/{id}/execution        attach or replace the execution (new version) (record)
GET    /cases                       list; filters: kind, action, symbol, mint, subject, outcome, label, from, to, needs_review (read)
GET    /cases/{id}                  full Case with outcome versions, check-backs, recalled items (read)
POST   /cases/{id}/replay        deterministic replay + lookahead audit (read) [MVP]
GET    /cases/{id}/lineage       every object touched, with known_at (read) [MVP]
POST   /cases/{id}/dispute          mark the outcome disputed, with a reason; excluded from consolidation (admin)
```

**Recall** [MVP]
```
POST   /recall
body: { "subject": "user_4821", "snapshot": { "seen_at": "…", "facts": {…} }, "instrument": {…}, "as_of": "…", "k": 5 }
resp: { "trace_id": "tr_…", "decision_hint": "skip",
        "rules": [{ "handle": "R-14", "version": 3, "scope": "agent", "effect": {"type":"skip"}, "text": "…", "evidence_count": 9 }],
        "playbooks": [ … ],
        "similar_cases": [{ "id": "case_…", "symbol": "WIF", "label": "loss", "pnl_pct": -22.1, "similarity": 0.83 }],
        "limits": { "from_subject_profile": { "max_position_usd": 100 } } }
```
Latency target: p95 under 150 ms (MVP under 400 ms).

**Check-backs** [MVP]
```
GET    /check-backs?status=pending|failed|settled
POST   /check-backs/{id}/retry
```

**Memory** [MVP for list, get and promote]
```
GET    /memory?kind=rule|playbook&scope=agent|subject&subject=…&status=current|proposed
GET    /memory/{handle}                       all versions, evidence, stats
POST   /memory/{handle}/versions/{v}/promote  (admin)
POST   /memory/{handle}/versions/{v}/revoke   (admin)
POST   /memory                                manual rule (author human) [V1]
POST   /consolidate                           trigger a consolidation run now; returns run id + trace (admin)
```

**Subjects** [MVP: create, list, get]
```
POST   /subjects                { external_id, profile }
GET    /subjects                with per-subject stats (cases, pnl, rules count)
GET    /subjects/{id}
PATCH  /subjects/{id}           profile changes create a new profile version
```
`subject` in any body or query can be the Prior `sub_…` ID or the dev's `external_id`. Recording a Case with an unknown external_id auto-creates the subject (configurable).

**Traces** [MVP: get; V1: list + replay]
```
GET    /traces/{id}
GET    /traces?case=…&type=recall|consolidate|checkback
POST   /traces/{id}/replay      { "as_of": "…", "memory_version_set": "current|as_of" } [V1]  (counterfactual: "what would today's memory have done")
```
Trace = spans `{ name, start, end, attrs, children }`. Span names: `recall.load_memory`, `recall.eval_conditions`, `recall.similar_cases`, `llm.call` (model, tokens, cost), `adapter.quote`, `adapter.swap`, `checkback.fetch_price`, `consolidate.cluster`, `consolidate.validate`.

**Evals** [MVP via CLI and API; dashboard read-only]
```
POST   /datasets                { name, filter (as GET /cases filters), from, to, model_cutoff }  freezes the Case IDs
GET    /datasets / /datasets/{id}
POST   /evals                   { dataset, arms: ["no_memory","raw_notes","rules_no_checkback","prior","shuffled"], mode: "walk_forward" }
GET    /evals/{id}              per-arm metrics, per-week curve, disagreements
```

**Adapters, Keys, Webhooks, Usage**
```
GET    /adapters                status + stats (fills, avg slippage) [MVP]
PATCH  /adapters/{name}         { enabled, settings } (admin) [MVP]
GET    /keys  POST /keys  POST /keys/{id}/revoke   (admin) [MVP]
POST   /webhooks  GET /webhooks  DELETE /webhooks/{id} [V1]
GET    /usage                   cases recorded, recalls, check-backs, by day [V1]
```

### 6.4 Webhook events [V1]
`case.recorded`, `checkback.failed`, `outcome.settled`, `memory.proposed`, `memory.promoted`, `eval.completed`. Signed with `Prior-Signature: t=…,v1=HMAC_SHA256`. Retries go up to 24h with backoff.

---

## 7. SDKs

Python first [MVP], because the existing TraceMind library is Python (PR #2/#3). TypeScript second [V1]. Both are thin and typed, and wrap the REST API. An optional **local mode** [MVP for Python] runs the same core on SQLite for offline backtests, with the same as-of guarantees.

### 7.1 Python surface
```python
from prior import Prior

prior = Prior(api_key=os.environ["PRIOR_API_KEY"])      # or Prior.local("./prior.db")

# 1. Recall before deciding
mem = prior.recall(
    subject="user_4821",
    instrument={"mint": mint, "symbol": "MOODENG", "venue": "jupiter"},
    facts={"top10_holders_pct": 41.2, "liquidity_usd": 412000, "pool_age_min": 38},
    seen_at=now,
)
if mem.decision_hint == "skip":
    prior.record(action="skip", subject="user_4821", instrument=..., facts=..., recall=mem,
                 reasoning="R-14 fired")
else:
    # 2. Trade through a wrapped adapter (records the execution automatically)
    swap = prior.adapters.jupiter.wrap(my_swap_fn)
    case = prior.record(action="buy", subject="user_4821", size_usd=50, instrument=..., facts=...,
                        recall=mem, reasoning="P-02 matched")
    result = swap(case=case, input_mint=USDC, output_mint=mint, amount=50_000_000)

# Decorator form
@prior.trace_decision(kind="spot")
def decide(snapshot): ...

# Reads
prior.cases.list(outcome="loss", as_of="2026-11-30")
prior.memory.get("R-14").versions
prior.consolidate()                      # returns proposals
prior.evals.run(dataset="nov-launches", arms=["no_memory", "prior"])
```
Requirements:
- `record` never blocks a trade path for more than 50 ms. Run it in a background queue with local disk spill if the API is down, then flush later. A failed record never raises into the trading loop unless `strict=True`.
- `recall` has a timeout (default 300 ms) and returns an empty, `degraded=True` result on timeout, so the agent keeps running.
- Typed models (pydantic), and every response object has `.trace_id`.

### 7.2 TypeScript surface [V1]
The same names in camelCase: `prior.recall()`, `prior.record()`, `prior.adapters.jupiter.wrap()`. ESM, Node 18+.

---

## 8. CLI (`prior`)

Python entry point [MVP]. It authenticates with `PRIOR_API_KEY` or `prior login` (device flow [V1]).

```
prior init                       # writes .prior.toml, picks the agent, tests the connection
prior agents list|create|use <name>
prior keys create --name "Backtest runner" --scopes record,recall,read --env test
prior cases list --outcome loss --since 7d [--subject user_4821] [--as-of 2026-11-30]
prior cases show case_…
prior recall --facts facts.json [--subject …] [--as-of …]
prior memory list [--proposed]
prior memory show R-14
prior memory promote R-14 v4
prior consolidate [--dry-run]
prior checkbacks list --failed
prior checkbacks retry cb_…
prior datasets create nov-launches --from 2026-11-01 --to 2026-11-30 --kind spot
prior eval run nov-launches --arms no_memory,raw_notes,rules_no_checkback,prior,shuffled
prior eval show ev_…            # prints the arm table
prior leak-test                 # runs the time-honesty suite against your agent's data
prior replay case_… --audit     # deterministic replay + lookahead audit
prior trace show tr_…           # prints a span waterfall in the terminal
prior subjects list
```
Output is a human table by default and `--json` for scripts. Exit code is non-zero on a failed eval gate (`prior eval run … --gate "prior.pnl > no_memory.pnl"`) for CI.

---

## 9. MCP server [MVP-lite]

`prior-mcp` exposes tools so Claude, Cursor and Codex agents can use Prior without the SDK: `prior_recall`, `prior_record_case`, `prior_list_cases`, `prior_get_rule`, `prior_propose_rule` (proposal only). It's the same API underneath. This powers the landing page's "Copy setup prompt" CTA.

---

## 10. Adapters

Adapters wrap the developer's own function. They read quotes and results and attach the `execution` to the Case. They never sign.

| Adapter | MVP scope | Check-back source |
|---|---|---|
| `jupiter` (spot) | Wrap swap fn; record quote, fill, slippage, fees, tx sig, failed swaps | CoinGecko onchain pool price by mint |
| `jupiter_predict` | Read markets and prices; record bets; poll resolution | Market resolution status |
| `phoenix` (perps) [V1, stretch for hackathon] | Record open and close, leverage, funding at entry, liq distance | Phoenix market data and funding history |
| `custom` | `prior.adapters.custom.wrap(fn, extract=lambda result: {...})` | Dev-supplied price fn |

Adapter settings (per agent): `record_quotes` (default on), `record_failed` (default on), `slippage_alert_pct` (default 2).

---

## 11. Dashboard (console)

The console is a client of the same public API. It has no private endpoints except auth and session. **The current visual design is rejected (3 Dec). The screens and data below stand, and the visual design will be redone separately.** The build agent should build the data layer and routes, and keep the UI components swappable.

### 11.1 Shell
Agent switcher · env toggle (Test or Live) · **As-of picker** (rewinds every screen) · **Subject filter** (All or one subject) · search (Case ID, token, rule handle).

### 11.2 Screens and their data
| Screen | Shows | API |
|---|---|---|
| Overview | Needs review, with vs without PnL, outcome mix, recent rule changes | `/cases?needs_review`, `/evals/latest`, `/memory?status=proposed` |
| Cases | Table: token (logo), action, size, outcome badge, PnL, subject, time; filters; empty and loading states | `/cases` |
| Case | Saw (snapshot), Decided (reasoning + recalled items), Executed, Checked back (price path), Trace | `/cases/{id}`, `/traces/{id}` |
| Memory | Rules and playbooks list; version stack; evidence; stats; Promote or Revoke; scope tag (agent or subject) | `/memory`, `/memory/{handle}` |
| Subjects (new) | Each subject: cases, PnL, own rules, risk profile; "promotable" rules across subjects | `/subjects`, `/memory?scope=subject` |
| Check-backs | Pending, failed (Retry), settled | `/check-backs` |
| Evals | Datasets, arms table, PnL curves, disagreements, leak test badge | `/datasets`, `/evals` |
| Adapters | Status, fills, slippage, settings | `/adapters` |
| API keys | List, create (shown once), revoke | `/keys` |

Needs review means a Case whose outcome is disputed, an outcome that contradicts a current rule, a failed check-back, or a proposed memory version.

Token logos: resolve `mint` → image through CoinGecko (`/coins/solana/contract/{mint}`, or onchain token info) and cache it. Fall back to the first letter.

### 11.2a Detail panel, charts and memory graph (3 Dec, pass 2)
- **Detail panel**: every object (Case, Rule, Check-back, Subject, graph node) opens in one right slide-over, min(920px, 64vw), with tabs Overview · Trace · JSON · API. Esc closes it, J/K move between rows. The Replay audit card is always visible in the Case panel.
- **Charts**: Overview shows cumulative excess return vs benchmark per eval arm, plus outcomes by day (stacked). Case shows the price path vs benchmark with check-back markers. Rule shows rolling 30-day edge with the kill-switch line at 0, plus CI as dot and whisker. Rows get sparklines. Every chart has a legend and an exact-value tooltip.
- **Memory graph**: rules, playbooks, cases (evidence), subjects and version chains as a node-link view. It respects `as_of`. API: `GET /v1/memory/graph?as_of=&subject=` returns `{nodes:[{id,type,status,known_at}], edges:[{from,to,kind: evidence|recalled_in|version_of|promoted_from}]}`.

### 11.3 Auth (dashboard)
Email and password or GitHub OAuth [MVP: GitHub]. Org members have roles owner or member [V1].

---

## 12. Evals

- **Dataset**: a frozen list of Case IDs plus their snapshots and settled outcomes, with `from`, `to` and `model_cutoff`.
- **Walk-forward**: step through the dataset in time order. At each step, the arm can see only memory built from Cases settled before that step's `decided_at`. Consolidation runs on a schedule inside the replay (for example, daily simulated time).
- **Arms (ablations)**: `no_memory` (agent alone) · `retrieval_only` (similar Cases, no rules) · `rules_only` · `playbooks_only` · `rules_no_checkback` (skips never settled) · `pnl_labels` (consolidation on raw P&L instead of attribution, which shows the outcome-bias cost) · `prior` (full) · `shuffled` (outcomes shuffled, the control).
- **Out of sample**: walk-forward only, plus a final untouched period that's never used while tuning, plus **live paper trading** from the hackathon week onward, reported separately.
- **After costs**: every P&L includes the slippage model, fees and priority fees. Capacity is reported as P&L at 1x, 5x and 25x size, using pool depth for impact.
- **Statistics**: report confidence intervals (block bootstrap by day) and the number of configurations tried. A result is called an improvement only if the CI on (prior − no_memory) excludes 0.
- **Known lies to rule out**: survivorship (dataset built from all launches, dead ones included), selection (dataset filter fixed before any run), regime (results split by regime tag), and contamination (post-cutoff data or anonymised tokens).
- **Metrics**: spot gives dumps avoided %, runners missed, paper PnL and max drawdown. Prediction gives Brier, calibration error (10 buckets) and ROI. Perp gives PnL, drawdown, liquidations and funding paid.
- **Disagreements**: Cases where arms decided differently, with the outcome. This is the most useful demo view.
- **Decision function in evals**: for the hackathon, a deterministic baseline policy plus Prior's `decision_hint`, so arms differ only by memory. An LLM agent arm comes later [V1].

---

## 13. Security and ops
- Keys are hashed at rest (SHA-256 + prefix shown), shown in full once, and revocable. Each key is logged with its last-used time.
- Test and live data are fully separated by `env`.
- No private keys, seed phrases or signing anywhere in Prior. The SDK refuses to serialise objects that look like keypairs into Case facts.
- PII: subjects store the dev's `external_id` only. Advise devs not to send names or emails.
- Storage: Postgres (cases, versions, subjects, keys) + pgvector for similar-case search. MVP local mode uses SQLite.
- Jobs: a simple worker with a `due_at` index (Postgres `SKIP LOCKED`). No Kafka.
- Observability: every API request has a `request_id` linked to its trace.

---

## 14. MVP cut (ship by Tue 8 Dec 2026, 10:00 pm WAT)

**Story:** a prediction-market agent on Jupiter Predict, plus a memecoin spot agent on Jupiter. Each runs with and without Prior. Prior learns from losses, avoids repeats, and every decision has a trace. Phoenix is a stretch.

| Day | Build |
|---|---|
| Thu 3 Dec | Schema (Case, Outcome, Rule versions, Subject) with `visible_at(T)` repository; leak test skeleton; `POST /cases`, `GET /cases`, `POST /recall` (conditions only) |
| Fri 4 Dec | Check-back scheduler + settler (CoinGecko price, Jupiter Predict resolution); Jupiter spot adapter wrap; Python SDK record and recall |
| Sat 5 Dec | Consolidator (cluster → LLM draft → validate → proposed); promote and revoke; too-cautious check; subjects + recall precedence |
| Sun 6 Dec | Eval runner (walk-forward, 5 arms) + CLI (`cases`, `memory`, `consolidate`, `eval run`, `leak-test`); MCP-lite; Phoenix stretch |
| Mon 7 Dec | Console wired to the API: Overview, Cases, Case, Memory, Subjects, Evals, Keys (with the new design when ready) |
| Tue 8 Dec | Demo data run, README (what's new this week), 2 to 3 min video, submit |

**Cut if late, in this order:** Phoenix → webhooks → MCP → Subjects screen (keep the API) → TS SDK. **Never cut:** deterministic replay with the lookahead audit, `known_at` lineage, append-only versions, attribution vs benchmark, check-back on skips, or evidence links. The demo opens with a replay audit of one decision.

---

## 15. Acceptance tests (definition of done)

1. **Leak test**: seed Cases across Nov 1–30. For 50 random `T`, every read endpoint with `as_of=T` returns no Case with `decided_at > T`, no outcome with `settled_at > T`, and no rule version with `valid_from > T`. Consolidation at T uses no outcome settled after T.
2. **Append-only**: no UPDATE or DELETE on cases, outcomes or rule_versions tables (enforced by DB grants or triggers). Promote creates and closes versions.
3. **Skip check-back**: a `skip` Case gets check-backs and can be labelled `dump_avoided` or `runner_missed`.
4. **Too-cautious**: seed a skip rule that misses 5 runners → consolidation proposes a loosened version.
5. **Missing facts**: recall with a fact missing from a condition returns "not matched" and doesn't crash.
6. **Scope**: a subject A rule is never returned for subject B. An agent rule is returned for both. A subject override beats the agent version.
7. **Promotion**: the same rule in 3 subjects with enough evidence → an agent-level `proposed` version exists, with evidence from all 3.
8. **Non-blocking SDK**: with the API down, `record` returns in under 50 ms and the Case appears after the API returns.
9. **Eval**: `prior eval run` on a 200-Case fixture outputs all 5 arms. The `shuffled` arm does not beat `prior` on the fixture.
10. **Keys**: a `read` key gets 403 on `POST /cases`, and a revoked key gets 401.
11. **Replay**: for 100 random Cases, `replay` matches the stored retrieval set and rule evaluations exactly, and the audit has `max_known_at <= cutoff` and `violations: []`. Seeding a rule version with a later `known_at` makes the audit fail.
12. **Lineage**: an embedding built from post-decision text inherits the later `known_at` and is excluded.
13. **Attribution**: a Case that lost less than its benchmark scores `excess_return_pct > 0`, and consolidation does not create a skip rule from it.
14. **FDR and holdout**: on a pure-noise fixture (random outcomes), consolidation proposes 0 rules (or ≤ 1 in 10 runs).
15. **Kill switch**: a rule whose rolling edge turns negative is auto-paused and disappears from recall.

---

## 16. Repo layout (suggested, Python)
```
prior/
  core/        models.py (pydantic), time.py (visible_at), conditions.py (JSON logic)
  store/       postgres.py, sqlite.py, migrations/
  services/    ingest.py, checkback.py, settle.py, consolidate.py, recall.py, evals.py
  adapters/    jupiter.py, jupiter_predict.py, phoenix.py, custom.py, prices/coingecko.py
  api/         app.py (FastAPI), routes/*.py, auth.py
  sdk/         client.py, local.py, queue.py
  cli/         main.py (Typer)
  mcp/         server.py
tests/         test_leak.py, test_append_only.py, test_scope.py, test_consolidate.py, …
console/       (dashboard app; consumes /v1 only)
```
Reuse the TraceMind library from PR #2/#3 where it fits. Known bugs there to fix: skills have no `valid_from` (future leak), memory facts are not scoped to a mint, and a None clause crashes decide.

---

## 17. Open decisions (Tobi)
1. Final name (Prior, Asof, Margin) and domain. The doc uses `prior` and `prior.dev` as placeholders.
2. Hackathon: Perps and Prediction (closes 8 Dec), Long Tail (1–15 Dec), or both.
3. Promotion threshold N (default 3 subjects) and whether auto-promote is allowed.
4. Hosted only, or also self-host (local mode already covers offline backtests).
5. LLM provider for consolidation (the default suggestion is one model with JSON output, temperature 0).
6. Dashboard visual design: the current one is rejected and will be redone.
