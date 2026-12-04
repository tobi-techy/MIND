import { ApiError, call, describe } from "../api.js";
import {
  DASH,
  card,
  chip,
  emptyState,
  h,
  instant,
  int,
  loading,
  num,
  pct,
  table,
} from "../ui.js";
import { pageHead, toolbar, withRaw } from "./shared.js";

function metricKeys(blocks) {
  const keys = [];
  for (const block of blocks) {
    for (const key of Object.keys(block || {})) if (!keys.includes(key)) keys.push(key);
  }
  return keys;
}

function blockTable(rows) {
  const keys = metricKeys(rows.map((row) => row.values));
  return table(
    [
      { label: "name", render: (row) => h("span", { class: "mono", text: row.name }) },
      ...keys.map((key) => ({
        label: key,
        class: "num",
        render: (row) => metricCell(row.values?.[key]),
      })),
    ],
    rows,
  );
}

function metricCell(value) {
  if (typeof value !== "number") return DASH;
  return Number.isInteger(value) ? int(value) : num(value, 4);
}

function deltaCell(key, value) {
  if (/_count$/.test(key)) return int(value);
  if (/_pct$/.test(key) || key === "ci_low" || key === "ci_high") return pct(value, 2);
  return metricCell(value);
}

function deltaTable(deltas) {
  const names = Object.keys(deltas || {});
  const keys = metricKeys(names.map((name) => deltas[name]));
  const rows = names.map((name) => ({ name, values: deltas[name] }));
  return table(
    [
      { label: "paired delta, as the report names it", render: (row) => h("span", { class: "mono", text: row.name }) },
      ...keys.map((key) => ({
        label: key,
        class: "num",
        render: (row) => deltaCell(key, row.values?.[key]),
      })),
    ],
    rows,
  );
}

function reportBody(report, ctx) {
  const arms = (report.arms || []).map((arm) => ({ name: arm.name, values: arm.metrics || {} }));
  const held = Object.entries(report.holdout || {}).map(([name, values]) => ({ name, values: values || {} }));
  const deltas = report.deltas || {};
  const disagreements = report.disagreements || [];

  return h(
    "div",
    {},
    h(
      "div",
      { class: "grid cols-2" },
      card(
        "Report",
        h(
          "dl",
          { class: "kv" },
          ...[
            ["id", h("span", { class: "mono small", text: report.id })],
            ["dataset", h("span", { class: "mono", text: report.dataset ?? DASH })],
            ["mode", h("span", { class: "mono", text: report.mode ?? DASH })],
            ["known_at", h("span", { class: "mono small", text: instant(report.known_at), title: "known_at, when the report became knowable" })],
            ["trace_id", h("span", { class: "mono small", text: report.trace_id ?? DASH })],
            ["synthetic", report.synthetic ? chip("synthetic", "chip-warn") : "no"],
            ["arms", int(arms.length)],
          ].flatMap(([label, value]) => [h("dt", { text: label }), h("dd", {}, value)]),
        ),
        { note: "fields of the stored report" },
      ),
      card(
        "With memory vs without",
        Object.keys(deltas).length
          ? h(
              "div",
              {},
              h(
                "p",
                { class: "muted small" },
                "Each row is one paired delta the report carries. The interval is the report's own, printed as returned; the console computes no interval and no mean.",
              ),
              deltaTable(deltas),
            )
          : emptyState({
              called: "evalsLatest.deltas → {}",
              note: "This report carries no paired delta, so there is no with-versus-without read to show.",
              onReload: () => ctx.refresh(),
            }),
        { note: "delta column names come from the report" },
      ),
    ),
    h(
      "div",
      { class: "grid cols-2", style: "margin-top:14px" },
      card(
        "Arms",
        arms.length
          ? blockTable(arms)
          : emptyState({
              called: "evalsLatest.arms → []",
              note: "This report lists no arms, so there is no per-arm metric to show.",
              onReload: () => ctx.refresh(),
            }),
        { note: "one column per metric the arm reported" },
      ),
      card(
        "Holdout",
        held.length
          ? blockTable(held)
          : emptyState({
              called: "evalsLatest.holdout → {}",
              note: "This report carries no holdout block.",
              onReload: () => ctx.refresh(),
            }),
        { note: "the report's held-out totals, by arm" },
      ),
    ),
    h(
      "div",
      { style: "margin-top:14px" },
      card(
        "Disagreements",
        disagreements.length
          ? h("ul", { class: "list" }, ...disagreements.map((id) => h("li", { text: id })))
          : emptyState({
              called: "evalsLatest.disagreements → []",
              note: "The report lists no disagreement between arms.",
              onReload: () => ctx.refresh(),
            }),
        { note: `${int(disagreements.length)} listed` },
      ),
    ),
    withRaw(h("div", {}), report),
  );
}

export default {
  title: "Evals",
  async render(ctx) {
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Evals",
        calls: [describe("evalsLatest")],
        lede: "The stored eval report the API returns at this as_of. Arms, deltas, intervals and holdout totals are fields of that report; nothing here is recomputed in the browser.",
      }),
      toolbar(h("button", { class: "btn-slim", text: "Reload", onClick: () => ctx.refresh() })),
    );

    const body = h("div", {}, loading("GET /evals/latest"));
    page.append(card("Latest report", body, { note: describe("evalsLatest") }));

    try {
      const report = await call("evalsLatest", { query: ctx.sharedQuery() });
      body.replaceWith(reportBody(report, ctx));
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        body.replaceWith(
          emptyState({
            label: "No report",
            called: `${describe("evalsLatest")} → 404 ${error.type || "not_found"}`,
            note: `The route answered "${error.message}". No eval report is visible at this as_of, so this screen shows nothing rather than a placeholder.`,
            onReload: () => ctx.refresh(),
          }),
        );
      } else {
        body.replaceWith(
          error instanceof ApiError
            ? emptyState({
                called: `${describe("evalsLatest")} → ${error.status} ${error.type || ""}`.trim(),
                note: error.message,
                onReload: () => ctx.refresh(),
              })
            : emptyState({ called: describe("evalsLatest"), note: String(error.message || error), onReload: () => ctx.refresh() }),
        );
      }
    }
    return page;
  },
};
