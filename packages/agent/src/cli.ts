#!/usr/bin/env node
import path from "node:path";
import { fileURLToPath } from "node:url";
import { config as loadEnv } from "dotenv";
import { runResearchPaperCycle } from "./loop.js";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
loadEnv({ path: path.join(repoRoot, ".env") });

function parsePositiveFinite(raw: string | undefined, flag: string): number {
  if (raw === undefined || raw === "") {
    throw new Error(`${flag} requires a finite number > 0`);
  }
  const n = Number(raw);
  if (!Number.isFinite(n) || n <= 0) {
    throw new Error(`${flag} requires a finite number > 0 (got ${JSON.stringify(raw)})`);
  }
  return n;
}

function parseArgs(argv: string[]): { tokenId?: string; sizeUsd?: number; help?: boolean } {
  const out: { tokenId?: string; sizeUsd?: number; help?: boolean } = {};
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--" || arg === undefined) {
      continue;
    }
    if (arg === "--help" || arg === "-h") {
      out.help = true;
    } else if (arg === "--token" || arg === "-t") {
      const value = argv[++i];
      if (!value || value.startsWith("-")) {
        throw new Error(`${arg} requires a CoinGecko token id`);
      }
      out.tokenId = value;
    } else if (arg === "--size") {
      out.sizeUsd = parsePositiveFinite(argv[++i], "--size");
    }
  }
  return out;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help) {
    console.log(`Usage: pnpm agent:run [--token <coingecko_id>] [--size <usd>]

Runs one Mind Phase 0 research → paper-trade cycle and appends a Trace.
Never submits live Solana transactions.
`);
    return;
  }

  console.log("Mind Phase 0 — research / paper-trade cycle");
  console.log("Mode: PAPER ONLY (no wallet, no live swaps)\n");

  const result = await runResearchPaperCycle({
    tokenId: args.tokenId,
    sizeUsd: args.sizeUsd,
  });

  console.log(`trace_id:   ${result.trace.trace_id}`);
  console.log(`namespace:  ${result.trace.namespace}`);
  console.log(`token:      ${result.paperFill.symbol} (${result.paperFill.token_id})`);
  console.log(
    `paper fill: $${result.paperFill.simulated_fill_price_usd} × ${result.paperFill.simulated_token_amount.toFixed(6)} tokens`,
  );
  console.log(`side/size:  ${result.paperFill.side} $${result.paperFill.size_usd}`);
  console.log(`regime:     ${result.trace.regime_tags.join(", ") || "(none)"}`);
  console.log(`persisted:  ${result.persisted}`);
  console.log(`\n${result.paperFill.note}`);
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : err);
  process.exit(1);
});
