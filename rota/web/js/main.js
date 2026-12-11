// Connects the top bar, the map, the two work areas and background tasks.
import { Analysis } from "./analysis.js";
import { exportFile, follow, get, pickFile, post, roads, token } from "./api.js";
import { Creator } from "./creator.js";
import { MapView } from "./map.js";
import { $, confirmDialog, h, toast } from "./util.js";

class App {
  constructor() {
    this.mode = "analysis";
    this.busy = false;
    this.projects = [];
    this.current = "";
    this.map = new MapView($("#map"),
      (z, x, y) => `/tiles/${z}/${x}/${y}.png?t=${encodeURIComponent(token)}`);
    this.analysis = new Analysis(this);
    this.creator = new Creator(this);
    this.map.onClick = (lat, lon, pointId) => {
      if (this.mode === "analysis") this.analysis.mapClicked(lat, lon, pointId);
      else if (!pointId) this.creator.mapClicked(lat, lon);
    };
    this.map.onPointMenu = (id) => {
      if (this.mode === "analysis" && this.analysis.project) this.analysis.points.set(id, undefined);
    };
    this.map.onZoneDrag = (index, lat, lon, done) => this.analysis.zones.drag(index, lat, lon, done);
    this.map.onZoneClick = (index) => this.analysis.zoneClicked(index);
    this.bind();
  }

  bind() {
    for (const button of document.querySelectorAll("[data-mode]")) {
      button.addEventListener("click", () => this.setMode(button.dataset.mode));
    }
    $("#zoom-in").addEventListener("click", () => this.map.zoomBy(1));
    $("#zoom-out").addEventListener("click", () => this.map.zoomBy(-1));
    $("#zoom-fit").addEventListener("click", () => this.fit());
    $("#cancel-task").addEventListener("click", () => this.attempt(() => post("cancel")));
    $("#project-select").addEventListener("change", async (e) => {
      await this.openProject(e.target.value);
    });
    $("#online-tiles").addEventListener("change", (e) => {
      this.map.setOnline(e.target.checked);
      this.attempt(() => post("settings", { online_tiles: e.target.checked }));
    });
    $("#theme-toggle").addEventListener("click", () => {
      const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      this.applyTheme(theme);
      this.attempt(() => post("settings", { theme }));
    });
    $("#open-package").addEventListener("click", () => this.openPackage());
    $("#share-project").addEventListener("click", () => this.attempt(async () => {
      const name = await exportFile({ kind: "package", slug: this.current });
      if (name) toast(`${name} kaydedildi. Bu dosyayı alan kişi indirme yapmadan açabilir.`);
    }));
    $("#delete-project").addEventListener("click", () => this.deleteProject());
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && this.analysis.zones.mode && !$("#dialog").open) {
        this.analysis.zones.setMode(null);
      }
    });
  }

  applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    $("#theme-toggle").textContent = theme === "dark" ? "Açık tema" : "Koyu tema";
    this.map.themeChanged();
  }

  status(text) { $("#status").textContent = text; }

  hint(text) {
    $("#map-hint").textContent = text;
    $("#map-hint").hidden = !text;
  }

  /** Run something and show any error to the user. */
  async attempt(work) {
    try {
      return await work();
    } catch (error) {
      if (error.cancelled) this.status(error.message);
      else {
        toast(error.message, "error");
        this.status(error.message);
      }
      return null;
    }
  }

  /** Start a background task, show its progress and return its result (or null). */
  async runTask(start, onUpdate) {
    if (this.busy) { toast("Önce devam eden işlemin bitmesini bekleyin.", "error"); return null; }
    return this.attempt(async () => {
      const reply = await start();
      if (!reply) return null;
      return this.watch(reply.task, onUpdate);
    });
  }

  async watch(taskId, onUpdate) {
    this.setBusy(true);
    const bar = $("#progress");
    try {
      return await follow(taskId, (status) => {
        if (status.state !== "running") return void onUpdate?.(status);
        this.status(status.text);
        bar.classList.toggle("unknown", !status.total);
        bar.firstElementChild.style.width = status.total ? `${(100 * status.done) / status.total}%` : "";
        onUpdate?.(status);
      });
    } finally {
      this.setBusy(false);
    }
  }

  setBusy(busy) {
    this.busy = busy;
    $("#progress").hidden = !busy;
    $("#cancel-task").hidden = !busy;
    this.updateTopbar();
    if (this.mode === "creator") this.creator.updateButtons();
    else this.analysis.refreshState();
  }

  updateTopbar() {
    const project = this.projects.find((p) => p.slug === this.current);
    $("#project-select").disabled = this.busy || !this.projects.length;
    $("#open-package").disabled = this.busy;
    $("#share-project").disabled = this.busy || !project?.has_graph;
    $("#delete-project").disabled = this.busy || !project;
  }

  async refreshProjects() {
    this.projects = (await get("state")).projects;
    const select = $("#project-select");
    select.replaceChildren(...this.projects.map((p) => h("option", { value: p.slug },
      p.has_graph ? p.name : `${p.name} (indirme yarım)`)));
    if (!this.projects.length) select.append(h("option", { value: "" }, "Proje yok"));
    select.value = this.current;
    this.updateTopbar();
  }

  async openProject(slug) {
    await this.attempt(async () => {
      this.map.setRoads(null);
      this.map.clearRisk();
      if (!slug) {
        this.current = "";
        this.analysis.reset(null);
        this.render();
        return;
      }
      const project = await get(`project?slug=${encodeURIComponent(slug)}`);
      this.current = slug;
      $("#project-select").value = slug;
      this.analysis.reset(project);
      this.creator.load(project);
      this.updateTopbar();
      post("settings", { last_project: slug }).catch(() => {});
      if (!project.has_graph) {
        this.setMode("creator");
        this.status("Bu projenin indirmesi tamamlanmamış. “İndirmeye devam et” düğmesine basın.");
        this.fit();
        return;
      }
      this.render();
      this.fit();
      const info = await this.runTask(() => post("open", { slug }));
      if (!info) return;
      this.map.setRoads(await roads(slug));
      this.analysis.ready = true;
      await this.analysis.setRisk(info.risk);
      this.analysis.refreshState();
      this.status(`${project.name} hazır: ${Math.round(info.road_km).toLocaleString("tr-TR")} km yol.`);
    });
  }

  async openPackage() {
    await this.attempt(async () => {
      const file = await pickFile("rota", ".rota");
      if (!file) return;
      const output = await this.runTask(() => post("import-package", { file }));
      if (!output) return;
      await this.refreshProjects();
      await this.openProject(output.slug);
      this.setMode("analysis");
    });
  }

  async deleteProject() {
    const project = this.projects.find((p) => p.slug === this.current);
    if (!project || !await confirmDialog("Projeyi sil",
      `“${project.name}” ve kayıtlı rotaları kalıcı olarak silinsin mi?`, "Projeyi sil")) return;
    await this.attempt(async () => {
      await post("delete-project", { slug: project.slug });
      this.current = "";
      this.creator.load(null);
      await this.refreshProjects();
      await this.openProject(this.projects[0]?.slug || "");
    });
  }

  coords() {
    const points = this.mode === "creator" ? this.creator.drawablePoints()
      : this.analysis.project?.points || [];
    return points.map((p) => [p.lat, p.lon]);
  }

  fit() { this.map.fit(this.coords()); }

  setMode(mode) {
    this.mode = mode;
    this.render();
    const coords = this.coords();
    if (coords.length && !this.map.shows(coords)) this.fit();
  }

  render() {
    for (const button of document.querySelectorAll("[data-mode]")) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === this.mode));
    }
    const left = $("#left-panel"), right = $("#right-panel");
    const legend = $("#map-legend");
    this.map.setHighlight("");
    this.map.addingPoints = this.mode === "creator";
    if (this.mode === "analysis") {
      legend.className = "map-legend filter";
      this.analysis.renderLeft(left);
      this.analysis.renderRight(right);
      this.analysis.layers.render(legend);
      this.analysis.modeChanged();
      this.analysis.drawMap();
      this.analysis.layers.apply();
    } else {
      this.map.placing = false;
      this.map.setZones([], -1);
      this.map.clearRisk();
      this.creator.renderLeft(left);
      this.creator.renderRight(right);
      this.creator.drawMap();
      this.creator.updatePlan();
      this.creator.hint();
      legend.className = "map-legend";
      legend.hidden = false;
      legend.replaceChildren(...[["", "İndirilecek"], ["done", "Hazır"], ["active", "İndiriliyor"],
        ["failed", "Başarısız"]].map(([kind, text]) =>
        h("span", {}, h("i", { class: `key-box ${kind}` }), text)));
    }
  }

  async start() {
    const state = await get("state");
    this.applyTheme(state.settings.theme);
    $("#online-tiles").checked = state.settings.online_tiles;
    this.map.setOnline(state.settings.online_tiles);
    $("#app").hidden = false;
    this.map.resize();
    this.projects = state.projects;
    await this.refreshProjects();
    const last = state.settings.last_project;
    const first = this.projects.find((p) => p.slug === last) || this.projects.find((p) => p.has_graph)
      || this.projects[0];
    // a task may still be running if the page was reloaded
    const task = await get("task");
    if (task.state === "running") await this.attempt(() => this.watch(task.id));
    if (first) await this.openProject(first.slug);
    else {
      this.setMode("creator");
      await this.creator.loadSample();
      this.status("Başlamak için noktaları belirleyip yol verisini indirin.");
    }
  }
}

document.querySelector(".unsupported").hidden = true;
const app = new App();
app.start().catch((error) => {
  document.querySelector(".unsupported").hidden = false;
  document.querySelector(".unsupported").textContent = `Arayüz açılamadı: ${error.message}`;
});
