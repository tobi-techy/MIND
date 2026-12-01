import { z } from "zod";

/** Phase 0 critical path is paper-only. */
export const TraceModeSchema = z.literal("paper");

export const TraceStepTypeSchema = z.enum([
  "thought",
  "tool_call",
  "observation",
  "action",
  "retrieval",
]);

export const TraceActionTypeSchema = z.enum(["paper_trade", "research_note", "solana_swap"]);

export const TraceStepSchema = z.object({
  type: TraceStepTypeSchema,
  content: z.unknown(),
  at: z.string().datetime({ offset: true }),
});

export const TraceActionSchema = z.object({
  type: TraceActionTypeSchema,
  details: z.record(z.unknown()),
});

export const MarketSnapshotSchema = z.object({
  coingecko: z.record(z.unknown()),
  solana: z.record(z.unknown()).nullable().optional(),
});

export const TraceRetrievalSchema = z.object({
  skills: z.array(z.record(z.unknown())).default([]),
  facts: z.array(z.record(z.unknown())).default([]),
  note: z.string().optional(),
});

export const TraceOutcomeSchema = z
  .object({
    scored_at: z.string().datetime({ offset: true }).optional(),
    price_change_1h: z.number().nullable().optional(),
    price_change_6h: z.number().nullable().optional(),
    volume_confirmation: z.boolean().nullable().optional(),
    pnl_usd: z.number().nullable().optional(),
  })
  .nullable()
  .optional();

/**
 * Immutable structured record of one agent run.
 * Matches packages/core/src/trace/trace.schema.json.
 */
export const TraceSchema = z.object({
  trace_id: z.string().uuid(),
  namespace: z.string().min(1),
  agent_id: z.string().min(1),
  started_at: z.string().datetime({ offset: true }),
  ended_at: z.string().datetime({ offset: true }),
  mode: TraceModeSchema,
  market_snapshot: MarketSnapshotSchema,
  regime_tags: z.array(z.string()).default([]),
  steps: z.array(TraceStepSchema).default([]),
  actions: z.array(TraceActionSchema).default([]),
  retrieval: TraceRetrievalSchema.optional(),
  outcome: TraceOutcomeSchema,
});

export type Trace = z.infer<typeof TraceSchema>;
export type TraceStep = z.infer<typeof TraceStepSchema>;
export type TraceAction = z.infer<typeof TraceActionSchema>;
export type MarketSnapshot = z.infer<typeof MarketSnapshotSchema>;
export type TraceOutcome = z.infer<typeof TraceOutcomeSchema>;

export function parseTrace(input: unknown): Trace {
  return TraceSchema.parse(input);
}

export function safeParseTrace(input: unknown) {
  return TraceSchema.safeParse(input);
}
