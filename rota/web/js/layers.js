// The checkbox box on the map: which routes and which risk layers are shown.
import { riskLayer } from "./api.js";
import { h, LAYERS, METRICS, recall, remember } from "./util.js";

export class LayerFilter {
  constructor(analysis) {
    this.a = analysis;
    this.visible = { shortest: true, fastest: true, fire: false, quake: false, flood: false,
      ...recall("layers", {}) };
    this.open = recall("layersOpen", true);
    this.forget();
  }

  /** Drop downloaded layer data (new project or new risk data). */
  forget() {
    this.cache = {};
    this.generation = (this.generation || 0) + 1;
  }

  show(key, on = true) {
    this.visible[key] = on;
    remember("layers", this.visible);
    this.render();
    this.apply();
    this.a.drawMap();
    this.a.renderRight();
  }

  /** Does this layer have anything to draw? */
  has(layer) {
    const risk = this.a.risk;
    return Boolean(risk && (risk.road_km[layer] > 0 || risk.data?.imports.some((i) => i.layer === layer)));
  }

  /** Put the checked risk layers on the map, fetching them when needed. */
  async apply() {
    const generation = this.generation, slug = this.a.project?.slug;
    for (const { key } of LAYERS) {
      if (this.a.app.mode !== "analysis" || !this.visible[key] || !this.has(key)) {
        this.a.app.map.setRisk(key, null);
        continue;
      }
      if (!this.cache[key]) {
        const data = await this.a.app.attempt(() => riskLayer(slug, key));
        if (generation !== this.generation || !data) return;
        this.cache[key] = data;
      }
      if (this.a.app.mode === "analysis" && this.visible[key]) this.a.app.map.setRisk(key, this.cache[key]);
    }
  }

  render(box = this.box) {
    this.box = box;
    if (!box || this.a.app.mode !== "analysis") return;
    box.hidden = !this.a.project;
    const row = (key, kind, name, available = true) => {
      const input = h("input", { type: "checkbox", "data-layer": key });
      input.checked = this.visible[key];
      input.disabled = !available;
      input.addEventListener("change", () => this.show(key, input.checked));
      return h("label", { class: available ? "" : "off" }, input, h("i", { class: kind }),
        h("span", {}, available ? name : `${name} (veri yok)`));
    };
    const details = h("details", {}, h("summary", {}, "Haritada göster"),
      ...METRICS.map((m) => row(m.key, `route-key ${m.key}`, m.name)),
      h("hr"),
      ...LAYERS.map((l) => row(l.key, `risk-key ${l.key}`, l.name, this.has(l.key))),
      this.a.risk && !this.a.risk.data?.downloaded ? h("button", { type: "button", class: "link",
        onclick: () => this.a.setLeftTab("conditions") }, "Risk verisi indir") : "");
    details.open = this.open;
    details.addEventListener("toggle", () => { this.open = details.open; remember("layersOpen", this.open); });
    box.replaceChildren(details);
  }
}
