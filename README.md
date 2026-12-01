# Mind

Self-improving memory infrastructure for trading agents.

Mind turns raw agent runs into durable **Traces → Facts / Cases / Skills** so Solana long-tail research agents compound experience without model fine-tuning. Memory is external, inspectable, and versioned.

This repository is currently at **Phase 0 — skeleton & contracts**: Trace schema, append-only Postgres storage, CoinGecko client, paper-trade stub, and a minimal agent loop that emits a Trace (no memory retrieval yet).

## Layout

```
packages/
  core/         Trace JSON schema + Zod types + namespace helpers
  db/           Postgres client, migrations, append-only trace store
  coingecko/    Typed CoinGecko client + in-memory TTL cache
  paper-trade/  Paper Solana action stub (simulated fill; never live)
  agent/        Minimal research → paper-trade → Trace cycle CLI
python/         Placeholder for later Fact/Case extraction jobs
```

TypeScript-first monorepo (`pnpm` workspaces). Python extraction lands in later phases without reshaping the TS packages.

## Prerequisites

- Node.js ≥ 20
- [pnpm](https://pnpm.io) 9+
- Docker (for local Postgres)

## Quick start

```bash
# Install
pnpm install

# Copy env
cp .env.example .env

# Start Postgres (pgvector-ready image; vectors unused in Phase 0)
pnpm db:up

# Apply migrations
pnpm db:migrate

# Build / typecheck (project references; safe on a clean checkout)
pnpm build
pnpm typecheck

# Unit tests (append-only DB test runs when DATABASE_URL is set)
pnpm test

# Run one research / paper-trade cycle (writes a Trace)
pnpm agent:run
# Optional: pnpm agent:run -- --token bonk --size 25
```

### Useful scripts

| Script | Purpose |
|--------|---------|
| `pnpm build` | Build all packages (`tsc -b`) |
| `pnpm typecheck` | TypeScript project-references check (no prior build required) |
| `pnpm test` | Cheap unit tests (node:test) |
| `pnpm lint` / `pnpm format` | Biome lint / format |
| `pnpm db:up` / `pnpm db:down` | Start / stop local Postgres |
| `pnpm db:migrate` | Run SQL migrations |
| `pnpm agent:run` | One agent cycle → Trace |

## Phase 0 contracts

- **Traces** are immutable JSON documents. Zod in `@mind/core` is the **runtime source of truth**; `trace.schema.json` must stay in sync for later Python consumers.
- Append-only table `traces` with validated `namespace` (`kind:name`). UPDATE/DELETE/TRUNCATE are rejected.
- Reads use `safeParseTrace` per row: invalid legacy payloads are skipped in list queries (surfaced via warn / `onInvalid`) rather than failing the whole list. Phase 1+ should add payload versioning before mixed-schema history matters.
- **Paper trading only** on the critical path: intended Solana action + simulated fill from CoinGecko price. No wallet or private keys required.
- **Retrieval** is a stub that returns empty memory so the agent loop path is wired for Phase 1+.

## Intentionally deferred

Not in this PR (later phases):

- Fact / Case extraction (ScaleDown)
- Skill distillation / auto-promote
- Hybrid retrieval + Markdown Skills
- Memory browser UI
- Live Solana swaps
- pgvector embeddings / adjacency `edges` table usage

## License

Private / TBD.
