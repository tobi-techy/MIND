import { call, describe } from "../api.js";
import {
  DASH,
  card,
  chip,
  dash,
  emptyState,
  errorState,
  factsTable,
  h,
  instant,
  int,
  loading,
  money,
  num,
  outcomeTone,
  statusTone,
  table,
} from "../ui.js";
import { field, grid, pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

function statsTable(stats) {
  return factsTable({
    cases: int(stats?.cases),
    settled: int(stats?.settled),
    trades: int(stats?.trades),
    skips: int(stats?.skips),
    win_rate: stats?.settled ? `${num(stats.win_rate, 1)}%` : DASH,
    pnl_usd: money(stats?.pnl_usd),
    rules: int(stats?.rules),
    rules_proposed: int(stats?.rules_proposed),
  });
}

async function detail(ctx, subjectId) {
  const page = h("div", {});
  page.append(
    ...pageHead({
      title: "Subject",
      calls: [describe("subject"), describe("cases"), describe("rules")],
      lede: subjectId,
    }),
    h("p", {}, h("a", { class: "link", href: "#/subjects", text: "← all subjects" })),
  );

  let subject;
  try {
    subject = await call("subject", { values: { subject_id: subjectId }, query: ctx.sharedQuery() });
  } catch (error) {
    page.append(card("Subject", errorState(error, () => ctx.refresh())));
    return page;
  }

  page.append(
    h(
      "div",
      { class: "case-head" },
      h("span", { class: "avatar", title: subject.id, text: (subject.external_id || "?").slice(0, 1).toUpperCase() }),
      h(
        "div",
        {},
        h("h2", { class: "case-symbol", text: dash(subject.external_id) }),
        h("p", { class: "mono small", text: subject.id }),
      ),
      subject.synthetic ? chip("synthetic", "chip-warn") : null,
    ),
  );

  page.append(
    grid([
      card(
        "Identity",
        kv([
          ["external_id", h("span", { class: "mono", text: dash(subject.external_id) })],
          ["agent", h("span", { class: "mono small", text: dash(subject.agent_id) })],
          ["known_at", instant(subject.known_at), "known_at"],
          ["created_at", instant(subject.created_at), "created_at"],
        ]),
      ),
      card("Stats over this subject's cases", statsTable(subject.stats)),
    ]),
  );

  const rules = subject.rules || [];
  page.append(
    card(
      "Rules scoped to this subject",
      rules.length
        ? table(
            [
              { label: "Handle", render: (row) => h("a", { class: "mono link", href: `#/memory?rule=${encodeURIComponent(row.handle || row.id)}`, text: dash(row.handle) }) },
              { label: "Status", render: (row) => chip(dash(row.status), statusTone(row.status)) },
              { label: "Version", class: "num", render: (row) => int(row.version) },
              { label: "Kind", render: (row) => dash(row.kind) },
              { label: "Known at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at) }) },
            ],
            rules,
          )
        : emptyState({ called: `${describe("subject")} → rules: []`, note: "No rule version is scoped to this subject at this as_of." }),
    ),
  );

  const casesBody = h("div", {}, loading("Cases"));
  page.append(card("Cases for this subject", casesBody, { note: `${describe("cases")}?subject=${subject.id}` }));
  call("cases", { query: ctx.sharedQuery({ subject: subject.id, limit: 20 }) })
    .then((payload) => {
      const rows = payload.items || [];
      casesBody.replaceWith(
        rows.length
          ? table(
              [
                { label: "Case", render: (row) => h("a", { class: "mono link", href: `#/cases/${encodeURIComponent(row.id)}`, text: row.instrument?.symbol || row.id }) },
                { label: "Action", render: (row) => chip(row.action || DASH) },
                { label: "Decided", render: (row) => h("span", { class: "mono small", text: instant(row.decided_at), title: "decided_at" }) },
                { label: "Outcome", render: (row) => chip(row.outcome?.label || row.outcome?.status || "unsettled", outcomeTone(row.outcome?.label, row.outcome?.status)) },
                { label: "PnL", class: "num", render: (row) => money(row.outcome?.pnl_usd) },
              ],
              rows,
            )
          : emptyState({ called: `${describe("cases")}?subject=${subject.id} → items: []`, note: "No case is attached to this subject at this as_of." }),
      );
    })
    .catch((error) => casesBody.replaceWith(errorState(error, () => ctx.refresh())));

  page.append(withRaw(h("div", {}), subject));
  return page;
}

export default {
  title: "Subjects",
  async render(ctx) {
    if (ctx.params[0]) return detail(ctx, ctx.params[0]);

    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Subjects",
        calls: [describe("subjects")],
        lede: "Subjects group cases by the thing being traded. The stats are computed by the route over the cases visible at this as_of.",
      }),
    );

    const q = ctx.query.get("q") || "";
    const limit = ctx.query.get("limit") || "";
    const search = h("input", { type: "text", name: "q", value: q, placeholder: "external id" });
    const apply = () => {
      const query = new URLSearchParams();
      if (search.value.trim()) query.set("q", search.value.trim());
      if (limit) query.set("limit", limit);
      ctx.navigate(`#/subjects${query.toString() ? `?${query}` : ""}`);
    };
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") apply();
    });

    page.append(
      toolbar(
        field("q", search),
        h("button", { class: "btn", text: "Apply", onClick: apply }),
        h("button", { class: "btn btn-quiet", text: "Clear", onClick: () => ctx.navigate("#/subjects") }),
        h("span", { class: "spacer" }),
        sampleToggle("The documented sample request: limit=3", () => ctx.navigate("#/subjects?limit=3"), limit === "3"),
      ),
    );

    const body = h("div", {}, loading("Subjects"));
    page.append(card("Subjects", body, { note: describe("subjects") }));

    let payload;
    try {
      payload = await call("subjects", { query: ctx.sharedQuery({ q: q || undefined, limit: limit || undefined }, { subject: true }) });
    } catch (error) {
      body.replaceWith(errorState(error, () => ctx.refresh()));
      return page;
    }

    const rows = payload.items || [];
    body.replaceWith(
      rows.length
        ? table(
            [
              {
                label: "Subject",
                render: (row) =>
                  h("a", {
                    class: "mono link",
                    href: `#/subjects/${encodeURIComponent(row.external_id || row.id)}`,
                    text: dash(row.external_id),
                  }),
              },
              { label: "Cases", class: "num", render: (row) => int(row.stats?.cases) },
              { label: "Settled", class: "num", render: (row) => int(row.stats?.settled) },
              { label: "Win rate", class: "num", render: (row) => (row.stats?.settled ? `${num(row.stats.win_rate, 1)}%` : DASH) },
              { label: "PnL", class: "num", render: (row) => money(row.stats?.pnl_usd) },
              { label: "Rules", class: "num", render: (row) => int(row.stats?.rules) },
              { label: "Proposed", class: "num", render: (row) => int(row.stats?.rules_proposed) },
              { label: "known_at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at), title: "known_at" }) },
            ],
            rows,
          )
        : emptyState({
            called: `${describe("subjects")}${q ? `?q=${q}` : ""} → items: []`,
            note: "No subject is visible at this as_of. The store in use has cases whose subject_id is null, so this list is empty by data, not by error.",
            onReload: () => ctx.refresh(),
            extra: [h("button", { class: "btn btn-quiet", text: "Clear search", onClick: () => ctx.navigate("#/subjects") })],
          }),
    );
    return page;
  },
};
