-- Compare trace ids as UUID (case-insensitive) rather than text.
ALTER TABLE traces DROP CONSTRAINT IF EXISTS traces_id_matches_payload;
ALTER TABLE traces
  ADD CONSTRAINT traces_id_matches_payload
  CHECK ((payload->>'trace_id')::uuid = id);
