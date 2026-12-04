import { call, describe, writeConfig, readConfig } from "../api.js";
import {
  DASH,
  card,
  chip,
  copyButton,
  dash,
  emptyState,
  errorState,
  h,
  instant,
  int,
  loading,
  table,
  toast,
} from "../ui.js";
import { actionButton, field, pageHead, sampleToggle, toolbar, withRaw } from "./shared.js";

const SCOPES = ["record", "recall", "read", "admin"];

export default {
  title: "API keys",
  async render(ctx) {
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "API keys",
        calls: [describe("keys"), describe("keyCreate"), describe("keyRevoke"), describe("usage")],
        lede: "A key fixes the agent and the env every request runs as. The token is shown once, at creation, and never again.",
      }),
    );

    const limit = ctx.query.get("limit") || "";
    page.append(
      toolbar(
        h("span", { class: "muted small", text: "Scopes are enforced by the route: admin is required for approve, pause, promote, revoke and key writes." }),
        h("span", { class: "spacer" }),
        sampleToggle("The documented sample request: limit=3", () => ctx.navigate("#/keys?limit=3"), limit === "3"),
      ),
    );

    const createResult = h("div", {});
    const nameInput = h("input", { type: "text", name: "name", placeholder: "console key" });
    const agentInput = h("input", { type: "text", name: "agent_id", placeholder: "ag_..." });
    const envSelect = h("select", { name: "env" }, h("option", { value: "test", text: "test" }), h("option", { value: "live", text: "live" }));
    const scopeBoxes = SCOPES.map((scope) =>
      h(
        "label",
        { class: "check" },
        h("input", { type: "checkbox", name: "scope", value: scope, checked: scope !== "admin" }),
        scope,
      ),
    );

    const create = h("button", {
      class: "btn",
      text: "Create key",
      title: describe("keyCreate"),
      onClick: async (event) => {
        const name = nameInput.value.trim();
        const agentId = agentInput.value.trim();
        const scopes = [...page.querySelectorAll('input[name="scope"]:checked')].map((box) => box.value);
        if (!name || !agentId || !scopes.length) {
          toast("A key needs a name, an agent id and at least one scope.", "toast-warn");
          return;
        }
        event.currentTarget.disabled = true;
        try {
          const body = await call("keyCreate", { body: { name, agent_id: agentId, env: envSelect.value, scopes } });
          const token = body.token || "";
          createResult.replaceChildren(
            card(
              "Token, shown once",
              h(
                "div",
                {},
                h("p", { class: "muted small", text: "This is the only time the API returns the token. Copy it now; the list below shows the prefix only." }),
                h("pre", { class: "code token", text: token }),
                h(
                  "div",
                  { class: "card-actions" },
                  copyButton(token, "Copy token"),
                  h("button", {
                    class: "btn",
                    text: "Use in this console",
                    onClick: () => {
                      const config = readConfig();
                      const profiles = [...config.profiles, { label: `${body.name} · ${body.env}`, key: token, env: body.env, prefixLength: (body.prefix || "").length }];
                      writeConfig({ profiles, activeProfile: profiles.length - 1 });
                      toast("Key saved to this browser and set active.");
                      ctx.reloadConfig();
                    },
                  }),
                ),
              ),
              { note: `${body.id || "key"} · ${body.prefix || ""}…` },
            ),
          );
          toast(`Key ${body.name} created`);
        } catch (error) {
          toast(`Create failed: ${error.message}`, "toast-bad");
        } finally {
          event.currentTarget.disabled = false;
        }
      },
    });

    page.append(
      card(
        "Create a key",
        h(
          "div",
          {},
          h("div", { class: "filters" }, field("name", nameInput), field("agent_id", agentInput), field("env", envSelect)),
          h("div", { class: "filters checks" }, ...scopeBoxes),
          h("div", { class: "card-actions", style: "margin-top:10px" }, create),
          createResult,
        ),
        { note: describe("keyCreate") },
      ),
    );

    const keysBody = h("div", {}, loading("Keys"));
    page.append(card("Keys", keysBody, { note: describe("keys") }));

    let payload;
    try {
      payload = await call("keys", { query: ctx.sharedQuery({ limit: limit || undefined }) });
    } catch (error) {
      keysBody.replaceWith(errorState(error, () => ctx.refresh()));
      page.append(attribution());
      return page;
    }

    const rows = payload.items || [];
    keysBody.replaceWith(
      rows.length
        ? h(
            "div",
            {},
            table(
              [
                { label: "Name", render: (row) => h("span", { text: dash(row.name) }) },
                { label: "Prefix", render: (row) => h("span", { class: "mono small", text: dash(row.prefix) }) },
                { label: "Env", render: (row) => chip(dash(row.env), "chip-quiet") },
                { label: "Scopes", render: (row) => h("span", { class: "mono small", text: (row.scopes || []).join(", ") || DASH }) },
                { label: "Agent", render: (row) => h("span", { class: "mono small", text: dash(row.agent_id) }) },
                { label: "known_at", render: (row) => h("span", { class: "mono small", text: instant(row.known_at), title: "known_at" }) },
                {
                  label: "State",
                  render: (row) =>
                    row.revoked_at
                      ? chip(`revoked ${instant(row.revoked_at)}`, "chip-bad")
                      : chip("active", "chip-good"),
                },
                {
                  label: "",
                  render: (row) =>
                    row.revoked_at
                      ? h("span", { class: "muted small", text: "revoked" })
                      : actionButton(ctx, "Revoke", "keyRevoke", { key_id: row.id }, {
                          confirm: `Revoke ${row.name}? Requests with this token stop working at once.`,
                        }),
                },
              ],
              rows,
            ),
            withRaw(h("div", {}), payload),
          )
        : emptyState({
            called: `${describe("keys")} → items: []`,
            note: "This store holds no key, so nothing can authenticate. Create one above.",
            onReload: () => ctx.refresh(),
          }),
    );

    const usageBody = h("div", {}, loading("Usage"));
    page.append(card("Usage per day and key", usageBody, { note: describe("usage") }));
    call("usage", { query: ctx.sharedQuery() })
      .then((usage) => {
        const usageRows = usage.items || [];
        usageBody.replaceWith(
          usageRows.length
            ? table(
                [
                  { label: "Day", render: (row) => h("span", { class: "mono", text: dash(row.day) }) },
                  { label: "Key", render: (row) => h("span", { text: `${row.key_name || DASH}` }) },
                  { label: "Prefix", render: (row) => h("span", { class: "mono small", text: dash(row.prefix) }) },
                  { label: "Calls", class: "num", render: (row) => int(row.calls) },
                  { label: "Errors", class: "num", render: (row) => (row.errors ? chip(int(row.errors), "chip-bad") : "0") },
                ],
                usageRows,
              )
            : emptyState({ called: `${describe("usage")} → items: []`, note: "No request has been logged for this agent yet." }),
        );
      })
      .catch((error) => usageBody.replaceWith(errorState(error, () => ctx.refresh())));

    return page;
  },
};
