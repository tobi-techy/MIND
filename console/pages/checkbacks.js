import { call, describe } from "../api.js";
import {
  DASH,
  card,
  chip,
  dash,
  emptyState,
  errorState,
  h,
  instant,
  int,
  loading,
  num,
  statusTone,
  table,
} from "../ui.js";
import { field, pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

const STATUSES = ["", "pending", "settled", "failed"];

export default {
  title: "Check-backs",
  async render(ctx) {
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Check-backs",
        calls: [describe("checkbacks"), describe("case")],
        lede: "A check-back is the scheduled read that settles a case. due_at is the schedule; known_at is when the reading actually became knowable.",
      }),
    );

    const status = ctx.query.get("status") || "";
    const limit = ctx.query.get("limit") || "";
    const select = h(
      "select",
      { name: "status" },
      ...STATUSES.map((value) => h("option", { value, text: value || "any status", selected: value === status })),
    );
    select.addEventListener("change", () => {
      const query = new URLSearchParams();
      if (select.value) query.set("status", select.value);
      if (limit) query.set("limit", limit);
      ctx.navigate(`#/checkbacks${query.toString() ? `?${query}` : ""}`);
    });

    page.append(
      toolbar(
        field("status", select),
        h("button", { class: "btn btn-quiet", text: "Clear", onClick: () => ctx.navigate("#/checkbacks") }),
        h("span", { class: "spacer" }),
        sampleToggle("The documented sample request: limit=3", () => ctx.navigate("#/checkbacks?limit=3"), limit === "3"),
      ),
    );

    const body = h("div", {}, loading("Check-backs"));
    page.append(card("Scheduled reads", body, { note: describe("checkbacks") }));

    let payload;
    try {
      payload = await call("checkbacks", { query: ctx.sharedQuery({ status: status || undefined, limit: limit || undefined }) });
    } catch (error) {
      body.replaceWith(errorState(error, () => ctx.refresh()));
      return page;
    }

    const rows = payload.items || [];
    const settled = rows.filter((row) => row.status === "settled").length;
    const pending = rows.filter((row) => row.status === "pending").length;
    const failed = rows.filter((row) => row.status === "failed").length;

    body.replaceWith(
      rows.length
        ? h(
            "div",
            {},
            h(
              "p",
              { class: "muted small", text: `${int(rows.length)} rows · settled ${int(settled)} · pending ${int(pending)} · failed ${int(failed)}${payload.next_cursor ? " · more available with a cursor" : ""}` },
            ),
            table(
              [
                {
                  label: "Case",
                  render: (row) =>
                    h("a", { class: "mono small link", href: `#/cases/${encodeURIComponent(row.case_id)}`, text: row.case_id }),
                },
                { label: "Horizon", render: (row) => h("span", { class: "mono", text: dash(row.horizon) }) },
                { label: "due_at", render: (row) => h("span", { class: "mono small", text: instant(row.due_at), title: "due_at, the schedule" }) },
                { label: "known_at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at), title: "known_at, the read" }) },
                { label: "status", render: (row) => chip(dash(row.status), statusTone(row.status)) },
                { label: "price_usd", class: "num", render: (row) => (typeof row.price_usd === "number" ? num(row.price_usd, 6) : DASH) },
                { label: "resolution", render: (row) => dash(row.resolution) },
                { label: "attempts", class: "num", render: (row) => int(row.attempts) },
                { label: "error", render: (row) => h("span", { class: "small", text: dash(row.error) }) },
                {
                  label: "Retry",
                  render: () =>
                    h("button", {
                      class: "btn btn-slim",
                      text: "Retry",
                      disabled: true,
                      title: "The API exposes no retry route for a check-back yet; this button stays disabled until it does.",
                    }),
                },
              ],
              rows,
            ),
            h(
              "p",
              { class: "muted small", text: "Retry is disabled on every row because the API has no retry route for a check-back: a failed read is retried by the worker, not from the console." },
            ),
            withRaw(h("div", {}), payload),
          )
        : emptyState({
            called: `${describe("checkbacks")}${status ? `?status=${status}` : ""} → items: []`,
            note: "No check-back matches this filter at this as_of.",
            onReload: () => ctx.refresh(),
            extra: [h("button", { class: "btn btn-quiet", text: "Clear status", onClick: () => ctx.navigate("#/checkbacks") })],
          }),
    );
    return page;
  },
};
