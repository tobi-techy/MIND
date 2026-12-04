import { call, describe } from "../api.js";
import {
  card,
  chip,
  dash,
  emptyState,
  errorState,
  h,
  instant,
  int,
  loading,
  statusTone,
  table,
} from "../ui.js";
import { pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

export default {
  title: "Adapters",
  async render(ctx) {
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Adapters",
        calls: [describe("adapters")],
        lede: "Each row is a data adapter and the last read it attempted. The route probes the upstream source, so it can take half a minute.",
      }),
    );

    const limit = ctx.query.get("limit") || "";
    page.append(
      toolbar(
        h("span", { class: "muted small", text: "The probe runs on the server for every request, so this page is slow by nature." }),
        h("span", { class: "spacer" }),
        sampleToggle("The documented sample request: limit=3", () => ctx.navigate("#/adapters?limit=3"), limit === "3"),
      ),
    );

    const body = h("div", {}, loading("Adapters (this route probes CoinGecko, so it can take up to a minute)"));
    page.append(card("Data adapters", body, { note: describe("adapters") }));

    let payload;
    try {
      payload = await call("adapters", { query: ctx.sharedQuery({ limit: limit || undefined }) });
    } catch (error) {
      body.replaceWith(errorState(error, () => ctx.refresh()));
      return page;
    }

    const rows = payload.items || [];
    body.replaceWith(
      rows.length
        ? h(
            "div",
            {},
            table(
              [
                { label: "Adapter", render: (row) => h("span", { class: "mono", text: dash(row.name || row.id) }) },
                { label: "status", render: (row) => chip(dash(row.status), statusTone(row.status)) },
                { label: "last_status", render: (row) => chip(dash(row.last_status), statusTone(row.last_status)) },
                { label: "last_sync", render: (row) => h("span", { class: "mono small", text: instant(row.last_sync), title: "last_sync" }) },
                { label: "readings", class: "num", render: (row) => int(row.readings) },
                { label: "failed", class: "num", render: (row) => (row.failed ? chip(int(row.failed), "chip-bad") : "0") },
              ],
              rows,
            ),
            withRaw(h("div", {}), payload),
          )
        : emptyState({
            called: `${describe("adapters")} → items: []`,
            note: "No adapter reported a state, which is the honest answer when no source has been read yet.",
            onReload: () => ctx.refresh(),
          }),
    );
    return page;
  },
};
