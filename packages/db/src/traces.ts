import { type Trace, parseTrace, safeParseTrace } from "@mind/core";
import type { DbPool } from "./client.js";

export interface TraceRow {
  id: string;
  namespace: string;
  agent_id: string;
  started_at: Date;
  ended_at: Date;
  payload: Trace;
  created_at: Date;
}

export class TracePayloadError extends Error {
  constructor(
    readonly traceId: string,
    readonly issues: unknown,
  ) {
    super(
      `Stored trace ${traceId} failed schema validation (schema may have evolved; Phase 1+ should version payloads).`,
    );
    this.name = "TracePayloadError";
  }
}

function decodePayload(traceId: string, payload: unknown): Trace {
  const parsed = safeParseTrace(payload);
  if (!parsed.success) {
    throw new TracePayloadError(traceId, parsed.error.issues);
  }
  return parsed.data;
}

/**
 * Append a validated Trace. Never updates existing rows.
 */
export async function writeTrace(pool: DbPool, trace: Trace): Promise<TraceRow> {
  const validated = parseTrace(trace);

  const result = await pool.query<TraceRow>(
    `
      INSERT INTO traces (id, namespace, agent_id, started_at, ended_at, payload)
      VALUES ($1::uuid, $2, $3, $4::timestamptz, $5::timestamptz, $6::jsonb)
      RETURNING id, namespace, agent_id, started_at, ended_at, payload, created_at
    `,
    [
      validated.trace_id,
      validated.namespace,
      validated.agent_id,
      validated.started_at,
      validated.ended_at,
      JSON.stringify(validated),
    ],
  );

  const row = result.rows[0];
  if (!row) {
    throw new Error("Failed to insert trace");
  }

  return {
    ...row,
    payload: decodePayload(row.id, row.payload),
  };
}

export async function readTraceById(pool: DbPool, traceId: string): Promise<TraceRow | null> {
  const result = await pool.query<TraceRow>(
    `
      SELECT id, namespace, agent_id, started_at, ended_at, payload, created_at
      FROM traces
      WHERE id = $1::uuid
    `,
    [traceId],
  );

  const row = result.rows[0];
  if (!row) return null;

  return {
    ...row,
    payload: decodePayload(row.id, row.payload),
  };
}

/**
 * List traces in a namespace.
 * Invalid legacy payloads are skipped (logged) rather than failing the whole list —
 * decide Phase 1+ versioning before relying on mixed-schema history.
 */
export async function listTracesByNamespace(
  pool: DbPool,
  namespace: string,
  options: { limit?: number; onInvalid?: (err: TracePayloadError) => void } = {},
): Promise<TraceRow[]> {
  const limit = options.limit ?? 50;
  const result = await pool.query<TraceRow>(
    `
      SELECT id, namespace, agent_id, started_at, ended_at, payload, created_at
      FROM traces
      WHERE namespace = $1
      ORDER BY started_at DESC
      LIMIT $2
    `,
    [namespace, limit],
  );

  const rows: TraceRow[] = [];
  for (const row of result.rows) {
    const parsed = safeParseTrace(row.payload);
    if (!parsed.success) {
      const err = new TracePayloadError(row.id, parsed.error.issues);
      if (options.onInvalid) {
        options.onInvalid(err);
      } else {
        console.warn(err.message);
      }
      continue;
    }
    rows.push({ ...row, payload: parsed.data });
  }
  return rows;
}
