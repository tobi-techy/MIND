export { createPool, type DbPool, type DbClient } from "./client.js";
export {
  writeTrace,
  readTraceById,
  listTracesByNamespace,
  TracePayloadError,
  type TraceRow,
} from "./traces.js";
