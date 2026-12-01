import { z } from "zod";
import { isValidNamespace } from "../namespace.js";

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

export const TraceStepSchema = z
  .object({
    type: TraceStepTypeSchema,
    /**
     * Required key; value may be any JSON-serializable content.
     * z.unknown() alone accepts missing keys as undefined — reject that.
     */
    content: z.custom<unknown>((val) => val !== undefined, {
      message: "Required",
    }),
    at: z.string().datetime({ offset: true }),
  })
  .strict();

export const TraceActionSchema = z
  .object({
    type: TraceActionTypeSchema,
    details: z.record(z.unknown()),
  })
  .strict();

export const MarketSnapshotSchema = z
  .object({
    coingecko: z.record(z.unknown()),
    solana: z.record(z.unknown()).nullable().optional(),
  })
  .strict();

export const TraceRetrievalSchema = z
  .object({
    skills: z.array(z.record(z.unknown())).optional(),
    facts: z.array(z.record(z.unknown())).optional(),
    note: z.string().optional(),
  })
  .strict();

export const TraceOutcomeSchema = z
  .object({
    scored_at: z.string().datetime({ offset: true }).optional(),
    price_change_1h: z.number().nullable().optional(),
    price_change_6h: z.number().nullable().optional(),
    volume_confirmation: z.boolean().nullable().optional(),
    pnl_usd: z.number().nullable().optional(),
  })
  .strict()
  .nullable()
  .optional();

/**
 * Immutable structured record of one agent run.
 * Runtime source of truth — keep packages/core/src/trace/trace.schema.json in sync.
 */
export const TraceSchema = z
  .object({
    trace_id: z.string().uuid(),
    namespace: z
      .string()
      .min(1)
      .refine(isValidNamespace, { message: "Invalid namespace format (expected kind:name)" }),
    agent_id: z.string().min(1),
    started_at: z.string().datetime({ offset: true }),
    ended_at: z.string().datetime({ offset: true }),
    mode: TraceModeSchema,
    market_snapshot: MarketSnapshotSchema,
    regime_tags: z.array(z.string()),
    steps: z.array(TraceStepSchema),
    actions: z.array(TraceActionSchema),
    retrieval: TraceRetrievalSchema.optional(),
    outcome: TraceOutcomeSchema,
  })
  .strict();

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
