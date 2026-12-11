// "Analiz": the state of the work area and its actions. The panels are in
// points.js, zones.js, conditions.js (left), layers.js (map) and results.js (right).
import { post } from "./api.js";
import { ConditionsPanel } from "./conditions.js";
import { LayerFilter } from "./layers.js";
import { PointsPanel } from "./points.js";
import { ALT_STYLES, ResultsPanel } from "./results.js";
import { duration, h, km, metricName, recall, remember, ZONE_NAMES } from "./util.js";
import { ZonesPanel } from "./zones.js";

const emptyScenario = () => ({ zones: [], traffic: "free", avoid: [] });

export class Analysis {
  constructor(app) {
    this.app = app;
    this.auto = recall("auto", true);       // recalculate when blocks or conditions change
    this.points = new PointsPanel(this);
    this.zones = new ZonesPanel(this);
    this.conditions = new ConditionsPanel(this);
    this.layers = new LayerFilter(this);
    this.results = new ResultsPanel(this);
    this.reset(null);
  }

  reset(project) {
    clearTimeout(this.saveTimer);
    clearTimeout(this.runTimer);
    this.project = project;
    this.ready = false;             // road network loaded
    this.roles = {};
    this.scenario = project?.scenario ? structuredClone(project.scenario) : emptyScenario();
    this.risk = null;
    this.brush = "cycle";
    this.leftTab = "points";
    this.current = null;            // {metric: result}
    this.stale = false;
    this.points.search = "";
    this.zones.reset();
    this.layers.forget();
    this.results.reset();
  }

  async setRisk(risk) {
    this.risk = risk;
    this.layers.forget();
    this.layers.render();
    this.conditions.refresh();
    if (this.current && !this.stale) { this.stale = true; this.autoRun(); }
    this.results.render();
    await this.layers.apply();
  }

  // ---- left panel ----------------------------------------------------------
  renderLeft(panel) {
    this.left = panel;
    if (!this.project) {
      panel.replaceChildren(h("div", { class: "empty" }, h("h2", {}, "Henüz proje yok"),
        h("p", {}, "Oluşturucu bölümünde noktaları tanımlayıp yol verisini indirin ya da bir proje paketi açın.")));
      return;
    }
    this.tabs = h("div", { class: "tabs", role: "tablist" });
    this.body = h("div", { class: "grow", role: "tabpanel" });
    this.summary = h("p", { class: "muted", id: "run-summary" });
    this.run = h("button", { type: "button", class: "primary full", id: "run-analysis",
      onclick: () => this.compute() }, "Analizi yürüt");
    const auto = h("input", { type: "checkbox", id: "auto-run" });
    auto.checked = this.auto;
    auto.addEventListener("change", () => {
      this.auto = auto.checked;
      remember("auto", this.auto);
      if (this.auto && this.stale) this.autoRun();
    });
    panel.replaceChildren(this.tabs, this.body, h("div", { class: "block footer-block" }, this.summary,
      h("label", { class: "switch" }, auto, h("span", {}, "Engel veya koşul değişince yeniden hesapla")),
      this.run));
    this.renderBody();
    this.renderFooter();
  }

  renderTabs() {
    const count = this.scenario.zones.length;
    this.tabs.replaceChildren(...[["points", "Noktalar"],
      ["zones", count ? `Engeller (${count})` : "Engeller"], ["conditions", "Koşullar"]]
      .map(([key, label]) => h("button", { type: "button", role: "tab", "data-left": key,
        "aria-selected": String(this.leftTab === key), onclick: () => this.setLeftTab(key) }, label)));
  }

  renderBody() {
    this.renderTabs();
    this.body.scrollTop = 0;
    ({ points: this.points, zones: this.zones, conditions: this.conditions })[this.leftTab].render(this.body);
  }

  setLeftTab(key) {
    if (key !== "zones" && this.zones.mode) { this.zones.mode = null; this.modeChanged(); }
    this.leftTab = key;
    if (this.body) this.renderBody();
  }

  renderFooter() {
    if (!this.project || !this.run) return;
    const roles = Object.values(this.roles);
    const routed = roles.filter((r) => r !== "banned").length;
    const banned = roles.length - routed;
    this.summary.textContent = routed < 2
      ? `Analiz için en az 2 nokta seçin (yasaklılar hariç). Seçili: ${routed}.`
      : `${routed} nokta bağlanacak${banned ? `, ${banned} yasaklı alan` : ""}${
        this.scenario.zones.length ? `, ${this.scenario.zones.length} engel` : ""}.`;
    this.run.disabled = !this.canRun();
  }

  canRun() {
    const routed = Object.values(this.roles).filter((r) => r !== "banned").length;
    return routed >= 2 && this.ready && !this.app.busy;
  }

  /** The program became busy or free, or the road data arrived. */
  refreshState() {
    if (!this.project || !this.run) return;
    this.renderFooter();
    this.conditions.refresh();
    this.results.render();
  }

  // ---- changes ---------------------------------------------------------------
  rolesChanged() {
    if (this.current) this.stale = true;
    this.points.refresh();
    this.renderFooter();
    this.results.render();
    this.drawMap();
  }

  clearRoles() {
    this.roles = {};
    this.current = null;
    this.stale = false;
    this.results.activeRoute = "";
    this.rolesChanged();
  }

  /** Blocks, traffic or avoided layers changed: save, then recalculate if asked to. */
  scenarioChanged() {
    const slug = this.project.slug, scenario = structuredClone(this.scenario);
    clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => this.app.attempt(() => post("scenario", { slug, scenario })), 400);
    this.results.alternatives = null;
    if (this.current) this.stale = true;
    this.renderTabs();
    this.zones.refresh();
    this.conditions.refresh();
    this.renderFooter();
    this.results.render();
    this.drawMap();
    this.autoRun();
  }

  autoRun() {
    clearTimeout(this.runTimer);
    if (!this.auto || !this.stale || !this.current) return;
    this.runTimer = setTimeout(() => {
      if (this.app.busy) this.autoRun();          // wait for the running task
      else if (this.canRun()) this.compute();
    }, 500);
  }

  // ---- map -------------------------------------------------------------------
  modeChanged() {
    this.app.map.placing = Boolean(this.zones.mode) && this.app.mode === "analysis";
    this.app.hint(this.zones.mode
      ? `Haritaya tıklayın: ${ZONE_NAMES[this.zones.mode].toLocaleLowerCase("tr")} dairesi eklenir.` : "");
  }

  mapClicked(lat, lon, pointId) {
    if (!this.project) return;
    if (this.zones.mode) this.zones.place(lat, lon);
    else if (pointId) this.points.clicked(pointId);
  }

  zoneClicked(index) {
    if (this.leftTab !== "zones") this.setLeftTab("zones");
    this.zones.select(index);
  }

  routeLayers() {
    const alternatives = this.results.tab === "alternatives" && this.results.alternatives;
    if (alternatives) {
      const out = alternatives.routes.map((r, i) => ({ coords: r.coords, style: ALT_STYLES[i],
        key: `alt:${i}`, label: "ABC"[i],
        tip: `Yol ${"ABC"[i]}\n${km(r.distance_km, 2)}, yaklaşık ${duration(r.minutes)}` })).reverse();
      if (alternatives.unobstructed) {
        out.unshift({ coords: alternatives.unobstructed.coords, style: "closed", key: "alt:closed",
          tip: "Engel olmasaydı kullanılacak yol (şu an kapalı)" });
      }
      return out;
    }
    const out = [];
    for (const metric of ["shortest", "fastest"]) {
      if (!this.layers.visible[metric]) continue;
      (this.current?.[metric]?.links || []).forEach((l, index) => out.push({
        coords: l.coords, style: metric, key: `${metric}:${index}`,
        tip: `${l.origin} – ${l.destination}\n${metricName[metric]}: ${km(l.distance_km, 2)}${
          l.minutes === null || l.minutes === undefined ? "" : `, yaklaşık ${duration(l.minutes)}`}`,
      }));
    }
    return out;
  }

  drawMap() {
    const map = this.app.map;
    if (this.app.mode !== "analysis") return;
    map.setPoints((this.project?.points || []).map((p) => ({ ...p, role: this.roles[p.id] })));
    map.setAreas([]);
    map.setZones(this.scenario.zones, this.zones.selected);
    map.setRoutes(this.routeLayers());
  }

  // ---- calculation -----------------------------------------------------------
  async compute() {
    clearTimeout(this.runTimer);
    const slug = this.project.slug;
    const scenario = structuredClone(this.scenario), roles = { ...this.roles };
    const output = await this.app.runTask(() => post("compute", { slug, roles, scenario }));
    if (this.project?.slug !== slug) return;
    if (!output) { this.results.failed(); return; }
    this.current = output.results;
    // the selection may have been edited while the calculation ran
    this.stale = JSON.stringify([roles, scenario]) !== JSON.stringify([this.roles, this.scenario]);
    this.results.computed();
    this.drawMap();
    this.app.status(`Analiz tamamlandı (${(this.current.fastest || this.current.shortest).seconds
      .toLocaleString("tr-TR", { maximumFractionDigits: 2 })} sn).`);
    this.autoRun();
  }

  renderRight(panel) { this.results.render(panel); }
}
