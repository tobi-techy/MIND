import { call, describe } from "../api.js";
import {
  DASH,
  card,
  chip,
  dash,
  errorState,
  emptyState,
  h,
  instant,
  int,
  loading,
  money,
  outcomeTone,
  table,
} from "../ui.js";
import { field, pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

const FILTERS = [
  { name: "kind", placeholder: "spot · prediction" },
  { name: "action", placeholder: "buy · skip" },
  { name: "symbol", placeholder: "ZEREBRO" },
  { name: "mint", placeholder: "mint" },
  { name: "outcome", placeholder: "win · loss" },
  { name: "label", placeholder: "settled label" },
  { name: "since", placeholder: "ISO instant" },
];

function applyFilters(ctx, values) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(values)) {
    if (value) query.set(name, value);
  }
  if (ctx.query.get("needs_review")) query.set("needs_review", ctx.query.get("needs_review"));
  if (ctx.query.get("cursor")) query.set("cursor", ctx.query.get("cursor"));
  if (ctx.query.get("limit")) query.set("limit", ctx.query.get("limit"));
  ctx.navigate(`#/cases${query.toString() ? `?${query}` : ""}`);
}

export default {
  title: "Cases",
  async render(ctx) {
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Cases",
        calls: [describe("cases"), `${describe("case")} for one row`],
        lede: "Every row is a stored decision. The filters below are the route's own query fields; nothing is filtered in the browser.",
      }),
    );

    const limit = ctx.query.get("limit") || "";
    const values = Object.fromEntries(FILTERS.map((filter) => [filter.name, ctx.query.get(filter.name) || ""]));

    const controls = FILTERS.map((filter) =>
      field(
        filter.name,
        h("input", {
          type: "text",
          name: filter.name,
          value: values[filter.name],
          placeholder: filter.placeholder,
          onKeydown: (event) => {
            if (event.key === "Enter") readForm();
          },
        }),
      ),
    );

    const form = h("div", { class: "filters" }, ...controls);
    const readForm = () => {
      const next = {};
      for (const input of form.querySelectorAll("input[name]")) next[input.name] = input.value.trim();
      applyFilters(ctx, next);
    };

    page.append(
      toolbar(
        form,
        h("button", { class: "btn", text: "Apply", onClick: readForm }),
        h("button", {
          class: "btn btn-quiet",
          text: "Clear",
          onClick: () => ctx.navigate("#/cases"),
        }),
        h("span", { class: "spacer" }),
        sampleToggle("The documented sample request: limit=3", () => ctx.navigate("#/cases?limit=3"), limit === "3"),
      ),
    );

    const body = h("div", {}, loading("Cases"));
    page.append(card("Decisions", body));

    let payload;
    try {
      payload = await call("cases", {
        query: ctx.sharedQuery({ ...values, limit: limit || undefined, cursor: ctx.query.get("cursor") || undefined, needs_review: ctx.query.get("needs_review") || undefined }, { subject: true }),
      });
    } catch (error) {
      body.replaceWith(errorState(error, () => ctx.refresh()));
      return page;
    }

    const rows = payload.items || [];
    const called = `${describe("cases")}${new URLSearchParams(Object.entries(values).filter(([, v]) => v)).toString() ? `?${new URLSearchParams(Object.entries(values).filter(([, v]) => v)).toString()}` : ""}`;

    const built = rows.length
      ? table(
          [
            {
              label: "Case",
              render: (row) =>
                h(
                  "a",
                  { class: "mono link", href: `#/cases/${encodeURIComponent(row.id)}`, text: row.instrument?.symbol || row.instrument?.mint || row.id },
                ),
            },
            { label: "Kind", render: (row) => dash(row.kind) },
            { label: "Action", render: (row) => chip(row.action || DASH) },
            { label: "Decided", render: (row) => h("span", { class: "mono", text: instant(row.decided_at), title: "decided_at" }) },
            { label: "Recorded", render: (row) => h("span", { class: "mono", text: instant(row.recorded_at), title: "recorded_at" }) },
            {
              label: "Outcome",
              render: (row) =>
                chip(row.outcome?.label || row.outcome?.status || "unsettled", outcomeTone(row.outcome?.label, row.outcome?.status)),
            },
            { label: "PnL", class: "num", render: (row) => money(row.outcome?.pnl_usd) },
            { label: "Synthetic", render: (row) => (row.synthetic ? chip("synthetic", "chip-warn") : "no") },
          ],
          rows,
        )
      : emptyState({
          called,
          note: "No stored case matches these filters at this as_of.",
          onReload: () => ctx.refresh(),
          extra: [h("button", { class: "btn btn-quiet", text: "Clear filters", onClick: () => ctx.navigate("#/cases") })],
        });

    body.replaceWith(withRaw(built, payload));
    const footer = h(
      "div",
      { class: "pager" },
      h("span", { class: "muted", text: `${int(rows.length)} rows${limit ? ` · limit ${limit}` : ""}${payload.trace_id ? ` · trace ${payload.trace_id}` : ""}` }),
      payload.next_cursor
        ? h("button", {
            class: "btn",
            text: "Next page",
            onClick: () => {
              const query = new URLSearchParams();
              for (const [name, value] of Object.entries(values)) if (value) query.set(name, value);
              query.set("cursor", payload.next_cursor);
              if (limit) query.set("limit", limit);
              ctx.navigate(`#/cases?${query}`);
            },
          })
        : h("span", { class: "muted", text: "no next_cursor" }),
    );
    page.append(footer);
    return page;
  },
};
