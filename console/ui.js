// Rendering helpers. Every number here comes from a response field: a null stays a dash,
// never a zero, and an instant is printed exactly as the API returned it.

export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name === "class") node.className = value;
    else if (name === "title") node.title = value;
    else if (name === "text") node.textContent = value;
    else if (name === "html") node.innerHTML = value;
    else if (name === "dataset") Object.assign(node.dataset, value);
    else if (name.startsWith("on") && typeof value === "function") node.addEventListener(name.slice(2).toLowerCase(), value);
    else if (value === true) node.setAttribute(name, "");
    else node.setAttribute(name, String(value));
  }
  append(node, children);
  return node;
}

function append(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export const DASH = "—";

export function present(value) {
  return value !== null && value !== undefined && value !== "";
}

export function int(value) {
  if (!present(value) || typeof value !== "number" || !Number.isFinite(value)) return DASH;
  return value.toLocaleString("en-US");
}

export function num(value, digits = 2) {
  if (!present(value) || typeof value !== "number" || !Number.isFinite(value)) return DASH;
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function money(value, ccy = "USD") {
  if (!present(value) || typeof value !== "number" || !Number.isFinite(value)) return DASH;
  const sign = value < 0 ? "-" : "";
  const symbol = ccy === "USD" || ccy === "USDC" ? "$" : `${ccy} `;
  return `${sign}${symbol}${Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function pct(value, digits = 2) {
  if (!present(value) || typeof value !== "number" || !Number.isFinite(value)) return DASH;
  return `${num(value, digits)}%`;
}

export function signed(value, formatter = (v) => num(v, 2)) {
  if (!present(value) || typeof value !== "number" || !Number.isFinite(value)) return DASH;
  return `${value > 0 ? "+" : value < 0 ? "" : ""}${formatter(value)}`;
}

export function instant(value) {
  if (!present(value)) return DASH;
  return String(value);
}

export function times(value) {
  if (!present(value) || typeof value !== "number" || !Number.isFinite(value)) return DASH;
  return `${num(value, 2)}x`;
}

export function raw(value) {
  return present(value) ? String(value) : DASH;
}

export function dash(value, formatter = raw) {
  return present(value) ? formatter(value) : DASH;
}

export function chip(label, tone = "") {
  return h("span", { class: `chip ${tone}`.trim(), text: label });
}

export function outcomeTone(label, status) {
  const word = String(status || "").toLowerCase();
  if (word === "settled") return "chip-good";
  if (word === "failed") return "chip-bad";
  if (word === "pending") return "chip-warn";
  const text = String(label || "").toLowerCase();
  if (text.includes("win") || text.includes("resolved_yes") || text.includes("avoided")) return "chip-good";
  if (text.includes("loss") || text.includes("resolved_no") || text.includes("missed")) return "chip-bad";
  return "";
}

export function statusTone(status) {
  const word = String(status || "").toLowerCase();
  if (["settled", "current", "ok", "active", "resolved"].includes(word)) return "chip-good";
  if (["proposed", "pending", "waiting", "degraded", "paused"].includes(word)) return "chip-warn";
  if (["failed", "revoked", "replaced", "error"].includes(word)) return "chip-bad";
  return "";
}

export function card(title, body, { note = null, actions = [], className = "" } = {}) {
  return h(
    "section",
    { class: `card ${className}`.trim() },
    h(
      "header",
      { class: "card-head" },
      h("h2", { text: title }),
      note ? h("p", { class: "card-note", text: note }) : null,
      actions.length ? h("div", { class: "card-actions" }, ...actions) : null,
    ),
    body,
  );
}

export function metrics(rows) {
  return h(
    "div",
    { class: "metrics" },
    ...rows.map((row) =>
      h(
        "div",
        { class: "metric" },
        h("span", { class: "metric-label", text: row.label }),
        h("strong", { class: "metric-value", text: row.value }),
        row.note ? h("span", { class: "metric-note", text: row.note }) : null,
      ),
    ),
  );
}

export function table(columns, rows, { empty = null } = {}) {
  if (!rows.length && empty) return empty;
  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      {},
      h("thead", {}, h("tr", {}, ...columns.map((column) => h("th", { text: column.label, class: column.class || "" })))),
      h(
        "tbody",
        {},
        ...rows.map((row) =>
          h(
            "tr",
            {},
            ...columns.map((column) => {
              const value = column.render ? column.render(row) : dash(row[column.field], column.format);
              return h(
                "td",
                { class: column.class || "", title: column.titleOf ? column.titleOf(row) : undefined },
                value,
              );
            }),
          ),
        ),
      ),
    ),
  );
}

export function kv(pairs) {
  return h(
    "dl",
    { class: "kv" },
    ...pairs.flatMap(([label, value, title]) => [
      h("dt", { text: label }),
      h("dd", { title: title || undefined }, value instanceof Node ? value : String(value)),
    ]),
  );
}

export function loading(label = "Loading") {
  return h("div", { class: "state state-loading" }, h("span", { class: "dot dot-live" }), label ? `${label}…` : "");
}

export function errorState(error, onRetry) {
  return h(
    "div",
    { class: "state state-error" },
    h("strong", { text: `${error.type || "error"}${error.status ? ` · ${error.status}` : ""}` }),
    h("p", { text: error.message }),
    onRetry ? h("button", { class: "btn", text: "Try again", onClick: onRetry }) : null,
  );
}

export function emptyState({ called, note = null, onReload = null, extra = [], label = "No rows" }) {
  return h(
    "div",
    { class: "state state-empty" },
    h("strong", { text: label }),
    h("p", { class: "mono", text: called }),
    note ? h("p", { text: note }) : null,
    h(
      "div",
      { class: "state-actions" },
      onReload ? h("button", { class: "btn", text: "Reload", onClick: onReload }) : null,
      ...extra,
    ),
  );
}

const RAW_LIMIT = 20000;

export function rawPayload(data) {
  const text = JSON.stringify(data, null, 1);
  const shortened = text.length > RAW_LIMIT;
  return h(
    "details",
    { class: "raw" },
    h("summary", {
      text: shortened ? `Raw response · first ${int(RAW_LIMIT)} of ${int(text.length)} characters` : "Raw response",
    }),
    h("pre", { text: shortened ? `${text.slice(0, RAW_LIMIT)}\n… shortened` : text }),
  );
}

const TOASTS = () => document.getElementById("toasts");

export function toast(message, tone = "") {
  const host = TOASTS();
  if (!host) return;
  const node = h("div", { class: `toast ${tone}`.trim(), text: message });
  host.append(node);
  setTimeout(() => node.remove(), 5200);
}

export function copyButton(value, label = "Copy") {
  return h("button", {
    class: "btn btn-slim",
    text: label,
    onClick: async () => {
      try {
        await navigator.clipboard.writeText(String(value));
        toast("Copied to clipboard");
      } catch {
        toast("Clipboard is blocked; select the value and copy it", "toast-warn");
      }
    },
  });
}

export function factsTable(facts) {
  const entries = Object.entries(facts || {});
  if (!entries.length) return h("p", { class: "muted", text: "No facts on this snapshot." });
  return table(
    [
      { label: "Fact", render: (row) => h("span", { class: "mono", text: row[0] }) },
      { label: "Value", render: (row) => h("span", { class: "mono", text: formatFact(row[1]) }) },
    ],
    entries,
  );
}

function formatFact(value) {
  if (value === null || value === undefined) return DASH;
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : DASH;
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function linkCase(id, navigate) {
  return h("a", {
    class: "mono link",
    href: `#/cases/${encodeURIComponent(id)}`,
    text: id,
    onClick: (event) => {
      if (!navigate) return;
      event.preventDefault();
      navigate(`#/cases/${encodeURIComponent(id)}`);
    },
  });
}
