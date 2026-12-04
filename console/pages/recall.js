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
  num,
  statusTone,
  table,
  toast,
} from "../ui.js";
import { field, grid, pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

const SAMPLE_FACTS = {
  price_usd: 0.0205,
  return_1h_pct: 1.44,
  return_24h_pct: 5.48,
  return_7d_pct: -1.05,
  market_cap_usd: 20545311.98,
  volume_usd: 4444450.72,
  history_points_7d: 169,
  execution: "paper",
};

function localToInstant(value) {
  if (!value) return "";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toISOString();
}

export default {
  title: "Recall",
  async render(ctx) {
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Recall",
        calls: [describe("recall")],
        lede: "A read-only recall: post a snapshot and the as_of it is seen at, and the API answers with the memory it would have retrieved at that instant. Nothing is written.",
      }),
    );

    const seenAt = h("input", { type: "datetime-local", name: "seen_at" });
    const asOf = h("input", { type: "datetime-local", name: "as_of" });
    const subject = h("select", { name: "subject_id" }, h("option", { value: "", text: "no subject" }));
    for (const row of ctx.state.subjects || []) {
      subject.append(h("option", { value: row.id, text: row.external_id || row.id }));
    }
    const facts = h("textarea", { name: "facts", rows: 12, spellcheck: "false" });
    facts.value = JSON.stringify(SAMPLE_FACTS, null, 1);

    const setSample = (checked) => {
      if (!checked) return;
      facts.value = JSON.stringify(SAMPLE_FACTS, null, 1);
      seenAt.value = "";
      asOf.value = "";
      subject.value = "";
      toast("Sample snapshot loaded. Set a seen_at before running it.");
    };

    page.append(
      toolbar(
        h("span", { class: "muted small", text: "The route takes snapshot.seen_at and snapshot.facts; as_of defaults to now when left empty." }),
        h("span", { class: "spacer" }),
        sampleToggle("Load the documented sample snapshot", setSample),
      ),
    );

    const result = h("div", {});
    const run = h("button", {
      class: "btn",
      text: "Run recall",
      title: describe("recall"),
      onClick: async (event) => {
        let parsedFacts;
        try {
          parsedFacts = JSON.parse(facts.value || "{}");
        } catch (error) {
          toast(`facts is not valid JSON: ${error.message}`, "toast-bad");
          return;
        }
        const seen = localToInstant(seenAt.value);
        if (!seen) {
          toast("A recall needs a seen_at, the instant the snapshot was taken.", "toast-warn");
          return;
        }
        event.currentTarget.disabled = true;
        result.replaceChildren(loading("Recall"));
        const body = { snapshot: { seen_at: seen, facts: parsedFacts } };
        const cutoff = localToInstant(asOf.value);
        if (cutoff) body.as_of = cutoff;
        if (subject.value) body.subject_id = subject.value;
        try {
          const answer = await call("recall", { body });
          result.replaceChildren(recallAnswer(answer));
        } catch (error) {
          result.replaceChildren(errorState(error, () => result.replaceChildren()));
          toast(`Recall failed: ${error.message}`, "toast-bad");
        } finally {
          event.currentTarget.disabled = false;
        }
      },
    });

    page.append(
      card(
        "Snapshot",
        h(
          "div",
          {},
          h("div", { class: "filters" }, field("seen_at", seenAt), field("as_of", asOf), field("subject_id", subject)),
          h("label", { class: "block" }, "facts", facts),
          h("div", { class: "card-actions", style: "margin-top:10px" }, run),
        ),
        { note: describe("recall") },
      ),
      result,
          );
    return page;
  },
};

function recallAnswer(answer) {
  const block = h("div", {});
  block.append(
    card(
      "Answer",
      h(
        "div",
        {},
        h(
          "p",
          { class: "headline" },
          chip(dash(answer.decision_hint), answer.decision_hint === "proceed" ? "chip-good" : "chip-warn"),
          ` size_multiplier ${answer.size_multiplier === null || answer.size_multiplier === undefined ? DASH : num(answer.size_multiplier, 4)}`,
        ),
        grid([
          kv([
            ["trace_id", h("span", { class: "mono small", text: dash(answer.trace_id) })],
            ["as_of", instant(answer.as_of), "the cutoff this recall ran at"],
            ["max_known_at", instant(answer.max_known_at), "newest known_at retrieved"],
            ["degraded", answer.degraded ? chip("true", "chip-warn") : "false"],
          ]),
          factsTable({
            rules: int((answer.rules || []).length),
            playbooks: int((answer.playbooks || []).length),
            similar_cases: int((answer.similar_cases || []).length),
            retrieved: int((answer.retrieved || []).length),
          }),
        ]),
      ),
      { note: "this recall wrote nothing" },
    ),
  );

  block.append(
    card(
      "Retrieved",
      (answer.retrieved || []).length
        ? table(
            [
              { label: "Type", render: (row) => chip(dash(row.type), "chip-quiet") },
              { label: "Id", render: (row) => h("span", { class: "mono small", text: dash(row.id) }) },
              { label: "known_at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at), title: "known_at" }) },
              {
                label: "Matched",
                render: (row) =>
                  row.matched === true ? chip("matched", "chip-good") : row.matched === false ? chip("not matched", "chip-quiet") : DASH,
              },
              { label: "Score", class: "num", render: (row) => num(row.score, 4) },
            ],
            answer.retrieved,
          )
        : emptyState({ called: `${describe("recall")} → retrieved: []`, note: "At this as_of the store held nothing to retrieve for this snapshot." }),
    ),
  );

  const hits = [
    ["Rules", answer.rules || []],
    ["Playbooks", answer.playbooks || []],
    ["Similar cases", answer.similar_cases || []],
  ];
  for (const [title, rows] of hits) {
    block.append(
      card(
        title,
        rows.length
          ? table(
              [
                {
                  label: "Id",
                  render: (row) => h("span", { class: "mono small", text: dash(row.rule_id || row.id || row.case_id) }),
                },
                { label: "Status", render: (row) => (row.status ? chip(dash(row.status), statusTone(row.status)) : DASH) },
                { label: "Known at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at) }) },
                { label: "Detail", render: (row) => h("span", { class: "small", text: dash(row.text || row.reason || row.handle) }) },
              ],
              rows,
            )
          : emptyState({ called: `${describe("recall")} → ${title.toLowerCase()}: []`, note: "Nothing of this kind was retrieved." }),
      ),
    );
  }

  block.append(withRaw(h("div", {}), answer));
  return block;
}
