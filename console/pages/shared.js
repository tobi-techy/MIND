// Pieces every screen shares: the head, the toolbar, and the sample switch.

import { call, describe } from "../api.js";
import { h, rawPayload, toast } from "../ui.js";

export function pageHead({ title, calls = [], lede = null }) {
  return [
    h(
      "div",
      { class: "page-head" },
      h("h1", { text: title }),
      calls.length ? h("span", { class: "calls", text: calls.join(" · ") }) : null,
    ),
    lede ? h("p", { class: "page-lede", text: lede }) : null,
  ];
}

export function toolbar(...children) {
  return h("div", { class: "toolbar" }, ...children.flat(Infinity));
}

export function field(label, control) {
  return h("label", {}, label, control);
}

export function sampleToggle(description, onChange, checked = false) {
  const box = h("input", { type: "checkbox", checked });
  box.addEventListener("change", () => onChange(box.checked));
  return h(
    "label",
    { class: "sample", title: description },
    box,
    "Sample",
  );
}

export function withRaw(node, data) {
  if (data === null || data === undefined) return node;
  return h("div", {}, node, rawPayload(data));
}

export function section(title, body, options = {}) {
  const { card } = options;
  return card || body;
}

export function loadingNote(text = "Loading") {
  return h("div", { class: "state state-loading" }, h("span", { class: "dot dot-live" }), `${text}…`);
}

export function actionButton(ctx, label, name, values, { confirm = null, disabledReason = null, className = "btn btn-slim" } = {}) {
  if (disabledReason) {
    return h("button", { class: className, text: label, disabled: true, title: disabledReason });
  }
  return h("button", {
    class: className,
    text: label,
    title: describe(name),
    onClick: async (event) => {
      if (confirm && !window.confirm(confirm)) return;
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const body = await call(name, { values });
        toast(`${label}: ${describe(name)} → ${body?.id || body?.status || "ok"}`);
        ctx.refresh();
      } catch (error) {
        toast(`${label} failed: ${error.message}`, "toast-bad");
        button.disabled = false;
      }
    },
  });
}

export function adminReason(ctx, scopes = null) {
  const row = scopes || ctx.state.keyRow;
  if (!row) return "the key row for this profile has not loaded yet";
  const held = row.scopes || [];
  if (!held.includes("admin")) return `this key holds ${held.join(", ") || "no scopes"}, not admin`;
  return null;
}

export function grid(children, columns = 2) {
  return h("div", { class: `grid cols-${columns}` }, ...children.flat(Infinity));
}
