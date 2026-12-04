import { call, describe, readConfig, writeConfig, ApiError } from "./api.js";
import { h, clear, loading, errorState, toast } from "./ui.js";
import overview from "./pages/overview.js";
import cases from "./pages/cases.js";
import casePage from "./pages/case.js";
import memory from "./pages/memory.js";
import evals from "./pages/evals.js";
import subjects from "./pages/subjects.js";
import checkbacks from "./pages/checkbacks.js";
import adapters from "./pages/adapters.js";
import keys from "./pages/keys.js";
import recall from "./pages/recall.js";
import settings from "./pages/settings.js";

const PAGES = {
  overview: { page: overview, nav: "overview" },
  cases: { page: cases, nav: "cases" },
  case: { page: casePage, nav: "case" },
  memory: { page: memory, nav: "memory" },
  evals: { page: evals, nav: "evals" },
  subjects: { page: subjects, nav: "subjects" },
  checkbacks: { page: checkbacks, nav: "checkbacks" },
  adapters: { page: adapters, nav: "adapters" },
  keys: { page: keys, nav: "keys" },
  recall: { page: recall, nav: "recall" },
  settings: { page: settings, nav: "settings" },
};

const state = {
  asOf: "",
  subject: "",
  lastCaseId: "",
  subjects: [],
  keyRow: null,
};

const view = document.getElementById("view");
const footer = document.getElementById("foot-target");

export function sharedQuery(extra = {}, { subject = false } = {}) {
  const query = { ...extra };
  if (state.asOf) query.as_of = state.asOf;
  if (subject && state.subject) query.subject = state.subject;
  return query;
}

function navigate(hash) {
  if (location.hash === hash) render();
  else location.hash = hash;
}

const ctx = {
  navigate,
  state,
  call,
  describe,
  sharedQuery,
  setLastCase(id) {
    state.lastCaseId = id;
  },
  refresh: () => render(),
  setSubject(id) {
    state.subject = id;
    const select = document.getElementById("subject-filter");
    if (select) select.value = id;
    render();
  },
  setAsOfValue(value) {
    setAsOf(value);
  },
  reloadConfig() {
    paintConfig();
    render();
  },
};

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [name, ...rest] = raw.split("/").filter(Boolean);
  const alias = name === "cases" && rest.length ? "case" : name;
  const key = alias && PAGES[alias] ? alias : "overview";
  return { key, params: rest.map(decodeURIComponent) };
}

let renderSeq = 0;

async function render() {
  const { key, params } = parseHash();
  const entry = PAGES[key];
  const seq = ++renderSeq;
  for (const link of document.querySelectorAll("nav.side a")) {
    link.classList.toggle("active", link.dataset.nav === entry.nav);
  }
  if (key === "case" && !params.length) {
    if (state.lastCaseId) {
      navigate(`#/cases/${encodeURIComponent(state.lastCaseId)}`);
      return;
    }
  }
  if (key === "case" && params.length) state.lastCaseId = params[0];
  clear(view);
  view.append(loading(`Loading ${entry.page.title || key}`));
  const pageCtx = {
    ...ctx,
    params,
    query: new URLSearchParams(location.hash.split("?")[1] || ""),
    isCurrent: () => renderSeq === seq,
  };
  try {
    const node = await entry.page.render(pageCtx);
    if (renderSeq !== seq) return;
    clear(view);
    view.append(node);
    view.scrollTop = 0;
  } catch (error) {
    if (renderSeq !== seq) return;
    clear(view);
    view.append(
      h(
        "div",
        { class: "card" },
        h("h1", { text: entry.page.title || key, class: "page-head" }),
        error instanceof ApiError
          ? errorState(error, render)
          : h("div", { class: "state state-error" }, h("strong", { text: "Page failed" }), h("p", { text: String(error.message || error) })),
        error instanceof ApiError && error.status === 401
          ? h("p", { class: "muted" }, "Add an API key in ", h("a", { href: "#/settings", text: "Settings" }), ".")
          : null,
      ),
    );
  }
}

window.addEventListener("hashchange", render);

// ---------------------------------------------------------------------------
// top bar: health, agent keys, env, as-of, subject filter
// ---------------------------------------------------------------------------

const healthDot = document.getElementById("health-dot");
const healthText = document.getElementById("health-text");
const healthStamp = document.getElementById("health-stamp");
const asOfInput = document.getElementById("asof");
const asOfSent = document.getElementById("asof-sent");
const subjectSelect = document.getElementById("subject-filter");
const agentSelect = document.getElementById("agent-select");
const envChip = document.getElementById("env-chip");

async function checkHealth() {
  try {
    const body = await call("health");
    healthDot.className = "dot dot-ok";
    healthText.textContent = `api ${body.status} · v${body.version}`;
    healthStamp.textContent = body.as_of || "";
    healthStamp.title = describe("health");
  } catch (error) {
    healthDot.className = "dot dot-down";
    healthText.textContent = "api unreachable";
    healthStamp.textContent = error.status === 0 ? readConfig().baseUrl : `${error.status}`;
    healthStamp.title = error.message;
  }
}

function setAsOf(value) {
  state.asOf = value || "";
  if (asOfInput && !value) asOfInput.value = "";
  asOfSent.textContent = state.asOf ? `as_of ${state.asOf}` : "as_of now";
  asOfSent.title = state.asOf ? "Sent as as_of on every request" : "The server defaults as_of to now";
  render();
}

function toInstant(localValue) {
  if (!localValue) return "";
  const parsed = new Date(localValue);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toISOString().replace(".000Z", "Z");
}

document.getElementById("asof-clear").addEventListener("click", () => {
  asOfInput.value = "";
  setAsOf("");
});

asOfInput.addEventListener("change", () => {
  setAsOf(toInstant(asOfInput.value));
});

subjectSelect.addEventListener("change", () => {
  state.subject = subjectSelect.value;
  render();
});

function paintConfig() {
  const config = readConfig();
  clear(agentSelect);
  if (!config.profiles.length) {
    agentSelect.append(h("option", { value: "", text: "no key saved" }));
    agentSelect.disabled = true;
    envChip.textContent = "env —";
    footer.textContent = config.baseUrl;
    return;
  }
  agentSelect.disabled = config.profiles.length < 2;
  config.profiles.forEach((profile, index) => {
    const label = profile.label || `key ${index + 1}`;
    agentSelect.append(
      h("option", { value: String(index), text: label, selected: index === config.activeProfile }),
    );
  });
  const active = config.profiles[config.activeProfile] || config.profiles[0];
  envChip.textContent = active && active.env ? `env ${active.env}` : "env —";
  footer.textContent = config.baseUrl;
}

agentSelect.addEventListener("change", () => {
  writeConfig({ activeProfile: Number(agentSelect.value) });
  paintConfig();
  loadKeyRow();
  loadSubjects();
  render();
});

async function loadKeyRow() {
  state.keyRow = null;
  try {
    const body = await call("keys", { query: { limit: 200 } });
    const rows = body.items || [];
    const key = readConfig();
    const profile = key.profiles[key.activeProfile];
    const match = rows.find((row) => profile && row.prefix === String(profile.key).slice(0, profile.prefixLength || 16));
    state.keyRow = match || rows.find((row) => !row.revoked_at) || rows[0] || null;
    if (state.keyRow) {
      envChip.textContent = `env ${state.keyRow.env}`;
      envChip.title = `key ${state.keyRow.prefix}… · agent ${state.keyRow.agent_id} · scopes ${(state.keyRow.scopes || []).join(", ")}`;
    }
  } catch {
    state.keyRow = null;
  }
}

async function loadSubjects() {
  clear(subjectSelect);
  subjectSelect.append(h("option", { value: "", text: "All subjects" }));
  try {
    const body = await call("subjects", { query: sharedQuery({ limit: 200 }) });
    state.subjects = body.items || [];
    for (const subject of state.subjects) {
      subjectSelect.append(
        h("option", {
          value: subject.id,
          text: subject.external_id || subject.id,
          selected: subject.id === state.subject,
        }),
      );
    }
    subjectSelect.disabled = !state.subjects.length;
    subjectSelect.title = state.subjects.length
      ? describe("subjects")
      : `${describe("subjects")} returned no subjects at this as_of`;
  } catch (error) {
    subjectSelect.disabled = true;
    subjectSelect.title = `${describe("subjects")}: ${error.message}`;
    state.subjects = [];
  }
  if (state.subject && !state.subjects.some((row) => row.id === state.subject)) {
    state.subject = "";
    subjectSelect.value = "";
  }
}

// ---------------------------------------------------------------------------
// search palette
// ---------------------------------------------------------------------------

const palette = document.getElementById("palette");
const paletteInput = document.getElementById("palette-input");
const paletteResults = document.getElementById("palette-results");

function openPalette() {
  palette.hidden = false;
  paletteInput.value = "";
  clear(paletteResults);
  paletteInput.focus();
}

function closePalette() {
  palette.hidden = true;
}

document.getElementById("search-open").addEventListener("click", openPalette);
palette.addEventListener("click", (event) => {
  if (event.target === palette) closePalette();
});

let searchToken = 0;

async function runSearch(term) {
  const token = ++searchToken;
  clear(paletteResults);
  const text = term.trim();
  if (!text) return;
  const hits = [];
  if (text.startsWith("case_")) {
    hits.push({ href: `#/cases/${encodeURIComponent(text)}`, label: text, sub: describe("case") });
  }
  const [caseBody, ruleBody] = await Promise.allSettled([
    call("cases", { query: sharedQuery({ symbol: text, mint: text, limit: 5 }) }),
    call("rules", { query: sharedQuery({ q: text, limit: 5 }) }),
  ]);
  if (token !== searchToken) return;
  if (caseBody.status === "fulfilled") {
    for (const row of caseBody.value.items || []) {
      hits.push({
        href: `#/cases/${encodeURIComponent(row.id)}`,
        label: `${row.instrument?.symbol || row.instrument?.mint || row.id} · ${row.action}`,
        sub: row.id,
      });
    }
  }
  if (ruleBody.status === "fulfilled") {
    for (const row of ruleBody.value.items || []) {
      hits.push({
        href: `#/memory?rule=${encodeURIComponent(row.rule_id || row.id)}`,
        label: row.handle || row.rule_id,
        sub: `${row.status} · v${row.version} · ${row.rule_id}`,
      });
    }
  }
  clear(paletteResults);
  if (!hits.length) {
    paletteResults.append(
      h("p", { class: "hint", text: `No case or rule matched "${text}" (${describe("cases")}, ${describe("rules")}).` }),
    );
    return;
  }
  for (const hit of hits) {
    paletteResults.append(
      h("a", { class: "hit", href: hit.href, onClick: () => closePalette() }, hit.label, h("span", { class: "sub", text: hit.sub })),
    );
  }
}

let searchTimer = null;
paletteInput.addEventListener("input", () => {
  const term = paletteInput.value;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => runSearch(term), 180);
});

paletteInput.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closePalette();
  if (event.key === "Enter") {
    const first = paletteResults.querySelector("a.hit");
    if (first) {
      event.preventDefault();
      closePalette();
      navigate(first.getAttribute("href"));
    }
  }
});

document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openPalette();
  }
});

// ---------------------------------------------------------------------------
// boot
// ---------------------------------------------------------------------------

paintConfig();
asOfSent.textContent = "as_of now";
asOfSent.title = "The server defaults as_of to now";
checkHealth();
setInterval(checkHealth, 15000);
if (readConfig().profiles.length) {
  loadKeyRow();
  loadSubjects();
} else {
  subjectSelect.disabled = true;
  subjectSelect.append(h("option", { value: "", text: "All subjects" }));
  toast("No API key saved yet. Add one in Settings.", "toast-warn");
}
render();
