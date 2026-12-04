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
  statusTone,
  table,
} from "../ui.js";
import { actionButton, adminReason, field, pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

const STATUSES = ["", "proposed", "current", "paused", "replaced", "revoked"];
const SCOPES = ["", "agent", "subject"];
const KINDS = ["", "rule", "playbook"];

function select(name, options, value) {
  return h(
    "select",
    { name },
    ...options.map((option) => h("option", { value: option, text: option || "any", selected: option === value })),
  );
}

function ruleRow(row, ctx) {
  return h(
    "tr",
    {},
    h(
      "td",
      {},
      h("a", {
        class: "mono link",
        href: `#/memory?rule=${encodeURIComponent(row.rule_id)}`,
        text: dash(row.handle),
      }),
      h("div", { class: "muted small", text: row.text }),
    ),
    h("td", {}, chip(dash(row.status), statusTone(row.status))),
    h("td", { class: "mono", text: `v${int(row.version)}` }),
    h("td", { text: dash(row.kind) }),
    h("td", { class: "mono small", text: row.subject_id || "agent" }),
    h("td", { class: "num", text: int(row.evidence_count) }),
    h("td", { class: "num", text: int(row.stats?.fired) }),
    h("td", { class: "num", text: money(row.stats?.saved_usd) }),
    h("td", { class: "num", text: num(row.stats?.hit_rate, 2) }),
    h("td", { class: "mono small", text: instant(row.known_at), title: "known_at" }),
  );
}

async function ruleDetail(ctx, ruleId) {
  const wrap = h("div", {}, loading("Rule"));
  let detail;
  try {
    detail = await call("rule", { values: { rule_id: ruleId }, query: ctx.sharedQuery() });
  } catch (error) {
    wrap.replaceWith(errorState(error, () => ctx.refresh()));
    return wrap;
  }
  const newest = (detail.versions || [])[detail.versions.length - 1] || {};
  const hasProposed = (detail.versions || []).some((version) => version.status === "proposed");
  const isCurrent = newest.status === "current";
  const admin = adminReason(ctx);

  const actions = [
    actionButton(ctx, "Approve", "ruleApprove", { rule_id: detail.rule_id }, {
      confirm: `Approve the proposed version of ${detail.handle}?`,
      disabledReason: admin || (hasProposed ? null : "no proposed version exists for this rule"),
    }),
    actionButton(ctx, "Pause", "rulePause", { rule_id: detail.rule_id }, {
      confirm: `Pause the current version of ${detail.handle}?`,
      disabledReason: admin || (isCurrent ? null : "the newest version is not current"),
    }),
    actionButton(ctx, "Promote", "memoryPromote", { rule_id: newest.id || detail.rule_id }, {
      confirm: `Promote ${detail.handle} v${newest.version} to current?`,
      disabledReason: admin || (newest.id ? null : "no version to promote"),
    }),
    actionButton(ctx, "Revoke", "memoryRevoke", { rule_id: newest.id || detail.rule_id }, {
      confirm: `Revoke ${detail.handle} v${newest.version}? This is append-only; a new version records the change.`,
      disabledReason: admin || (newest.id ? null : "no version to revoke"),
    }),
  ];

  const body = h(
    "div",
    {},
    h("p", { class: "mono small", text: `${detail.rule_id} · ${detail.kind} · ${detail.subject_id || "agent-wide"}` }),
    h("p", { text: dash(detail.text) }),
    h("div", { class: "card-actions", style: "margin:8px 0 12px" }, ...actions),
    admin ? h("p", { class: "muted small", text: `Write actions are disabled: ${admin}.` }) : null,
    h("h3", { class: "subhead", text: "Trigger and effect" }),
    h(
      "pre",
      { class: "code" },
      JSON.stringify({ condition: detail.condition, effect: detail.effect }, null, 1),
    ),
    h("h3", { class: "subhead", text: "Versions, newest last" }),
    table(
      [
        { label: "Version", class: "num", render: (row) => int(row.version) },
        { label: "Status", render: (row) => chip(dash(row.status), statusTone(row.status)) },
        { label: "valid_from", render: (row) => h("span", { class: "mono small", text: instant(row.valid_from) }) },
        { label: "known_at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at) }) },
        {
          label: "change",
          render: (row) => (row.change ? chip(row.change.change || "change", statusTone(row.change.change)) : DASH),
        },
        { label: "evidence", class: "num", render: (row) => int((row.evidence || []).length) },
      ],
      detail.versions || [],
    ),
    h("h3", { class: "subhead", text: "Loosening: what this rule saved and what it missed" }),
    factsTable({
      fired: int(detail.stats?.fired),
      saved_usd: money(detail.stats?.saved_usd),
      missed_usd: money(detail.stats?.missed_usd),
      dumps_avoided: int(detail.stats?.dumps_avoided),
      runners_missed: int(detail.stats?.runners_missed),
      hit_rate: num(detail.stats?.hit_rate, 4),
    }),
    h("h3", { class: "subhead", text: `Evidence (${int((detail.evidence || []).length)} cases)` }),
    (detail.evidence || []).length
      ? h(
          "ul",
          { class: "list" },
          ...detail.evidence.map((caseId) =>
            h("li", {}, h("a", { class: "mono link", href: `#/cases/${encodeURIComponent(caseId)}`, text: caseId })),
          ),
        )
      : h("p", { class: "muted", text: "This lineage lists no evidence case ids." }),
    withRaw(h("div", {}), detail),
  );

  wrap.replaceWith(card(`Rule ${detail.handle}`, body, { note: `${describe("rule")} · ${detail.status}` }));
  return wrap;
}

export default {
  title: "Memory",
  async render(ctx) {
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Memory",
        calls: [describe("rules"), describe("memory"), `${describe("rule")} for one lineage`],
        lede: "Rule versions are append-only. Approve, pause, promote and revoke each write a new version and a rule change; nothing is edited in place.",
      }),
    );

    const values = {
      q: ctx.query.get("q") || "",
      status: ctx.query.get("status") || "",
      scope: ctx.query.get("scope") || "",
      kind: ctx.query.get("kind") || "",
    };
    const limit = ctx.query.get("limit") || "";

    const search = h("input", { type: "text", name: "q", value: values.q, placeholder: "handle or text" });
    const form = h(
      "div",
      { class: "filters" },
      field("q", search),
      field("status", select("status", STATUSES, values.status)),
      field("scope", select("scope", SCOPES, values.scope)),
      field("kind", select("kind", KINDS, values.kind)),
    );

    const apply = () => {
      const query = new URLSearchParams();
      const q = search.value.trim();
      if (q) query.set("q", q);
      for (const name of ["status", "scope", "kind"]) {
        const control = form.querySelector(`select[name="${name}"]`);
        if (control.value) query.set(name, control.value);
      }
      if (limit) query.set("limit", limit);
      ctx.navigate(`#/memory${query.toString() ? `?${query}` : ""}`);
    };
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") apply();
    });

    page.append(
      toolbar(
        form,
        h("button", { class: "btn", text: "Apply", onClick: apply }),
        h("button", { class: "btn btn-quiet", text: "Clear", onClick: () => ctx.navigate("#/memory") }),
        h("span", { class: "spacer" }),
        sampleToggle("The documented sample request: limit=3", () => ctx.navigate("#/memory?limit=3"), limit === "3"),
      ),
    );

    const rulesBody = h("div", {}, loading("Rules"));
    const itemsBody = h("div", {}, loading("Memory items"));
    page.append(
      card("Rule versions", rulesBody, { note: "one row per lineage; the row shows the newest version" }),
      card("Memory items", itemsBody, { note: describe("memory") }),
          );

    let rules;
    try {
      rules = await call("rules", {
        query: ctx.sharedQuery({ ...Object.fromEntries(Object.entries(values).filter(([, value]) => value)), limit: limit || undefined }, { subject: true }),
      });
    } catch (error) {
      rulesBody.replaceWith(errorState(error, () => ctx.refresh()));
      return page;
    }

    const rows = rules.items || [];
    if (rows.length) {
      rulesBody.replaceWith(
        h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            {},
            h(
              "thead",
              {},
              h(
                "tr",
                {},
                ...["Rule", "Status", "Version", "Kind", "Scope", "Evidence", "Fired", "Saved", "Hit rate", "Known at"].map((label) =>
                  h("th", { text: label }),
                ),
              ),
            ),
            h("tbody", {}, ...rows.map((row) => ruleRow(row, ctx))),
          ),
        ),
      );
    } else {
      rulesBody.replaceWith(
        emptyState({
          called: `${describe("rules")} → items: []`,
          note: "No rule version is visible at this as_of, so there is nothing to approve, pause, promote or revoke. Approve, pause, promote and revoke stay disabled until one exists.",
          onReload: () => ctx.refresh(),
        }),
      );
    }

    call("memory", { query: ctx.sharedQuery({ kind: values.kind || undefined, status: values.status || undefined, limit: 50 }, { subject: true }) })
      .then((payload) => {
        const items = payload.items || [];
        itemsBody.replaceWith(
          items.length
            ? table(
                [
                  { label: "Handle", render: (row) => h("span", { class: "mono", text: dash(row.handle) }) },
                  { label: "Kind", render: (row) => dash(row.kind) },
                  { label: "Status", render: (row) => chip(dash(row.status), statusTone(row.status)) },
                  { label: "Version", class: "num", render: (row) => int(row.version) },
                  { label: "Scope", render: (row) => h("span", { class: "mono small", text: row.subject_id || "agent" }) },
                  { label: "Text", render: (row) => h("span", { class: "small", text: dash(row.text) }) },
                  { label: "Known at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at), title: "known_at" }) },
                ],
                items,
              )
            : emptyState({
                called: `${describe("memory")} → items: []`,
                note: "The store holds no memory item at this as_of.",
                onReload: () => ctx.refresh(),
              }),
        );
      })
      .catch((error) => itemsBody.replaceWith(errorState(error, () => ctx.refresh())));

    const wanted = ctx.query.get("rule");
    if (wanted) page.append(await ruleDetail(ctx, wanted));
    return page;
  },
};
