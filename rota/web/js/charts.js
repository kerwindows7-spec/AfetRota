// Charts built from plain elements: ranked bars, one split bar, and a table view.
import { badge, h, withTip } from "./util.js";

const asTable = new Set();      // charts the user switched to table view

/** A chart section with a title, explanation and a chart / table switch. */
export function chartBlock({ id, title, note, legend, graphic, table }) {
  const body = h("div");
  const toggle = table ? h("button", { type: "button", class: "link" }) : null;
  const paint = () => {
    const showTable = asTable.has(id);
    body.replaceChildren(...(showTable ? [table()] : [legend, graphic()].filter(Boolean)));
    if (toggle) toggle.textContent = showTable ? "Grafik" : "Tablo";
  };
  toggle?.addEventListener("click", () => {
    if (asTable.has(id)) asTable.delete(id); else asTable.add(id);
    paint();
  });
  paint();
  return h("section", { class: "chart", "data-chart": id },
    h("div", { class: "chart-head" }, h("h3", {}, title), toggle),
    note ? h("p", { class: "muted" }, note) : null, body);
}

export function legend(items) {
  return h("div", { class: "legend" }, items.map(([kind, text]) =>
    h("span", {}, h("i", { class: `swatch ${kind}` }), text)));
}

/**
 * Horizontal bars on one shared scale starting at zero.
 * rows: [{label, value, text, tip, mark?, rest?, series?, role?, onEnter?, onLeave?, onClick?}]
 * series colours the bar like the route type it belongs to.
 */
export function bars(rows) {
  const top = Math.max(...rows.map((r) => Math.max(r.value, r.mark || 0)), 1e-9);
  const percent = (v) => `${(100 * v) / top}%`;
  return h("ul", { class: "bars" }, rows.map((row) => {
    const button = h("button", {
      type: "button", class: "bar-row", onclick: row.onClick,
      "aria-label": `${row.label || row.tip}: ${row.text}`,
    },
    row.label ? h("span", { class: "bar-label" }, row.role ? badge(row.role) : null, row.label) : null,
    h("span", { class: "bar-line" },
      h("span", { class: "bar-track" },
        h("span", { class: `bar-fill ${row.rest ? "rest" : row.series || ""}`,
          style: `width:${percent(row.value)}${row.value > 0 ? "" : ";min-width:0"}` }),
        row.mark !== undefined && row.mark !== null
          ? h("span", { class: "bar-tick", style: `left:calc(${percent(row.mark)} - 1px)` }) : null),
      h("span", { class: "bar-value num" }, row.text)));
    withTip(button, row.tip, row.onEnter, row.onLeave);
    return h("li", {}, button);
  }));
}

/** One whole split into parts: [{value, tip, rest?}] */
export function splitBar(parts, description) {
  return h("div", { class: "split", role: "img", "aria-label": description },
    parts.filter((p) => p.value > 1e-6).map((p) => withTip(
      h("div", { class: p.rest ? "rest" : "", style: `flex:${p.value} 1 0` }), p.tip)));
}

/** columns: [[title, isNumber]], rows: arrays of cell text */
export function dataTable(columns, rows) {
  return h("table", { class: "data" },
    h("thead", {}, h("tr", {}, columns.map(([title, num]) =>
      h("th", { class: num ? "num" : "", scope: "col" }, title)))),
    h("tbody", {}, rows.map((cells) => h("tr", {}, cells.map((cell, i) =>
      h("td", { class: columns[i][1] ? "num" : "" }, String(cell)))))));
}
