import { randomUUID } from "node:crypto";
import { CoinGeckoClient, type CoinMarket } from "@mind/coingecko";
import { type Trace, type TraceStep, assertNamespace, parseTrace } from "@mind/core";
import { type DbPool, createPool, writeTrace } from "@mind/db";
import { type PaperTradeFill, executePaperTrade } from "@mind/paper-trade";
import { retrieveMemory } from "./retrieval.js";

export interface AgentRunOptions {
  namespace?: string;
  agentId?: string;
  /** CoinGecko id to research / paper-trade. */
  tokenId?: string;
  /** Paper trade notional in USD. */
  sizeUsd?: number;
  pool?: DbPool;
  coingecko?: CoinGeckoClient;
  /** Persist Trace to Postgres (default true). */
  persist?: boolean;
}

export interface AgentRunResult {
  trace: Trace;
  paperFill: PaperTradeFill;
  persisted: boolean;
}

function nowIso(): string {
  return new Date().toISOString();
}

function step(type: TraceStep["type"], content: unknown): TraceStep {
  return { type, content, at: nowIso() };
}

/**
 * Derive a few crude regime tags from a CoinGecko market row (Phase 0 heuristic).
 * Do not invent ecosystem membership — Phase 1+ should use CoinGecko categories/platforms.
 */
export function deriveRegimeTags(market: CoinMarket): string[] {
  const tags: string[] = [];
  const vol = market.total_volume;
  const mcap = market.market_cap;
  const change = market.price_change_percentage_24h;

  if (mcap != null) {
    if (mcap < 50_000_000) tags.push("low_mcap");
    else if (mcap < 500_000_000) tags.push("mid_mcap");
    else tags.push("large_mcap");
  }

  if (vol != null && mcap != null && mcap > 0) {
    const ratio = vol / mcap;
    if (ratio > 0.3) tags.push("high_volume_spike");
    else if (ratio < 0.05) tags.push("low_turnover");
  }

  if (change != null) {
    if (change >= 10) tags.push("strong_up_24h");
    else if (change <= -10) tags.push("strong_down_24h");
  }

  return tags;
}

/**
 * One research → (empty) retrieval → paper-trade → Trace cycle.
 * No LLM required in Phase 0; decision rule is deterministic for the skeleton.
 */
export async function runResearchPaperCycle(
  options: AgentRunOptions = {},
): Promise<AgentRunResult> {
  const namespace = assertNamespace(
    options.namespace ?? process.env.MIND_NAMESPACE ?? "agent:long-tail-researcher",
  );
  const agentId = options.agentId ?? process.env.MIND_AGENT_ID ?? "phase0-research-agent";
  const tokenId = options.tokenId ?? process.env.MIND_TOKEN_ID ?? "bonk";
  const sizeUsd = options.sizeUsd ?? 25;
  const persist = options.persist ?? true;

  const coingecko =
    options.coingecko ??
    new CoinGeckoClient({
      apiKey: process.env.COINGECKO_API_KEY,
      baseUrl: process.env.COINGECKO_BASE_URL,
    });

  const ownedPool = !options.pool;
  const pool = options.pool ?? (persist ? createPool() : null);

  const startedAt = nowIso();
  const steps: TraceStep[] = [];

  try {
    steps.push(
      step("thought", {
        message: `Phase 0 research/paper cycle for ${tokenId}; memory retrieval is a stub.`,
      }),
    );

    steps.push(step("tool_call", { tool: "coingecko.getCoinMarket", args: { id: tokenId } }));
    const market = await coingecko.getCoinMarket(tokenId);
    if (!market) {
      throw new Error(`CoinGecko returned no market data for "${tokenId}"`);
    }
    steps.push(step("observation", { tool: "coingecko.getCoinMarket", data: market }));

    const regimeTags = deriveRegimeTags(market);
    steps.push(step("thought", { regime_tags: regimeTags }));

    const memory = await retrieveMemory({
      namespace,
      regimeTags,
      queryText: `${market.name} ${market.symbol} paper research`,
    });
    steps.push(
      step("retrieval", {
        skills: memory.skills,
        facts: memory.facts,
        note: memory.note,
      }),
    );

    // Deterministic Phase 0 policy: paper-buy a small notional on every run.
    steps.push(
      step("thought", {
        decision: "paper_buy",
        reason: "Phase 0 skeleton always records a clearly labeled paper buy; no live wallet.",
        size_usd: sizeUsd,
      }),
    );

    steps.push(
      step("tool_call", {
        tool: "paper_trade.execute",
        args: { tokenId, side: "buy", sizeUsd },
      }),
    );
    const paperFill = await executePaperTrade(coingecko, {
      tokenId,
      symbol: market.symbol,
      side: "buy",
      sizeUsd,
    });
    steps.push(step("action", { paper_trade: paperFill }));
    steps.push(step("observation", { paper_trade_fill: paperFill }));

    const endedAt = nowIso();
    const trace = parseTrace({
      trace_id: randomUUID(),
      namespace,
      agent_id: agentId,
      started_at: startedAt,
      ended_at: endedAt,
      mode: "paper",
      market_snapshot: {
        coingecko: {
          token_id: tokenId,
          market,
          fetched_at: endedAt,
        },
        solana: null,
      },
      regime_tags: regimeTags,
      steps,
      actions: [
        {
          type: "research_note",
          details: {
            token_id: tokenId,
            summary: `Researched ${market.name} (${market.symbol}) via CoinGecko; 24h change ${market.price_change_percentage_24h ?? "n/a"}%.`,
          },
        },
        {
          type: "paper_trade",
          details: paperFill as unknown as Record<string, unknown>,
        },
      ],
      retrieval: {
        skills: memory.skills,
        facts: memory.facts,
        note: memory.note,
      },
      outcome: null,
    });

    let persisted = false;
    if (persist) {
      if (!pool) {
        throw new Error("persist=true requires a database pool / DATABASE_URL");
      }
      await writeTrace(pool, trace);
      persisted = true;
    }

    return { trace, paperFill, persisted };
  } finally {
    if (ownedPool && pool) {
      await pool.end();
    }
  }
}
