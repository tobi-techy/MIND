// The one client. Every request the console makes is declared here, as a method and the
// route it calls. Nothing else in console/ names a path, so tests/test_console_routes.py can
// hold this table against the app's own route list.

export const ROUTES = {
  health: ["GET", "/health"],
  overview: ["GET", "/overview"],
  cases: ["GET", "/cases"],
  case: ["GET", "/cases/{case_id}"],
  caseLineage: ["GET", "/cases/{case_id}/lineage"],
  caseReplay: ["POST", "/cases/{case_id}/replay"],
  checkbacks: ["GET", "/checkbacks"],
  memory: ["GET", "/memory"],
  memoryItem: ["GET", "/memory/{rule_id}"],
  memoryPromote: ["POST", "/memory/{rule_id}/promote"],
  memoryRevoke: ["POST", "/memory/{rule_id}/revoke"],
  rules: ["GET", "/rules"],
  rule: ["GET", "/rules/{rule_id}"],
  ruleApprove: ["POST", "/rules/{rule_id}/approve"],
  rulePause: ["POST", "/rules/{rule_id}/pause"],
  subjects: ["GET", "/subjects"],
  subject: ["GET", "/subjects/{subject_id}"],
  adapters: ["GET", "/adapters"],
  usage: ["GET", "/usage"],
  keys: ["GET", "/keys"],
  keyCreate: ["POST", "/keys"],
  keyRevoke: ["POST", "/keys/{key_id}/revoke"],
  recall: ["POST", "/recall"],
  evalsLatest: ["GET", "/evals/latest"],
};

const STORE_KEY = "prior.console.v1";
const DEFAULT_BASE = "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(status, type, message, field) {
    super(message);
    this.status = status;
    this.type = type;
    this.field = field ?? null;
  }
}

export function readConfig() {
  let stored = {};
  try {
    stored = JSON.parse(localStorage.getItem(STORE_KEY) || "{}") || {};
  } catch {
    stored = {};
  }
  const profiles = Array.isArray(stored.profiles) ? stored.profiles.filter((row) => row && row.key) : [];
  return {
    baseUrl: (stored.baseUrl || DEFAULT_BASE).replace(/\/+$/, ""),
    profiles,
    activeProfile: Number.isInteger(stored.activeProfile) ? stored.activeProfile : 0,
  };
}

export function writeConfig(patch) {
  const current = readConfig();
  const next = { ...current, ...patch };
  localStorage.setItem(STORE_KEY, JSON.stringify(next));
  return readConfig();
}

export function activeKey() {
  const config = readConfig();
  const profile = config.profiles[config.activeProfile];
  return profile ? profile.key : "";
}

export function routeUrl(name, values = {}, query = {}) {
  const route = ROUTES[name];
  if (!route) throw new Error(`no route named ${name}`);
  let path = route[1];
  for (const [field, value] of Object.entries(values)) {
    path = path.replace(`{${field}}`, encodeURIComponent(String(value)));
  }
  const unresolved = path.match(/\{[a-z_]+\}/);
  if (unresolved) throw new Error(`route ${name} needs ${unresolved[0]}`);
  const url = new URL(config_base() + path);
  for (const [field, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    url.searchParams.set(field, String(value));
  }
  return url;
}

function config_base() {
  return readConfig().baseUrl;
}

export async function call(name, { values = {}, query = {}, body = null } = {}) {
  const route = ROUTES[name];
  if (!route) throw new Error(`no route named ${name}`);
  const [method] = route;
  const url = routeUrl(name, values, query);
  const headers = {};
  const key = activeKey();
  if (key) headers.Authorization = `Bearer ${key}`;
  if (body !== null) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: body === null ? undefined : JSON.stringify(body),
    });
  } catch (exc) {
    throw new ApiError(0, "network", `${method} ${url.pathname} did not reach ${url.origin}: ${exc.message}`);
  }
  let payload = null;
  const text = await response.text();
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { raw: text };
    }
  }
  if (!response.ok) {
    const error = (payload && payload.error) || {};
    throw new ApiError(
      response.status,
      error.type || `http_${response.status}`,
      error.message || `${method} ${url.pathname} returned ${response.status}`,
      error.field,
    );
  }
  return payload;
}

export function describe(name) {
  const route = ROUTES[name];
  return route ? `${route[0]} ${route[1]}` : name;
}
