// Left panel, "Engeller": road blocks and traffic reports drawn as disks on the map.
import { h, MAX_RADIUS, MIN_RADIUS, number, ZONE_NAMES } from "./util.js";

const MAX_ZONES = 200;          // MAX_ZONES in rota/config.py
const FACTORS = [[1.5, "Hafif (1,5 kat süre)"], [2, "Yavaş (2 kat)"], [3, "Çok yavaş (3 kat)"],
  [6, "Durma noktasında (6 kat)"]];

// The slider is logarithmic: fine steps for small disks, coarse for large ones.
const toSlider = (metres) => Math.round((1000 * Math.log(metres / MIN_RADIUS)) / Math.log(MAX_RADIUS / MIN_RADIUS));
function toMetres(position) {
  const raw = MIN_RADIUS * (MAX_RADIUS / MIN_RADIUS) ** (position / 1000);
  const step = raw < 200 ? 5 : raw < 1000 ? 25 : 100;
  return Math.round(raw / step) * step;
}

export class ZonesPanel {
  constructor(analysis) {
    this.a = analysis;
    this.mode = null;               // "block" | "slow" while placing
    this.selected = -1;
    this.radius = 150;
    this.factor = 3;
  }

  reset() {
    this.mode = null;
    this.selected = -1;
  }

  get zones() { return this.a.scenario.zones; }

  radiusControl(id, value, onInput, onChange) {
    const output = h("output", { class: "num" }, `${number(value, 0)} m`);
    const slider = h("input", { type: "range", id, min: "0", max: "1000", step: "1",
      "aria-label": "Yarıçap" });
    slider.value = String(toSlider(value));
    slider.addEventListener("input", () => {
      const metres = toMetres(Number(slider.value));
      output.textContent = `${number(metres, 0)} m`;
      onInput(metres);
    });
    slider.addEventListener("change", () => onChange?.(toMetres(Number(slider.value))));
    return h("div", { class: "radius" }, h("span", { class: "muted" }, "Yarıçap"), slider, output);
  }

  factorControl(value, onChange) {
    const select = h("select", { class: "full", "aria-label": "Yavaşlama düzeyi" },
      FACTORS.map(([f, label]) => h("option", { value: String(f) }, label)));
    if (!FACTORS.some(([f]) => f === value)) {
      select.append(h("option", { value: String(value) }, `${number(value)} kat süre`));
    }
    select.value = String(value);
    select.addEventListener("change", () => onChange(Number(select.value)));
    return select;
  }

  render(body) {
    this.body = body;
    const add = (kind, label) => h("button", {
      type: "button", class: "mode", "data-add": kind, "aria-pressed": String(this.mode === kind),
      onclick: () => this.setMode(this.mode === kind ? null : kind),
    }, h("i", { class: `zone-key ${kind}` }), label);
    const placing = this.mode ? h("div", { class: "placing" },
      this.radiusControl("new-radius", this.radius, (m) => { this.radius = m; }),
      this.mode === "slow" ? this.factorControl(this.factor, (f) => { this.factor = f; }) : null,
      h("p", { class: "muted" }, "Haritaya tıklayarak yerleştirin. Bitirmek için Esc tuşu veya düğmeye tekrar basın.")) : null;
    const items = this.zones.map((zone, index) => this.item(zone, index));
    body.replaceChildren(...[
      h("div", { class: "block" },
        h("p", { class: "muted" }, "Yıkılan bina, kapalı yol veya sahadan gelen yoğunluk bilgisi için haritaya daire ekleyin. Merkezinden sürükleyerek taşıyabilirsiniz."),
        h("div", { class: "row modes-row" }, add("block", "Yol kapatma ekle"), add("slow", "Yoğunluk ekle")),
        placing),
      items.length ? h("ul", { class: "zones" }, items)
        : h("div", { class: "empty" }, "Haritada engel yok."),
      items.length ? h("div", { class: "block" }, h("button", { type: "button", class: "danger", id: "clear-zones",
        onclick: () => this.clear() }, "Tüm engelleri sil")) : null,
    ].filter(Boolean));
  }

  item(zone, index) {
    const live = (key, value) => { zone[key] = value; this.a.drawMap(); };
    return h("li", { class: index === this.selected ? "selected" : "", "data-zone": String(index) },
      h("div", { class: "row between" },
        h("button", { type: "button", class: "name", title: "Haritada göster",
          onclick: () => { this.select(index); this.a.app.map.focus(zone.lat, zone.lon); } },
        h("i", { class: `zone-key ${zone.kind}` }), zone.name || `${ZONE_NAMES[zone.kind]} ${index + 1}`),
        h("button", { type: "button", class: "link danger", "aria-label": `${zone.name} sil`,
          onclick: () => this.remove(index) }, "Sil")),
      this.radiusControl(`radius-${index}`, zone.radius_m, (m) => live("radius_m", m),
        () => this.a.scenarioChanged()),
      zone.kind === "slow" ? this.factorControl(zone.factor,
        (f) => { zone.factor = f; this.a.scenarioChanged(); }) : null);
  }

  refresh() {
    if (this.body?.isConnected && this.a.leftTab === "zones") this.render(this.body);
  }

  setMode(mode) {
    this.mode = mode;
    this.a.modeChanged();
    this.refresh();
  }

  select(index) {
    this.selected = index;
    this.refresh();
    this.a.drawMap();
    this.body?.querySelector(`[data-zone="${index}"]`)?.scrollIntoView({ block: "nearest" });
  }

  nextName(kind) {
    const taken = new Set(this.zones.map((z) => z.name));
    let n = 1;
    while (taken.has(`${ZONE_NAMES[kind]} ${n}`)) n++;
    return `${ZONE_NAMES[kind]} ${n}`;
  }

  place(lat, lon) {
    if (this.zones.length >= MAX_ZONES) return;
    this.zones.push({ lat, lon: ((lon + 540) % 360) - 180, radius_m: this.radius, kind: this.mode,
      factor: this.factor, name: this.nextName(this.mode) });
    this.selected = this.zones.length - 1;
    this.a.scenarioChanged();
  }

  drag(index, lat, lon, done) {
    const zone = this.zones[index];
    if (!zone) return;
    Object.assign(zone, { lat, lon });
    this.selected = index;
    if (done) this.a.scenarioChanged(); else this.a.drawMap();
  }

  remove(index) {
    this.zones.splice(index, 1);
    this.selected = -1;
    this.a.scenarioChanged();
  }

  clear() {
    this.zones.length = 0;
    this.selected = -1;
    this.a.scenarioChanged();
  }
}
