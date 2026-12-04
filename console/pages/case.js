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
  kv,
  loading,
  money,
  num,
  outcomeTone,
  pct,
  statusTone,
  table,
  toast,
} from "../ui.js";
import { grid, pageHead, withRaw } from "./shared.js";

function avatar(instrument) {
  const letter = (instrument?.symbol || instrument?.mint || "?").slice(0, 1).toUpperCase();
  return h("span", { class: "avatar", title: instrument?.mint || "no mint", text: letter });
}

function money2(value) {
  return value === null || value === undefined ? DASH : num(value, 6);
}

export default {
  title: "Case",
  async render(ctx) {
    const caseId = ctx.params[0];
    if (!caseId) {
      return h(
        "div",
        {},
        ...pageHead({ title: "Case", calls: [describe("case")] }),
        emptyState({
          called: `${describe("case")} with no case id`,
          note: "Open a case from Cases, or press ⌘K and paste a case id.",
          extra: [h("a", { class: "btn", href: "#/cases", text: "Go to Cases" })],
        }),
      );
    }

    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Case",
        calls: [describe("case"), describe("caseLineage"), describe("caseReplay")],
        lede: caseId,
      }),
      h("p", {}, h("a", { class: "link", href: "#/cases", text: "← all cases" })),
    );

    let record;
    try {
      record = await call("case", { values: { case_id: caseId }, query: ctx.sharedQuery() });
    } catch (error) {
      page.append(card("Case", errorState(error, () => ctx.refresh())));
      return page;
    }
    ctx.setLastCase(record.id);

    const outcome = record.outcome || null;
    const settled = outcome && outcome.status !== "pending";

    page.append(
      h(
        "div",
        { class: "case-head" },
        avatar(record.instrument),
        h(
          "div",
          {},
          h("h2", { class: "case-symbol", text: record.instrument?.symbol || record.instrument?.mint || record.id }),
          h("p", { class: "mono small", text: `${record.id} · ${record.env} · ${record.kind}` }),
        ),
        chip(record.action, "chip-good"),
        record.arm ? chip(`arm ${record.arm}`) : null,
        record.synthetic ? chip("synthetic", "chip-warn") : null,
      ),
    );

    const summary = card(
      "Decided",
      kv([
        ["decided_at", instant(record.decided_at), "the decision instant, printed as returned"],
        ["recorded_at", instant(record.recorded_at), "when the record was written"],
        ["known_at", instant(record.known_at), "when this record became knowable"],
        ["agent", h("span", { class: "mono", text: dash(record.agent_id) })],
        ["subject", record.subject_id ? h("a", { class: "mono link", href: `#/subjects/${encodeURIComponent(record.subject_id)}`, text: record.subject_id }) : "—"],
        ["trace_id", h("span", { class: "mono", text: dash(record.trace_id) })],
        ["size", record.size ? `${dash(record.size.quote_amount)} ${dash(record.size.quote_ccy)}${record.size.leverage ? ` · ${record.size.leverage}x` : ""}` : DASH],
        ["execution", record.execution ? h("span", { class: "mono", text: JSON.stringify(record.execution) }) : DASH],
      ]),
      { note: "when, as what, and with which key" },
    );

    const snapshot = card(
      "Saw",
      h(
        "div",
        {},
        h("p", { class: "muted small", text: `seen_at ${instant(record.snapshot?.seen_at)} · facts are what the agent could see at that instant` }),
        factsTable(record.snapshot?.facts || {}),
      ),
      { note: "the context and facts visible at decided_at" },
    );

    page.append(grid([snapshot, summary]));

    page.append(
      card(
        "Reasoning",
        record.reasoning ? h("p", { text: record.reasoning }) : emptyState({ called: "case.reasoning → null", note: "This case carries no reasoning text." }),
      ),
    );

    const recalled = record.recalled || null;
    page.append(
      card(
        "Recall at decision time",
        recalled
          ? h(
              "div",
              {},
              kv([
                ["trace_id", h("span", { class: "mono", text: dash(recalled.trace_id) })],
                ["cutoff", instant(recalled.cutoff), "the retrieval cutoff"],
                ["max_known_at", instant(recalled.max_known_at), "newest known_at any retrieved object carried"],
                ["retrieved", int((recalled.retrieved || []).length)],
              ]),
              (recalled.retrieved || []).length
                ? table(
                    [
                      { label: "Type", render: (row) => dash(row.type) },
                      { label: "Id", render: (row) => h("span", { class: "mono small", text: dash(row.id) }) },
                      { label: "Known at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at) }) },
                      {
                        label: "Matched",
                        render: (row) => (row.matched === true ? chip("matched", "chip-good") : row.matched === false ? chip("not matched", "chip-quiet") : DASH),
                      },
                    ],
                    recalled.retrieved,
                  )
                : emptyState({
                    called: "case.recalled.retrieved → []",
                    note: "Nothing was retrieved for this decision, so the policy ran on the context alone.",
                  }),
            )
          : emptyState({ called: "case.recalled → null", note: "This record has no retrieval log." }),
      ),
    );

    if (record.intent || (record.inputs || []).length || (record.warnings || []).length) {
      page.append(
        card(
          "Intent, inputs and warnings",
          h(
            "div",
            {},
            record.intent ? h("pre", { class: "code", text: JSON.stringify(record.intent, null, 1) }) : null,
            (record.inputs || []).length
              ? h("p", {}, h("strong", { text: "inputs: " }), h("span", { class: "mono small", text: record.inputs.join(", ") }))
              : null,
            (record.warnings || []).length
              ? h("ul", { class: "list" }, ...record.warnings.map((warning) => h("li", { text: warning })))
              : null,
          ),
        ),
      );
    }

    const outcomeBody = h("div", {});
    if (!settled) {
      outcomeBody.append(
        emptyState({ called: "case.outcome → pending", note: "The outcome is still pending at this as_of." }),
      );
    } else {
      const attributionBlock = outcome.attribution || {};
      outcomeBody.append(
        kv([
          ["label", chip(dash(outcome.label), outcomeTone(outcome.label, outcome.status))],
          ["status", chip(dash(outcome.status), statusTone(outcome.status))],
          ["settled_at", instant(outcome.settled_at), "settled_at, the read instant"],
          ["known_at", instant(outcome.known_at), "when the outcome became knowable"],
          ["pnl_usd", money(outcome.pnl_usd)],
          ["pnl_pct", pct(outcome.pnl_pct)],
          ["counterfactual_pnl_usd", money(outcome.counterfactual_pnl_usd)],
          ["brier", num(outcome.brier, 4)],
          ["disputed", outcome.disputed ? chip("disputed", "chip-warn") : "no"],
          ["settled_by", dash(outcome.settled_by)],
        ]),
        h("h3", { class: "subhead", text: "Attribution" }),
        factsTable({
          benchmark: dash(attributionBlock.benchmark),
          benchmark_return_pct: pct(attributionBlock.benchmark_return_pct),
          decision_return_pct: pct(attributionBlock.decision_return_pct),
          excess_return_pct: pct(attributionBlock.excess_return_pct),
          execution_cost_pct: pct(attributionBlock.execution_cost_pct),
          intent_met: attributionBlock.intent_met === null || attributionBlock.intent_met === undefined ? DASH : String(attributionBlock.intent_met),
          luck_flag: dash(attributionBlock.luck_flag),
          decision_quality: num(attributionBlock.decision_quality, 4),
        }),
        h("h3", { class: "subhead", text: "Price path" }),
        Object.keys(outcome.price_path || {}).length
          ? table(
              [
                { label: "Horizon", render: (row) => h("span", { class: "mono", text: row.horizon }) },
                { label: "Price", class: "num", render: (row) => money2(row.price) },
              ],
              Object.entries(outcome.price_path).map(([horizon, price]) => ({ horizon, price })),
            )
          : h("p", { class: "muted", text: "This outcome carries no price path." }),
      );
    }
    page.append(card("Checked back", outcomeBody, { note: settled ? "a settled read of the outcome" : "the outcome is pending" }));

    page.append(
      card(
        "Checks scheduled",
        (record.check_backs || []).length
          ? table(
              [
                { label: "Horizon", render: (row) => h("span", { class: "mono", text: dash(row.horizon) }) },
                { label: "due_at", render: (row) => h("span", { class: "mono small", text: instant(row.due_at), title: "due_at" }) },
                { label: "status", render: (row) => chip(dash(row.status), statusTone(row.status)) },
                { label: "known_at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at), title: "known_at, the read instant" }) },
                { label: "price_usd", class: "num", render: (row) => money2(row.price_usd) },
                { label: "attempts", class: "num", render: (row) => int(row.attempts) },
                { label: "error", render: (row) => dash(row.error) },
              ],
              record.check_backs,
            )
          : emptyState({ called: "case.check_backs → []", note: "No check-back was scheduled on this case." }),
        { note: "due_at is the schedule; known_at is the read" },
      ),
    );

    const lineageBody = h("div", {}, loading("Lineage"));
    page.append(
      card("Lineage", lineageBody, { note: "every object this case touched, with its known_at" }),
    );
    call("caseLineage", { values: { case_id: caseId }, query: ctx.sharedQuery() })
      .then((payload) => {
        const items = payload.items || [];
        lineageBody.replaceWith(
          items.length
            ? table(
                [
                  { label: "Type", render: (row) => dash(row.type) },
                  {
                    label: "Id",
                    render: (row) =>
                      row.type === "case"
                        ? h("a", { class: "mono small link", href: `#/cases/${encodeURIComponent(row.id)}`, text: row.id })
                        : h("span", { class: "mono small", text: dash(row.id) }),
                  },
                  { label: "known_at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at), title: "known_at" }) },
                ],
                items,
              )
            : emptyState({ called: `${describe("caseLineage")} → items: []`, note: "The lineage listed no object." }),
        );
      })
      .catch((error) => lineageBody.replaceWith(errorState(error, () => ctx.refresh())));

    const replayBody = h(
      "div",
      {},
      h("p", { class: "muted small", text: "Replays this case against the rules visible at its decided_at and reports every object it touched." }),
    );
    const replayOut = h("div", {});
    const runReplay = h("button", {
      class: "btn",
      text: "Run replay",
      title: describe("caseReplay"),
      onClick: async (event) => {
        event.currentTarget.disabled = true;
        replayOut.replaceChildren(loading("Replay"));
        try {
          const audit = await call("caseReplay", { values: { case_id: caseId } });
          replayOut.replaceChildren(
            kv([
              ["passed", audit.passed ? chip("passed", "chip-good") : chip("violations", "chip-bad")],
              ["replay_match", String(audit.replay_match)],
              ["cutoff", instant(audit.cutoff), "replayed at the case's own decided_at"],
              ["objects_touched", int(audit.objects_touched)],
              ["max_known_at", instant(audit.max_known_at)],
              ["violations", int((audit.violations || []).length)],
              ["excluded_as_future", h("span", { class: "mono small", text: JSON.stringify(audit.excluded_as_future || {}) })],
              ["trace_id", h("span", { class: "mono small", text: dash(audit.trace_id) })],
            ]),
            (audit.violations || []).length
              ? h("ul", { class: "list" }, ...audit.violations.map((item) => h("li", { text: item.detail || JSON.stringify(item) })))
              : null,
            withRaw(h("div", {}), audit),
          );
          toast(`Replay ${audit.passed ? "passed" : "found violations"}`);
        } catch (error) {
          replayOut.replaceChildren(errorState(error, () => replayOut.replaceChildren()));
          toast(`Replay failed: ${error.message}`, "toast-bad");
        } finally {
          event.currentTarget.disabled = false;
        }
      },
    });
    replayBody.append(h("div", { class: "card-actions", style: "margin:8px 0" }, runReplay), replayOut);
    page.append(card("Lookahead replay", replayBody, { note: describe("caseReplay") }));

    page.append(withRaw(h("div", {}), record));
    return page;
  },
};
