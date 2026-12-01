-- Harden append-only for environments that already applied 001 before TRUNCATE was covered.
CREATE OR REPLACE FUNCTION mind_reject_trace_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  RAISE EXCEPTION 'traces is append-only; UPDATE/DELETE/TRUNCATE are not allowed';
END;
$$;

DROP TRIGGER IF EXISTS traces_append_only_truncate ON traces;
CREATE TRIGGER traces_append_only_truncate
  BEFORE TRUNCATE ON traces
  FOR EACH STATEMENT
  EXECUTE FUNCTION mind_reject_trace_mutation();
