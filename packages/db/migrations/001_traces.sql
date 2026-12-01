-- Phase 0: append-only traces + enable pgvector for later phases.
-- Traces are never updated in place; outcome scoring in later phases
-- may add companion tables rather than mutating the JSONB payload.

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- pgvector is enabled when available (docker compose uses pgvector/pgvector).
-- Phase 0 does not store embeddings yet; plain Postgres is enough for traces.
DO $$
BEGIN
  CREATE EXTENSION IF NOT EXISTS "vector";
EXCEPTION
  WHEN OTHERS THEN
    RAISE NOTICE 'pgvector extension not available; continuing without it (unused in Phase 0)';
END
$$;

CREATE TABLE IF NOT EXISTS schema_migrations (
  id text PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS traces (
  id uuid PRIMARY KEY,
  namespace text NOT NULL,
  agent_id text NOT NULL,
  started_at timestamptz NOT NULL,
  ended_at timestamptz NOT NULL,
  payload jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT traces_id_matches_payload CHECK ((payload->>'trace_id')::uuid = id),
  CONSTRAINT traces_namespace_matches_payload CHECK ((payload->>'namespace') = namespace)
);

CREATE INDEX IF NOT EXISTS traces_namespace_started_at_idx
  ON traces (namespace, started_at DESC);

CREATE INDEX IF NOT EXISTS traces_agent_id_idx
  ON traces (agent_id);

-- Prevent accidental in-place mutation of the append-only audit log.
CREATE OR REPLACE FUNCTION mind_reject_trace_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  RAISE EXCEPTION 'traces is append-only; UPDATE/DELETE/TRUNCATE are not allowed';
END;
$$;

DROP TRIGGER IF EXISTS traces_append_only_update ON traces;
CREATE TRIGGER traces_append_only_update
  BEFORE UPDATE ON traces
  FOR EACH ROW
  EXECUTE FUNCTION mind_reject_trace_mutation();

DROP TRIGGER IF EXISTS traces_append_only_delete ON traces;
CREATE TRIGGER traces_append_only_delete
  BEFORE DELETE ON traces
  FOR EACH ROW
  EXECUTE FUNCTION mind_reject_trace_mutation();

DROP TRIGGER IF EXISTS traces_append_only_truncate ON traces;
CREATE TRIGGER traces_append_only_truncate
  BEFORE TRUNCATE ON traces
  FOR EACH STATEMENT
  EXECUTE FUNCTION mind_reject_trace_mutation();
