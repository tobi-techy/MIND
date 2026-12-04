import { call, describe, readConfig, writeConfig } from "../api.js";
import {
  DASH,
  card,
  chip,
  dash,
  emptyState,
  h,
  kv,
  table,
  toast,
} from "../ui.js";
import { field, pageHead, sampleToggle, toolbar } from "./shared.js";

const SAMPLE_BASE = "http://127.0.0.1:8000";

export default {
  title: "Settings",
  async render(ctx) {
    const config = readConfig();
    const page = h("div", {});
    page.append(
      ...pageHead({
        title: "Settings",
        calls: [],
        lede: "Everything here lives in this browser's localStorage under prior.console.v1. No key is sent anywhere except the base URL below.",
      }),
    );

    const baseInput = h("input", { type: "text", name: "baseUrl", value: config.baseUrl, placeholder: SAMPLE_BASE });
    const saveBase = h("button", {
      class: "btn",
      text: "Save base URL",
      onClick: () => {
        const value = baseInput.value.trim();
        if (!/^https?:\/\//.test(value)) {
          toast("The base URL must start with http:// or https://", "toast-warn");
          return;
        }
        writeConfig({ baseUrl: value.replace(/\/+$/, "") });
        toast("Base URL saved.");
        ctx.reloadConfig();
      },
    });
    const probe = h("button", {
      class: "btn btn-quiet",
      text: "Check health",
      title: describe("health"),
      onClick: async (event) => {
        event.currentTarget.disabled = true;
        try {
          const body = await call("health");
          toast(`Health ok: ${body.status} v${body.version} at ${body.as_of}`);
        } catch (error) {
          toast(`Health failed: ${error.message}`, "toast-bad");
        } finally {
          event.currentTarget.disabled = false;
        }
      },
    });

    page.append(
      toolbar(
        h("span", { class: "spacer" }),
        sampleToggle(`Use the documented sample base URL, ${SAMPLE_BASE}`, (checked) => {
          if (checked) baseInput.value = SAMPLE_BASE;
        }),
      ),
      card(
        "API",
        h(
          "div",
          {},
          h("div", { class: "filters" }, field("baseUrl", baseInput)),
          h("div", { class: "card-actions", style: "margin-top:10px" }, saveBase, probe),
          h(
            "p",
            { class: "muted small" },
            "The API answers CORS for ",
            h("code", { text: "http://localhost:3000" }),
            " by default, which is what ",
            h("code", { text: "python -m http.server 3000 -d console" }),
            " serves this console on. A different origin needs PRIOR_CONSOLE_ORIGIN on the API.",
          ),
        ),
        { note: describe("health") },
      ),
    );

    const label = h("input", { type: "text", name: "label", placeholder: "console key · test" });
    const keyInput = h("input", { type: "password", name: "key", placeholder: "pr_test_..." });
    const envInput = h("input", { type: "text", name: "env", placeholder: "test" });

    const add = h("button", {
      class: "btn",
      text: "Save key",
      onClick: () => {
        const key = keyInput.value.trim();
        if (!key) {
          toast("Paste a key from the API keys page.", "toast-warn");
          return;
        }
        const profiles = [
          ...config.profiles,
          { label: label.value.trim() || `key ${config.profiles.length + 1}`, key, env: envInput.value.trim() || null },
        ];
        writeConfig({ profiles, activeProfile: profiles.length - 1 });
        toast("Key saved to this browser and set active.");
        ctx.reloadConfig();
      },
    });

    page.append(
      card(
        "Keys in this browser",
        h(
          "div",
          {},
          config.profiles.length
            ? table(
                [
                  {
                    label: "Label",
                    render: (row) =>
                      h(
                        "span",
                        {},
                        row.label || "(no label)",
                        config.activeProfile === row.index ? chip("active", "chip-good") : null,
                      ),
                  },
                  { label: "Env", render: (row) => (row.env ? chip(row.env, "chip-quiet") : DASH) },
                  { label: "Prefix", render: (row) => h("span", { class: "mono small", text: `${String(row.key).slice(0, 16)}…` }) },
                  {
                    label: "",
                    render: (row) =>
                      h(
                        "div",
                        { class: "card-actions" },
                        h("button", {
                          class: "btn btn-slim",
                          text: "Use",
                          disabled: config.activeProfile === row.index,
                          onClick: () => {
                            writeConfig({ activeProfile: row.index });
                            ctx.reloadConfig();
                          },
                        }),
                        h("button", {
                          class: "btn btn-slim btn-quiet",
                          text: "Forget",
                          onClick: () => {
                            const profiles = config.profiles.filter((_, index) => index !== row.index);
                            const active = Math.min(config.activeProfile, Math.max(0, profiles.length - 1));
                            writeConfig({ profiles, activeProfile: active });
                            toast("Key removed from this browser.");
                            ctx.reloadConfig();
                          },
                        }),
                      ),
                  },
                ],
                config.profiles.map((row, index) => ({ ...row, index })),
              )
            : emptyState({
                called: "localStorage prior.console.v1 → profiles: []",
                note: "No key is saved, so every request runs unauthenticated and the API answers 401. Create one on the API keys page.",
                extra: [h("a", { class: "btn", href: "#/keys", text: "Go to API keys" })],
              }),
          h("div", { class: "filters", style: "margin-top:14px" }, field("label", label), field("key", keyInput), field("env", envInput)),
          h("div", { class: "card-actions", style: "margin-top:10px" }, add),
        ),
        { note: "stored in this browser only" },
      ),
    );

    const activeRow = ctx.state.keyRow;
    page.append(
      card(
        "Active key as the API reports it",
        activeRow
          ? kv([
              ["name", dash(activeRow.name)],
              ["prefix", h("span", { class: "mono small", text: dash(activeRow.prefix) })],
              ["env", chip(dash(activeRow.env), "chip-quiet")],
              ["agent", h("span", { class: "mono small", text: dash(activeRow.agent_id) })],
              ["scopes", h("span", { class: "mono small", text: (activeRow.scopes || []).join(", ") || DASH })],
              ["state", activeRow.revoked_at ? chip("revoked", "chip-bad") : chip("active", "chip-good")],
              ["known_at", dash(activeRow.known_at)],
            ])
          : emptyState({
              called: `${describe("keys")} → no matching row`,
              note: "The API has not reported a key matching this browser's token, which is expected before one is saved or when the API is unreachable.",
            }),
        { note: describe("keys") },
      ),
    );

    page.append(
      card(
        "How this console runs",
        h(
          "ul",
          { class: "list" },
          h("li", { text: "Static files only: ES modules, no framework, no build step." }),
          h("li", { text: "Every request goes through console/api.js, which holds the only route table in the console." }),
          h("li", { text: "Serve it with python -m http.server 3000 -d console so the API's default CORS origin matches." }),
          h("li", { text: "The agent switcher and env chip reflect the saved key, because the API binds agent and env to the key itself." }),
          h("li", { text: "Token logos are a first-letter avatar with the mint in a tooltip: resolving mint to a logo needs a CoinGecko key the browser does not hold." }),
          h("li", { text: "The route parity test holds api.js's table against the app's own route list, so the console cannot call a path that does not exist." }),
        ),
      ),
    );
    return page;
  },
};
