// "Oluşturucu": define points for any place and obtain its road data.
import { exportFile, get, pickFile, post } from "./api.js";
import { confirmDialog, h, number, promptDialog, toast } from "./util.js";

const num = (text) => {
  const clean = String(text).trim().replace(",", ".");
  return clean === "" ? NaN : Number(clean);
};
const validLat = (v) => Number.isFinite(v) && v >= -85 && v <= 85;
const validLon = (v) => Number.isFinite(v) && v >= -180 && v <= 180;

export class Creator {
  constructor(app) {
    this.app = app;
    this.load(null);
  }

  /** Start a draft from an existing project, or an empty one. */
  load(project) {
    this.editing = project?.slug || "";
    this.hasGraph = Boolean(project?.has_graph);
    this.name = project?.name || "";
    this.coverage = project?.coverage || "wide";
    this.risk = true;
    this.rows = (project?.points || []).map((p) => ({ id: p.id, lat: String(p.lat), lon: String(p.lon) }));
    this.refresh = false;
    this.adding = true;
    this.dirty = false;
    this.plan = null;
    this.live = null;               // tile states during a download
    this.failed = [];               // tiles that failed last time
  }

  points() {
    return this.rows.filter((r) => r.id || r.lat || r.lon)
      .map((r) => ({ id: r.id.trim(), lat: num(r.lat), lon: num(r.lon) }));
  }

  drawablePoints() {
    return this.points().filter((p) => validLat(p.lat) && validLon(p.lon));
  }

  problem() {
    const points = this.points();
    if (!this.name.trim()) return "Proje adını yazın.";
    if (points.length < 2) return "En az 2 nokta ekleyin.";
    const seen = new Set();
    for (const p of points) {
      if (!p.id) return "Her noktanın bir adı olmalı.";
      if (seen.has(p.id)) return `Nokta adı tekrar ediyor: ${p.id}`;
      seen.add(p.id);
      if (!validLat(p.lat) || !validLon(p.lon)) return `Geçersiz koordinat: ${p.id}`;
    }
    return "";
  }

  // ---- left panel: name and points -------------------------------------------
  renderLeft(panel) {
    this.left = panel;
    const name = h("input", { type: "text", class: "full", id: "project-name", maxlength: "60",
      placeholder: "Proje adı (örn. İzmir Merkez)", "aria-label": "Proje adı" });
    name.value = this.name;
    name.addEventListener("input", () => { this.name = name.value; this.dirty = true; this.updateButtons(); });
    const choice = (value, title, text) => {
      const radio = h("input", { type: "radio", name: "coverage", value });
      radio.checked = this.coverage === value;
      radio.addEventListener("change", () => { this.coverage = value; this.changed(false); });
      return h("label", { class: "choice" }, radio,
        h("span", {}, h("b", {}, title), h("span", { class: "muted" }, text)));
    };
    const adding = h("input", { type: "checkbox", id: "add-by-click" });
    adding.checked = this.adding;
    adding.addEventListener("change", () => { this.adding = adding.checked; this.hint(); });
    this.body = h("tbody");
    panel.replaceChildren(
      h("div", { class: "block step" },
        h("div", { class: "row between" }, h("h2", {}, h("span", { class: "step-no" }, "1"), "Proje"),
          h("button", { type: "button", class: "link", id: "new-project", onclick: () => this.startNew() }, "Yeni proje")),
        name,
        choice("wide", "Geniş alan (önerilen)", "Dış sınır ve 5 km çevresi. Kapalı yollarda dolambaç için yer bırakır."),
        choice("area", "Tüm alan", "Dış sınır ve 3 km çevresi."),
        choice("corridor", "Koridor", "Noktalar arasındaki şeritler. En küçük indirme; alternatif yol az olabilir.")),
      h("div", { class: "block step" },
        h("h2", {}, h("span", { class: "step-no" }, "2"), "Noktalar"),
        h("label", { class: "switch" }, adding, h("span", {}, "Haritaya tıklayarak ekle")),
        h("div", { class: "row" },
          h("button", { type: "button", id: "load-csv", onclick: () => this.loadCsv() }, "CSV yükle"),
          h("button", { type: "button", onclick: () => this.saveCsv() }, "CSV kaydet"),
          h("button", { type: "button", id: "load-sample", onclick: () => this.loadSample() }, "Ankara örneği"),
          h("button", { type: "button", onclick: () => { this.rows.push({ id: "", lat: "", lon: "" }); this.changed(); } }, "Satır ekle"))),
      h("div", { class: "grow" },
        h("table", { class: "editor" },
          h("colgroup", {}, h("col", { style: "width:42%" }), h("col", { style: "width:25%" }),
            h("col", { style: "width:25%" }), h("col", { style: "width:8%" })),
          h("thead", {}, h("tr", {}, h("th", {}, "Ad"), h("th", {}, "Enlem"), h("th", {}, "Boylam"), h("th", {}))),
          this.body)));
    this.renderRows();
  }

  renderRows() {
    this.body.replaceChildren(...this.rows.map((row, index) => {
      const cell = (key, label, valid) => {
        const input = h("input", { type: "text", "aria-label": `${index + 1}. satır ${label}` });
        input.value = row[key];
        const check = () => input.setAttribute("aria-invalid", String(Boolean(row[key]) && !valid(num(row[key]))));
        check();
        input.addEventListener("input", () => { row[key] = input.value; check(); this.changed(false); });
        return h("td", {}, input);
      };
      return h("tr", {}, cell("id", "ad", () => true), cell("lat", "enlem", validLat),
        cell("lon", "boylam", validLon),
        h("td", {}, h("button", { type: "button", "aria-label": `${row.id || index + 1} sil`, title: "Sil",
          onclick: () => { this.rows.splice(index, 1); this.changed(); } }, "✕")));
    }));
  }

  // ---- right panel: road data ------------------------------------------------
  renderRight(panel) {
    this.summary = h("div");
    const refresh = h("input", { type: "checkbox", id: "refresh-data" });
    refresh.checked = this.refresh;
    refresh.addEventListener("change", () => { this.refresh = refresh.checked; });
    this.build = h("button", { type: "button", class: "primary full", id: "build", onclick: () => this.start() });
    this.importButton = h("button", { type: "button", class: "full", id: "import-graphml",
      onclick: () => this.importGraphml() }, "GraphML dosyasından oluştur (indirmesiz)");
    this.reason = h("p", { class: "muted" });
    const risk = h("input", { type: "checkbox", id: "with-risk" });
    risk.checked = this.risk;
    risk.addEventListener("change", () => { this.risk = risk.checked; });
    panel.replaceChildren(
      h("div", { class: "block step" }, h("h2", {}, h("span", { class: "step-no" }, "3"), "Yol verisi"),
        h("p", { class: "muted" }, "Yalnızca eksik parçalar indirilir. Yarıda kalırsa kaldığı yerden devam eder. Risk verisi, yol verisinden sonra ayrıca indirilir.")),
      h("div", { class: "grow" }, this.summary),
      h("div", { class: "block footer-block" },
        h("label", { class: "switch wrap" }, risk,
          h("span", {}, "Risk verisini de indir (orman, su yatağı, yükseklik, bina yaşı)")),
        h("label", { class: "switch wrap" }, refresh, h("span", {}, "Kayıtlı parçaları da yeniden indir (güncelle)")),
        this.reason, this.build, this.importButton));
    this.renderSummary();
    this.updateButtons();
  }

  renderSummary() {
    if (!this.summary) return;
    const plan = this.plan;
    if (!plan || !plan.tiles.length) {
      this.summary.replaceChildren(h("div", { class: "empty" },
        "İki veya daha fazla nokta eklediğinizde indirilecek alan haritada gösterilir."));
      return;
    }
    const total = plan.tiles.length;
    const ready = this.live ? this.live.filter((t) => t.state === "done").length : plan.cached;
    const outOf = this.live ? Math.max(total, this.live.length) : total;
    const tile = (label, value, sub) => h("div", { class: "tile" },
      h("div", { class: "label" }, label), h("div", { class: "value" }, value), h("div", { class: "sub" }, sub));
    this.summary.replaceChildren(...[
      h("div", { class: "hero" }, h("div", { class: "label" }, "Hazır harita parçası"),
        h("div", { class: "value" }, String(ready), h("small", {}, `/ ${outOf}`))),
      h("div", { class: "chart" },
        h("div", { class: "meter", role: "progressbar", "aria-valuemin": "0",
          "aria-valuemax": String(outOf), "aria-valuenow": String(ready), "aria-label": "Hazır parça oranı" },
        h("div", { style: `width:${(100 * ready) / outOf}%` }))),
      h("div", { class: "tiles" },
        tile("Parça", String(total), "her biri 0,1° kenarlı"),
        tile("Önbellekte", String(plan.cached), "indirilmeyecek"),
        tile("İstek", String(plan.requests), "sunucuya gidecek")),
      plan.requests === 0 && !this.live
        ? h("div", { class: "chart" }, "Tüm parçalar bilgisayarınızda. Proje internet olmadan oluşturulabilir.") : null,
    ].filter(Boolean));
  }

  updateButtons() {
    if (!this.build) return;
    const problem = this.problem();
    this.build.textContent = this.editing && !this.hasGraph ? "İndirmeye devam et"
      : this.editing ? "Değişiklikleri uygula" : "İndir ve oluştur";
    this.build.disabled = Boolean(problem) || this.app.busy;
    this.importButton.disabled = Boolean(problem) || this.app.busy;
    this.reason.textContent = problem;
  }

  changed(redrawRows = true) {
    this.dirty = true;
    this.failed = [];
    if (redrawRows) this.renderRows();
    this.updateButtons();
    this.drawMap();
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.updatePlan(), 300);
  }

  async updatePlan() {
    const points = this.drawablePoints();
    const request = (this.planRequest = (this.planRequest || 0) + 1);
    try {
      const plan = await post("plan", { points, coverage: this.coverage });
      if (request !== this.planRequest) return;       // a newer request is on its way
      this.plan = plan;
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    this.renderSummary();
    this.drawMap();
  }

  drawMap() {
    if (this.app.mode !== "creator") return;
    const map = this.app.map;
    map.setRoutes([]);
    map.setPoints(this.drawablePoints());
    const planned = (this.plan?.tiles || []).map((t) => ({ bbox: t.bbox, state: t.cached ? "cached" : "planned" }));
    const key = (t) => t.bbox.join();
    const areas = new Map(planned.map((t) => [key(t), t]));
    for (const t of this.live || this.failed) areas.set(key(t), t);
    map.setAreas([...areas.values()]);
  }

  hint() { this.app.hint(this.adding ? "Nokta eklemek için haritaya tıklayın." : ""); }

  async mapClicked(lat, lon) {
    if (!this.adding) return;
    const taken = new Set(this.rows.map((r) => r.id));
    let n = 1;
    while (taken.has(`Nokta ${n}`)) n++;
    const name = await promptDialog("Yeni nokta", `Nokta ${n}`, "Ekle");
    if (!name) return;
    this.rows.push({ id: name, lat: lat.toFixed(6), lon: (((lon + 540) % 360) - 180).toFixed(6) });
    this.changed();
  }

  // ---- actions -----------------------------------------------------------------
  async startNew() {
    if (this.dirty && this.rows.length && !await confirmDialog("Yeni proje",
      "Kaydedilmemiş taslak silinsin mi?", "Taslağı sil")) return;
    this.load(null);
    this.app.render();
  }

  async replaceRows(points, source) {
    if (this.dirty && this.rows.length && !await confirmDialog(source,
      "Mevcut nokta listesi değiştirilsin mi?", "Değiştir")) return false;
    this.rows = points.map((p) => ({ id: p.id, lat: String(p.lat), lon: String(p.lon) }));
    this.changed();
    this.app.map.fit(this.drawablePoints().map((p) => [p.lat, p.lon]));
    return true;
  }

  async loadSample() {
    await this.app.attempt(async () => {
      const sample = await get("sample");
      if (await this.replaceRows(sample.points, "Ankara örneği") && !this.name) {
        this.name = sample.name;
        this.app.render();
      }
    });
  }

  async loadCsv() {
    await this.app.attempt(async () => {
      const file = await pickFile("csv", ".csv,.txt");
      if (!file) return;
      const { points } = await post("parse-csv", { file });
      await this.replaceRows(points, "CSV yükle");
    });
  }

  async saveCsv() {
    await this.app.attempt(async () => {
      const points = this.points();
      if (points.some((p) => !validLat(p.lat) || !validLon(p.lon))) throw new Error("Önce geçersiz koordinatları düzeltin.");
      const name = await exportFile({ kind: "points", points });
      if (name) toast(`${name} kaydedildi.`);
    });
  }

  /** Send a build request, asking the user to confirm when the service wants to. */
  async submit(action, data) {
    for (;;) {
      const reply = await post(action, data);
      if (!reply.confirm) return reply;
      if (!await confirmDialog("Onay gerekiyor", reply.message, "Devam et")) return null;
      if (reply.confirm === "overwrite") data.overwrite = true;
      else data.large_ok = true;
    }
  }

  async finish(slug, warning) {
    this.live = null;
    this.dirty = false;
    await this.app.refreshProjects();
    this.app.mode = "analysis";
    await this.app.openProject(slug);
    if (warning) toast(warning, "error"); else toast("Proje hazır.");
  }

  /** After a failure the draft is on disk: pressing the button again resumes. */
  async resumeState(slug) {
    await this.app.refreshProjects();
    const saved = this.app.projects.find((p) => p.slug === slug);
    if (saved) {
      this.editing = slug;
      this.hasGraph = saved.has_graph;
      this.refresh = false;
    }
    await this.updatePlan();
    this.updateButtons();
  }

  async start() {
    let slug = "";
    const data = { name: this.name.trim(), points: this.points(), coverage: this.coverage,
      editing: this.editing, refresh: this.refresh, risk: this.risk };
    this.live = [];
    this.failed = [];
    const output = await this.app.runTask(async () => {
      const reply = await this.submit("build", data);
      slug = reply?.slug || "";
      return reply;
    }, (status) => {
      this.live = status.tiles;
      this.renderSummary();
      this.drawMap();
    });
    if (output) await this.finish(output.slug, output.warning);
    else {
      this.failed = (this.live || []).filter((t) => t.state === "failed");
      this.live = null;
      if (slug) await this.resumeState(slug);
    }
  }

  async importGraphml() {
    await this.app.attempt(async () => {
      const file = await pickFile("graphml", ".graphml");
      if (!file) return;
      const data = { name: this.name.trim(), points: this.points(), editing: this.editing, file };
      const output = await this.app.runTask(() => this.submit("import-graphml", data));
      if (output) await this.finish(output.slug);
    });
  }
}
