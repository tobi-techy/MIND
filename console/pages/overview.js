import { call, describe } from "../api.js";
import {
  DASH,
  card,
  dash,
  h,
  instant,
  int,
  kv,
  metrics,
  money,
  num,
  outcomeTone,
  pct,
  table,
  chip,
  emptyState,
  loading,
} from "../ui.js";
import { field, grid, pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

const WINDOWS = ["24h", "7d", "30d"];

function slot(title, note) {
  const body = loading("GET /overview aggregates the whole store, so it can take a minute or two");
  const node = card(title, body, { note });
  return {
    node,
    fill(content) {
      body.replaceWith(content);
    },
  };
}

function listBlock(values, { called, onReload }) {
  if (!values || !values.length) {
    return emptyState({ called, note: "Nothing waiting here at this as_of.", onReload });
  }
  return h("ul", { class: "list" }, ...values.map((value) => h("li", { text: String(value) })));
}

export default {
  title: "Overview",
  async render(ctx) {
    const requested = ctx.query.get("window") || "7d";
    const page = h("div", {});
    const reload = () => ctx.refresh();

    page.append(
      ...pageHead({
        title: "Overview",
        calls: [describe("overview"), describe("cases"), describe("rules"), describe("evalsLatest")],
        lede: "The period is the window this response answered for. Every figure below is a field of that response.",
      }),
    );

    const windowSelect = h(
      "select",
      {},
      ...WINDOWS.map((value) => h("option", { value, text: value, selected: value === requested })),
    );
    windowSelect.addEventListener("change", () => ctx.navigate(`#/overview?window=${windowSelect.value}`));

    const periodNote = h("span", { class: "muted", text: `asked for ${requested}` });

    page.append(
      toolbar(
        field("Period", windowSelect),
        h("button", { class: "btn-slim", text: "Reload", onClick: reload }),
        periodNote,
        h("span", { class: "spacer" }),
        sampleToggle(
          "Ask for the documented sample period, window=24h",
          () => ctx.navigate("#/overview?window=24h"),
          requested === "24h",
        ),
      ),
    );

    const kpis = slot("Key numbers", "value · previous · delta, as returned");
    const period = slot("Period and as-of", "from this response");
    const memoryHealth = slot("Memory health", "rules, replay and check-back backlog");
    const dailySaved = slot("Daily saved", "daily_saved, one row per day the response carries");
    const needsReview = slot("Needs review", "disputed outcomes, failed check-backs, proposed versions");
    const evalCard = slot("Latest eval", "the newest summary /evals/latest can see");
    const inputs = slot("Needs input", "needs_input as the response words it");
    const changes = slot("Changes", "changes as the response words them");
    const recent = slot("Recent decisions", "recent_decisions from this response");

    page.append(
      kpis.node,
      h("div", { class: "grid cols-2", style: "margin-top:14px" }, period.node, memoryHealth.node),
      h("div", { class: "grid cols-2", style: "margin-top:14px" }, needsReview.node, evalCard.node),
      h("div", { class: "grid cols-2", style: "margin-top:14px" }, dailySaved.node, recent.node),
      h("div", { class: "grid cols-2", style: "margin-top:14px" }, inputs.node, changes.node),
    );

    const overviewPromise = call("overview", { query: ctx.sharedQuery({ window: requested }) });
    const reviewPromise = call("cases", { query: ctx.sharedQuery({ needs_review: "true", limit: 5 }, { subject: true }) });
    const proposedPromise = call("rules", { query: ctx.sharedQuery({ status: "proposed", limit: 5 }) });
    const evalPromise = call("evalsLatest", { query: ctx.sharedQuery() });

    const evalBody = await evalPromise.catch((error) => ({ __error: error }));
    if (evalBody && evalBody.__error) {
      evalCard.fill(
        emptyState({
          called: `${describe("evalsLatest")} → ${evalBody.__error.status || "error"}`,
          note: evalBody.__error.message,
          onReload: reload,
        }),
      );
    } else {
      evalCard.fill(evalSummary(evalBody));
    }

    for (const [promise, target, build] of [
      [reviewPromise, needsReview, (body) => reviewBody(body, reload)],
      [proposedPromise, needsReview, null],
    ]) {
      promise
        .then((body) => {
          if (target === needsReview && build) target.fill(build(body));
        })
        .catch(() => {});
    }

    const overviewBody = await overviewPromise;
    if (!ctx.isCurrent()) return page;

    periodNote.textContent = `response window ${overviewBody.window || DASH}`;
    windowSelect.value = overviewBody.window || requested;

    kpis.fill(
      metrics([
        metricRow("Trades taken", overviewBody.metrics?.trades_taken, int),
        metricRow("Trades skipped", overviewBody.metrics?.trades_skipped, int),
        metricRow("Win rate", overviewBody.metrics?.win_rate, (value) => pct(value, 1)),
        metricRow("Losses avoided", overviewBody.metrics?.losses_avoided_usd, (value) => money(value)),
      ]),
    );

    period.fill(
      withRaw(
        kv([
          ["as_of", instant(overviewBody.as_of), "the instant this response was computed at"],
          ["window", dash(overviewBody.window), "the period the API answered for"],
          ["requested", requested],
          ["daily_saved rows", int((overviewBody.daily_saved || []).length)],
          ["recent_decisions", int((overviewBody.recent_decisions || []).length)],
        ]),
        overviewBody,
      ),
    );

    const health = overviewBody.memory_health || {};
    memoryHealth.fill(
      kv([
        ["rules_active", int(health.rules_active)],
        ["rules_waiting", int(health.rules_waiting)],
        ["last_rule_learned", instant(health.last_rule_learned), "the store's own instant, not a formatted date"],
        [
          "replay",
          health.replay ? `${int(health.replay.passed)} / ${int(health.replay.total)} passed` : DASH,
        ],
        ["late_checkbacks", int(health.late_checkbacks)],
        ["deferred_checkbacks", int(health.deferred_checkbacks)],
      ]),
    );

    dailySaved.fill(
      table(
        [
          { label: "Day", field: "day", render: (row) => h("span", { class: "mono", text: dash(row.day) }) },
          { label: "Saved", class: "num", render: (row) => money(row.saved_usd) },
        ],
        overviewBody.daily_saved || [],
        {
          empty: emptyState({
            called: `${describe("overview")} → daily_saved: []`,
            note: "The response carried no saved-per-day rows for this window.",
          }),
        },
      ),
    );

    inputs.fill(listBlock(overviewBody.needs_input, { called: `${describe("overview")} → needs_input: []`, onReload: reload }));
    changes.fill(listBlock(overviewBody.changes, { called: `${describe("overview")} → changes: []`, onReload: reload }));

    recent.fill(
      table(
        [
          {
            label: "Symbol",
            render: (row) => h("a", { class: "mono link", href: `#/cases/${encodeURIComponent(row.id)}`, text: row.instrument?.symbol || row.instrument?.mint || row.id }),
          },
          { label: "Action", field: "action", render: (row) => chip(row.action || DASH) },
          { label: "Decided", render: (row) => h("span", { class: "mono", text: instant(row.decided_at), title: "decided_at" }) },
          {
            label: "Outcome",
            render: (row) =>
              chip(row.outcome?.label || row.outcome?.status || "unsettled", outcomeTone(row.outcome?.label, row.outcome?.status)),
          },
          { label: "PnL", class: "num", render: (row) => money(row.outcome?.pnl_usd) },
        ],
        overviewBody.recent_decisions || [],
        {
          empty: emptyState({
            called: `${describe("overview")} → recent_decisions: []`,
            note: "No decisions in this window.",
            onReload: reload,
          }),
        },
      ),
    );

    return page;
  },
};

function metricRow(label, metric, format) {
  if (!metric) return { label, value: DASH, note: "not in this response" };
  const delta = metric.delta;
  const deltaText =
    typeof delta === "number" ? `${delta > 0 ? "+" : ""}${format === int ? int(delta) : format(delta).replace("$", "")}` : DASH;
  return {
    label,
    value: format(metric.value),
    note: `previous ${format(metric.previous)} · delta ${deltaText}`,
  };
}

function reviewBody(casesBody, reload) {
  const rows = casesBody.items || [];
  const block = h("div", {});
  block.append(
    h("p", { class: "card-note", text: `${describe("cases")}?needs_review=true → ${rows.length} returned` }),
  );
  if (!rows.length) {
    block.append(
      emptyState({
        called: `${describe("cases")}?needs_review=true → items: []`,
        note: "No case is waiting on a reviewer at this as_of.",
        onReload: reload,
      }),
    );
  } else {
    block.append(
      table(
        [
          {
            label: "Case",
            render: (row) => h("a", { class: "mono link", href: `#/cases/${encodeURIComponent(row.id)}`, text: row.instrument?.symbol || row.id }),
          },
          { label: "Action", render: (row) => chip(row.action || DASH) },
          { label: "Decided", render: (row) => h("span", { class: "mono", text: instant(row.decided_at) }) },
          {
            label: "Outcome",
            render: (row) =>
              chip(
                row.outcome?.disputed ? "disputed" : row.outcome?.label || row.outcome?.status || "unsettled",
                row.outcome?.disputed ? "chip-warn" : outcomeTone(row.outcome?.label, row.outcome?.status),
              ),
          },
        ],
        rows,
      ),
    );
  }
  return block;
}

function evalSummary(body) {
  const arms = body.arms || [];
  const block = h("div", {});
  if (!body || !body.id) {
    block.append(
      emptyState({ called: `${describe("evalsLatest")} → empty`, note: "The response held no eval summary." }),
    );
    return block;
  }
  block.append(
    kv([
      ["dataset", dash(body.dataset)],
      ["mode", dash(body.mode)],
      ["known_at", instant(body.known_at)],
      ["arms", int(arms.length)],
      ["disagreements", int((body.disagreements || []).length)],
    ]),
  );
  if (arms.length) {
    const metricNames = [...new Set(arms.flatMap((arm) => Object.keys(arm.metrics || {})))];
    block.append(
      table(
        [
          { label: "Arm", render: (arm) => h("span", { class: "mono", text: dash(arm.name) }) },
          ...metricNames.map((name) => ({
            label: name,
            class: "num",
            render: (arm) => {
              const value = (arm.metrics || {})[name];
              return typeof value === "number" ? num(value, 2) : DASH;
            },
          })),
        ],
        arms,
      ),
    );
  }
  const holdout = body.holdout || {};
  const holdoutKeys = Object.keys(holdout);
  block.append(
    h(
      "p",
      { class: "card-note" },
      holdoutKeys.length ? `holdout: ${holdoutKeys.map((key) => `${key}=${JSON.stringify(holdout[key])}`).join(" · ")}` : "The summary carried no holdout block.",
    ),
  );
  block.append(withRaw(h("div", {}), body));
  return block;
}
