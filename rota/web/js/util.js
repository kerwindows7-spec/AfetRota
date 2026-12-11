// Small helpers shared by the whole interface. Data is only ever inserted as text.

export const ROLES = [
  { key: "standard", letter: "S", name: "Standart" },
  { key: "primary", letter: "B", name: "Birincil" },
  { key: "secondary", letter: "İ", name: "İkincil" },
  { key: "tertiary", letter: "Ü", name: "Üçüncül" },
  { key: "banned", letter: "Y", name: "Yasaklı" },
];
export const roleInfo = Object.fromEntries(ROLES.map((r) => [r.key, r]));

/** The role a point gets on the next click: none, then each role in turn, then none. */
export function nextRole(role) {
  const at = ROLES.findIndex((r) => r.key === role);
  return ROLES[at + 1]?.key;
}

export const METRICS = [
  { key: "shortest", name: "En kısa yol" },
  { key: "fastest", name: "En hızlı yol" },
];
export const metricName = Object.fromEntries(METRICS.map((m) => [m.key, m.name]));

export const LAYERS = [
  { key: "fire", name: "Orman yangını", short: "Yangın" },
  { key: "quake", name: "Deprem", short: "Deprem" },
  { key: "flood", name: "Taşkın", short: "Taşkın" },
];
export const layerInfo = Object.fromEntries(LAYERS.map((l) => [l.key, l]));

export const ZONE_NAMES = { block: "Kapatma", slow: "Yoğunluk" };
export const MIN_RADIUS = 20, MAX_RADIUS = 3000;

// Map data from Python (rota/app/roads.py) uses these units.
export const SCALE = 2 ** 22;       // integer units per zoom-0 pixel
export const CELL = 0.02;           // drawing cell size in zoom-0 pixels
export const UNIT = 1000;           // keeps path numbers large enough for the canvas

export function h(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "style") node.style.cssText = value;
    else if (key in node && typeof value !== "string") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export const $ = (selector) => document.querySelector(selector);

export function number(value, digits = 1) {
  return Number(value).toLocaleString("tr-TR", {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  });
}
export const km = (value, digits = 1) => `${number(value, digits)} km`;

export function duration(minutes) {
  if (minutes === null || minutes === undefined) return "–";
  const total = Math.round(minutes);
  if (total < 1) return "1 dk’dan az";
  return total >= 60 ? `${Math.floor(total / 60)} sa ${total % 60} dk` : `${total} dk`;
}

/** Small per-viewer preferences; the program works without them. */
export function remember(key, value) {
  try { localStorage.setItem(`afetrota.${key}`, JSON.stringify(value)); } catch { /* optional */ }
}
export function recall(key, fallback) {
  try {
    const text = localStorage.getItem(`afetrota.${key}`);
    return text === null ? fallback : JSON.parse(text);
  } catch {
    return fallback;
  }
}

export function badge(role) {
  return h("span", { class: "badge", "data-role": role || null, "aria-hidden": "true" },
    role ? roleInfo[role].letter : "");
}

// ---- tooltip -------------------------------------------------------------
const tip = () => $("#tooltip");

export function showTip(text, x, y) {
  const box = tip();
  box.textContent = text;
  box.hidden = false;
  const width = box.offsetWidth, height = box.offsetHeight;
  box.style.left = `${Math.max(6, Math.min(x + 14, window.innerWidth - width - 6))}px`;
  box.style.top = `${y + 16 + height > window.innerHeight ? y - height - 10 : y + 16}px`;
}
export function hideTip() { tip().hidden = true; }

/** Show a tooltip on pointer hover and keyboard focus. */
export function withTip(node, text, onEnter, onLeave) {
  node.addEventListener("pointermove", (e) => showTip(text, e.clientX, e.clientY));
  node.addEventListener("pointerenter", () => onEnter?.());
  node.addEventListener("pointerleave", () => { hideTip(); onLeave?.(); });
  node.addEventListener("focus", () => {
    const box = node.getBoundingClientRect();
    showTip(text, box.left, box.bottom);
    onEnter?.();
  });
  node.addEventListener("blur", () => { hideTip(); onLeave?.(); });
  return node;
}

// ---- messages and dialogs --------------------------------------------------
export function toast(message, kind = "ok") {
  const node = h("div", { class: `toast ${kind}`, role: kind === "error" ? "alert" : "status" },
    message);
  $("#toasts").append(node);
  setTimeout(() => node.remove(), kind === "error" ? 12000 : 5000);
  node.addEventListener("click", () => node.remove());
}

function ask(title, body, confirmLabel, input) {
  const dialog = $("#dialog");
  const form = dialog.querySelector("form");
  return new Promise((resolve) => {
    form.replaceChildren(...[
      h("h2", {}, title), body ? h("p", {}, body) : null, input,
      h("div", { class: "row" },
        h("button", { type: "button", onclick: () => dialog.close("") }, "Vazgeç"),
        h("button", { value: "ok", class: "primary" }, confirmLabel))].filter(Boolean));
    dialog.returnValue = "";
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
    dialog.showModal();
    input?.select();
  });
}

export const confirmDialog = (title, body, confirmLabel) => ask(title, body, confirmLabel);

export async function promptDialog(title, value, confirmLabel) {
  const input = h("input", { type: "text", required: true, maxlength: "80", "aria-label": title });
  input.value = value;
  return (await ask(title, "", confirmLabel, input)) ? input.value.trim() : "";
}
