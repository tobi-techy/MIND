/** JSON the FastAPI app returns. Field names stay snake_case. Methods are camelCase. */

export type Action =
  | "buy"
  | "sell"
  | "skip"
  | "bet_yes"
  | "bet_no"
  | "open_long"
  | "open_short"
  | "close";

export type MarketKind = "spot" | "prediction" | "perp";

export interface Instrument {
  chain?: string;
  mint: string;
  symbol: string;
  market_id?: string | null;
  venue?: string | null;
}

export interface Snapshot {
  seen_at: string;
  facts: Record<string, unknown>;
}

export interface RetrievedItem {
  type: "rule" | "playbook" | "case";
  id: string;
  known_at: string;
  matched: boolean | null;
  score: number | null;
}

export interface RuleView {
  id: string;
  handle: string;
  version: number;
  kind: string;
  effect: { type: string; value?: number | null };
  text: string;
  matched: boolean;
  known_at: string;
  subject_id: string | null;
}

/** Recall JSON, plus client-only fields on a timeout (`degraded`, `reason`). */
export interface RecallResult {
  trace_id: string;
  as_of: string;
  decision_hint: "skip" | "proceed" | null;
  rules: RuleView[];
  playbooks: RuleView[];
  similar_cases: unknown[];
  retrieved: RetrievedItem[];
  max_known_at: string | null;
  degraded: boolean;
  reason?: string;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
  trace_id: string;
}

export interface CaseJson {
  id: string;
  agent_id: string;
  subject_id: string | null;
  env: string;
  kind: MarketKind;
  action: Action;
  instrument: Instrument;
  decided_at: string;
  snapshot: Snapshot;
  reasoning: string | null;
  recalled: {
    trace_id: string;
    cutoff: string;
    retrieved: RetrievedItem[];
    max_known_at: string | null;
  } | null;
  recorded_at: string;
  known_at: string;
  inputs: string[];
  synthetic: boolean;
  size: { quote_ccy: string; quote_amount: number; leverage?: number | null; probability?: number | null } | null;
  execution: ExecutionJson | null;
  check_backs: unknown[];
  trace_id: string;
  outcome: { status: string; label?: string; [key: string]: unknown } | null;
}

export interface ExecutionJson {
  status?: string;
  quote_price?: number | null;
  fill_price?: number | null;
  slippage_pct?: number | null;
  fees_usd?: number | null;
  tx_sig?: string | null;
  filled_pct?: number | null;
}

/** Server case plus client flags. accepted is false when the store has not confirmed the write. */
export interface RecordedCase {
  id: string;
  trace_id: string;
  action: string;
  queued: boolean;
  spilled: boolean;
  accepted: boolean;
  error: string | null;
  agent_id?: string;
  synthetic?: boolean;
  instrument?: Instrument;
  snapshot?: Snapshot;
  kind?: MarketKind;
  decided_at?: string;
  recorded_at?: string;
  known_at?: string;
  reasoning?: string | null;
  outcome?: CaseJson["outcome"];
}

export interface MemoryItem {
  id: string;
  handle: string;
  agent_id: string;
  kind: "rule" | "playbook";
  version: number;
  status: string;
  text: string;
  known_at: string;
  valid_from: string;
  valid_to: string | null;
  subject_id: string | null;
  evidence: string[];
  synthetic: boolean;
}

export interface ReplayAudit {
  trace_id: string;
  case_id: string;
  cutoff: string;
  replay_match: boolean;
  violations: { detail: string }[];
  max_known_at: string | null;
  objects_touched: number;
  objects: { type: string; id: string; known_at: string }[];
  excluded_as_future: Record<string, number>;
  passed: boolean;
}

export interface ApiKeyJson {
  id: string;
  name: string;
  prefix: string;
  env: "test" | "live";
  scopes: string[];
  agent_id: string;
  created_at: string;
  known_at: string;
  revoked_at: string | null;
  synthetic: boolean;
  token?: string;
}
