// Right panel: results of the shortest and fastest networks, charts, alternatives, records.
import { exportFile, post } from "./api.js";
import { bars, chartBlock, dataTable, legend, splitBar } from "./charts.js";
import {
  confirmDialog, duration, h, hideTip, km, LAYERS, METRICS, metricName,
  number, promptDialog, roleInfo, toast,
} from "./util.js";

const ROAD_GROUPS = [
  ["motorway", "Otoyol ve ekspres yol"], ["primary", "Ana yol"],
  ["secondary", "İkincil ve üçüncül yol"], ["local", "Mahalle içi yol"], ["other", "Diğer"],
];
const CENTRALITY_PREVIEW = 12;
export const ALT_STYLES = ["alt-a", "alt-b", "alt-c"];
const has = (value) => value !== null && value !== undefined;
const signed = (value, text) => `${value < 0 ? "−" : "+"}${text(Math.abs(value))}`;
const riskChips = (risk) => LAYERS.filter((l) => (risk?.[l.key] || 0) > 0.0005).map((l) =>
  h("span", { class: "chip" }, h("i", { class: `risk-key ${l.key}` }), `${l.short} ${km(risk[l.key], 2)}`));

export class ResultsPanel {
  constructor(analysis) {
    this.a = analysis;
    this.reset();
  }

  reset() {
    this.tab = "overview";
    this.metric = "shortest";
    this.linkOrder = "length";
    this.selectedLink = -1;
    this.allCentral = false;
    this.activeRoute = "";
    this.savedScenario = null;      // conditions of the opened record, if different
    this.alternatives = null;
    this.from = "";
    this.to = "";
  }

  computed() {
    this.selectedLink = -1;
    this.activeRoute = "";
    this.savedScenario = null;
    if (!this.a.current[this.metric]) this.metric = "shortest";
    if (this.tab === "saved") this.tab = "overview";
    this.render();
  }

  failed() { this.render(); }

  get result() { return this.a.current?.[this.metric] || this.a.current?.shortest || null; }

  // ---- frame -----------------------------------------------------------------
  render(panel = this.panel) {
    this.panel = panel;
    const a = this.a;
    if (!panel || a.app.mode !== "analysis") return;
    if (!a.project) { panel.replaceChildren(); return; }
    const scroll = panel.querySelector(".grow")?.scrollTop || 0;
    hideTip();                      // the element under the pointer is about to be replaced
    const r = this.result;
    const tabs = [["overview", "Genel"], ["links", "Bağlantılar"], ["alternatives", "Alternatif"],
      ["central", "Merkezilik"], ["saved", `Kayıtlar (${a.project.routes.length})`]];
    const content = h("div", { class: "grow", role: "tabpanel" });
    if (this.tab === "saved") content.append(...this.savedView());
    else if (this.tab === "alternatives") content.append(...this.alternativesView());
    else if (!r) content.append(this.emptyView());
    else content.append(...this[`${this.tab}View`](r));
    const warnings = [...new Set(Object.values(a.current || {}).flatMap((x) => x.warnings))];
    panel.replaceChildren(...[
      r && a.stale ? h("div", { class: "notice", id: "stale" }, h("b", {}, "!"),
        "Seçim veya koşullar değişti. Aşağıdaki sonuç öncekine ait; yeniden analiz edin.") : null,
      r && this.savedScenario ? h("div", { class: "notice" }, h("b", {}, "Kayıt"),
        h("span", {}, `Bu kayıt farklı engel veya koşullarla hesaplandı (${this.savedScenario.zones.length} engel). `,
          h("button", { type: "button", class: "link", id: "use-saved", onclick: () => this.useSaved() },
            "Kayıttaki koşulları yükle"))) : null,
      warnings.length ? h("div", { class: "notice warnings", role: "alert" }, h("b", {}, "Uyarı"),
        h("span", {}, warnings.map((w) => h("div", {}, w.replace(/^Uyarı: /, ""))))) : null,
      r ? this.headline(r) : null,
      h("div", { class: "tabs", role: "tablist" }, tabs.map(([key, label]) => h("button", {
        type: "button", role: "tab", "data-tab": key, "aria-selected": String(this.tab === key),
        onclick: () => this.setTab(key),
      }, label))),
      content,
      r ? h("div", { class: "block actions row" },
        h("button", { type: "button", id: "save-route", onclick: () => this.save() }, "Rotayı kaydet"),
        h("button", { type: "button", id: "export-report", onclick: () => this.export("report") }, "Rapor (.txt)"),
        h("button", { type: "button", id: "export-links", onclick: () => this.export("links") }, "Tablo (.csv)")) : null,
    ].filter(Boolean));
    content.scrollTop = scroll;
  }

  setTab(key) {
    this.tab = key;
    this.render();
    this.a.drawMap();               // alternatives replace the network on the map
  }

  emptyView() {
    return h("div", { class: "empty" }, h("h2", {}, "Sonuçlar burada görünecek"),
      h("ol", {}, h("li", {}, "Haritada noktalara tıklayın veya “Tümünü seç” düğmesine basın."),
        h("li", {}, "Kapalı yol varsa “Engeller” bölümünden ekleyin."),
        h("li", {}, "“Analizi yürüt” düğmesine basın.")));
  }

  /** One card per route type; choosing one fills the tiles and tabs below. */
  headline(r) {
    const cards = METRICS.filter((m) => this.a.current[m.key]).map((m) => {
      const x = this.a.current[m.key];
      const single = x.links.length === 1 && has(x.links[0].minutes);
      const longest = Math.max(...x.links.map((l) => l.minutes || 0));
      const chosen = x === r;
      return h("button", { type: "button", class: "metric", "data-metric": m.key,
        "aria-pressed": String(chosen), onclick: () => this.setMetric(m.key) },
      h("span", { class: "label" }, h("i", { class: `route-key ${m.key}` }), m.name),
      h("span", { class: "value", id: chosen ? "network-km" : null },
        single ? duration(x.links[0].minutes) : number(x.network_km),
        single ? null : h("small", {}, "km")),
      h("span", { class: "sub" }, single ? km(x.network_km, 2) : "kullanılan yol"),
      !single && has(x.minutes) ? h("span", { class: "sub" }, `en uzun bağlantı ${duration(longest)}`) : null);
    });
    const selected = Object.values(r.roles).filter((role) => role !== "banned").length;
    const tile = (label, value, sub) => h("div", { class: "tile" },
      h("div", { class: "label" }, label), h("div", { class: "value" }, value),
      h("div", { class: "sub" }, sub));
    const restricted = r.zones || r.avoided?.length || Object.values(r.roles).includes("banned");
    let third;
    if (restricted && has(r.baseline_km)) {
      const extraKm = r.total_km - r.baseline_km;
      const extraMin = has(r.baseline_minutes) ? r.minutes - r.baseline_minutes : null;
      third = this.metric === "fastest" && has(extraMin)
        ? tile("Engel etkisi", signed(Math.round(extraMin), (v) => `${v} dk`),
          signed(extraKm, (v) => km(v)))
        : tile("Engel etkisi", signed(extraKm, (v) => km(v)),
          has(extraMin) ? signed(Math.round(extraMin), (v) => `${v} dk`) : "bağlantı toplamında");
    } else if (restricted && r.warnings.some((w) => w.includes("kurulamıyor"))) {
      third = tile("Engel etkisi", "Kopma", "bazı bağlantılar yok");
    } else {
      const direct = r.links.reduce((sum, l) => sum + (l.direct_km || 0), 0);
      const road = r.links.reduce((sum, l) => sum + l.distance_km, 0);
      third = tile("Dolambaç oranı", direct > 0 ? `${number(road / direct, 2)}×` : "–", "yol / kuş uçuşu");
    }
    return h("div", {},
      h("div", { class: "metrics" }, cards),
      h("div", { class: "tiles" },
        tile("Bağlantı", String(r.links.length),
          has(r.minutes) ? `toplam ${duration(r.minutes)}` : `toplam ${km(r.total_km)}`),
        tile("Bağlı nokta", `${selected - (r.unconnected || 0)}/${selected}`,
          r.unconnected ? "ağ parçalı" : "tek ağda"),
        third));
  }

  setMetric(metric) {
    this.metric = metric;
    this.selectedLink = -1;
    this.alternatives = null;
    if (!this.a.layers.visible[metric]) this.a.layers.show(metric);
    this.render();
    this.a.drawMap();
  }

  // ---- overview ----------------------------------------------------------------
  overviewView(r) {
    const out = [this.comparison(), this.riskChart()].filter(Boolean);
    const shared = Math.max(0, r.total_km - r.network_km);
    const share = r.total_km ? (100 * shared) / r.total_km : 0;
    out.push(chartBlock({
      id: "shared", title: "Ortak kullanılan yollar",
      note: `Bağlantıların toplamı ${km(r.total_km)}. Bunun ${km(shared)} kadarı (%${number(share, 0)}) başka bir bağlantının da geçtiği kesimdir.`,
      legend: legend([["", `Kullanılan yol ${km(r.network_km)}`], ["rest", `Tekrar eden kesim ${km(shared)}`]]),
      graphic: () => splitBar([
        { value: r.network_km, tip: `Kullanılan yol: ${km(r.network_km, 2)}` },
        { value: shared, rest: true, tip: `Tekrar eden kesim: ${km(shared, 2)}` }],
      `Kullanılan yol ${km(r.network_km)}, tekrar eden ${km(shared)}`),
    }));
    const mix = ROAD_GROUPS.filter(([key]) => (r.road_mix?.[key] || 0) > 0.0005)
      .map(([key, label]) => ({ label, value: r.road_mix[key] }));
    if (mix.length) {
      const percent = (v) => `%${number((100 * v) / r.network_km, 0)}`;
      out.push(chartBlock({
        id: "mix", title: "Ağın yol türüne göre dağılımı",
        note: "Dar mahalle yolları afet anında daha kolay kapanabilir.",
        graphic: () => bars(mix.map((m) => ({
          label: m.label, value: m.value, text: km(m.value),
          tip: `${m.label}\n${km(m.value, 2)} (${percent(m.value)})` }))),
        table: () => dataTable([["Yol türü", false], ["km", true], ["Pay", true]],
          mix.map((m) => [m.label, number(m.value, 2), percent(m.value)])),
      }));
    }
    return out;
  }

  comparison() {
    const s = this.a.current.shortest, f = this.a.current.fastest;
    if (!s || !f || !has(s.minutes)) return null;
    const rows = [
      ["Kullanılan yol", km(s.network_km), km(f.network_km)],
      ["Bağlantı toplamı", km(s.total_km), km(f.total_km)],
      ["Süre toplamı", duration(s.minutes), duration(f.minutes)],
      ["En uzun bağlantı", duration(Math.max(...s.links.map((l) => l.minutes))),
        duration(Math.max(...f.links.map((l) => l.minutes)))],
    ];
    const gained = s.minutes - f.minutes, longer = f.total_km - s.total_km;
    const verdict = Math.abs(gained) < 0.5 && Math.abs(longer) < 0.05
      ? "İki ağ neredeyse aynı."
      : `En hızlı ağ, bağlantı toplamında ${duration(Math.max(gained, 0))} kazandırıyor; yol ${signed(longer, (v) => km(v))}.`;
    return h("section", { class: "chart", "data-chart": "metrics" },
      h("div", { class: "chart-head" }, h("h3", {}, "En kısa ve en hızlı ağ")),
      h("p", { class: "muted" }, verdict),
      dataTable([["", false], ["En kısa", true], ["En hızlı", true]], rows));
  }

  riskChart() {
    const metrics = METRICS.filter((m) => this.a.current[m.key]);
    const layers = LAYERS.filter((l) => this.a.layers.has(l.key)
      || metrics.some((m) => this.a.current[m.key].risk_km?.[l.key]));
    if (!layers.length) return null;
    const rows = layers.flatMap((l) => metrics.map((m) => {
      const x = this.a.current[m.key];
      const value = x.risk_km?.[l.key] || 0;
      const share = x.network_km ? (100 * value) / x.network_km : 0;
      return { layer: l, metric: m, value, share };
    }));
    return chartBlock({
      id: "risk", title: "Rotalardaki riskli kesimler",
      note: "Kullanılan yolun işaretli risk alanından veya yapısından geçen kısmı.",
      legend: legend(metrics.map((m) => [m.key, m.name])),
      graphic: () => bars(rows.map((row) => ({
        label: row.metric === metrics[0] ? row.layer.name : "", value: row.value,
        text: km(row.value, 2), series: row.metric.key,
        tip: `${row.layer.name}, ${row.metric.name.toLocaleLowerCase("tr")}\n${km(row.value, 2)} (%${number(row.share, 0)})`,
        onClick: () => this.a.layers.show(row.layer.key) }))),
      table: () => dataTable([["Risk", false], ["Rota", false], ["km", true], ["Pay", true]],
        rows.map((x) => [x.layer.name, x.metric.name, number(x.value, 2), `%${number(x.share, 0)}`])),
    });
  }

  // ---- links ---------------------------------------------------------------------
  linksView(r) {
    const risky = (l) => Object.values(l.risk || {}).reduce((sum, v) => sum + v, 0);
    const items = r.links.map((l, index) => ({ ...l, index,
      detour: l.direct_km > 0.01 ? l.distance_km / l.direct_km : null }));
    const keys = { length: (l) => l.distance_km, time: (l) => l.minutes || 0,
      detour: (l) => l.detour || 0, risk: risky };
    items.sort((x, y) => keys[this.linkOrder](y) - keys[this.linkOrder](x));
    const order = h("select", { id: "link-order", "aria-label": "Sıralama" },
      [["length", "En uzun yol önce"], ["time", "En uzun süre önce"], ["detour", "En dolambaçlı önce"],
        ["risk", "En riskli önce"]].map(([value, label]) => h("option", { value }, label)));
    order.value = this.linkOrder;
    order.addEventListener("change", () => { this.linkOrder = order.value; this.render(); });
    const ratio = (l) => (l.detour ? `${number(l.detour, 2)}×` : "–");
    const key = (l) => `${this.metric}:${l.index}`;
    const chosen = r.links[this.selectedLink];
    const head = h("div", { class: "block" },
      h("div", { class: "row between" }, h("span", { class: "muted" }, metricName[r.metric || "shortest"]), order),
      chosen ? h("div", { class: "selected-link" },
        h("b", {}, `${chosen.origin} – ${chosen.destination}`),
        h("div", {}, `${km(chosen.distance_km, 2)}${has(chosen.minutes) ? `, yaklaşık ${duration(chosen.minutes)}` : ""}`),
        h("div", { class: "chips" }, riskChips(chosen.risk)),
        h("button", { type: "button", id: "link-alternatives", onclick: () => {
          this.from = chosen.origin;
          this.to = chosen.destination;
          this.setTab("alternatives");
          this.findAlternatives();
        } }, "Bu iki nokta için alternatif yollar")) : null);
    return [head, chartBlock({
      id: "links", title: "Bağlantı uzunlukları",
      legend: legend([[r.metric || "shortest", "Yol mesafesi"], ["tick", "Kuş uçuşu mesafe"]]),
      graphic: () => bars(items.map((l) => ({
        label: `${l.origin} – ${l.destination}`, value: l.distance_km, mark: l.direct_km,
        series: r.metric || "shortest",
        text: has(l.minutes) ? `${km(l.distance_km)}, ${duration(l.minutes)}` : km(l.distance_km, 2),
        tip: `${l.origin} – ${l.destination}\nYol: ${km(l.distance_km, 2)}` +
          (has(l.minutes) ? `\nTahmini süre: ${duration(l.minutes)}` : "") +
          (has(l.direct_km) ? `\nKuş uçuşu: ${km(l.direct_km, 2)}\nDolambaç: ${ratio(l)}` : "") +
          LAYERS.filter((x) => l.risk?.[x.key]).map((x) => `\n${x.name}: ${km(l.risk[x.key], 2)}`).join(""),
        onEnter: () => this.a.app.map.setHighlight(key(l)),
        onLeave: () => this.a.app.map.setHighlight(""),
        onClick: () => {
          this.selectedLink = l.index;
          this.render();
          this.a.app.map.fit(l.coords);
        },
      }))),
      table: () => dataTable(
        [["Bağlantı", false], ["Yol km", true], ["Süre", true], ["Oran", true]],
        items.map((l) => [`${l.origin} – ${l.destination}`, number(l.distance_km, 2),
          duration(l.minutes), ratio(l)])),
    })];
  }

  // ---- alternatives ------------------------------------------------------------
  alternativesView() {
    const names = this.a.project.points.map((p) => p.id);
    const chosen = Object.keys(this.a.roles).filter((id) => this.a.roles[id] !== "banned");
    const link = this.result?.links[0];
    if (!names.includes(this.from)) this.from = chosen[0] || link?.origin || names[0];
    if (!names.includes(this.to) || this.to === this.from) {
      this.to = chosen.find((n) => n !== this.from) || names.find((n) => n !== this.from) || "";
    }
    const picker = (id, label, value, set) => {
      const select = h("select", { id, class: "full" }, names.map((n) => h("option", { value: n }, n)));
      select.value = value;
      select.addEventListener("change", () => { set(select.value); this.alternatives = null; this.render(); this.a.drawMap(); });
      return h("label", { class: "field" }, h("span", { class: "muted" }, label), select);
    };
    const form = h("div", { class: "block" },
      h("p", { class: "muted" }, "İki nokta arasında birbirinden farklı en fazla üç yol. Engeller ve koşullar hesaba katılır."),
      picker("alt-from", "Başlangıç", this.from, (v) => { this.from = v; }),
      picker("alt-to", "Bitiş", this.to, (v) => { this.to = v; }),
      h("div", { class: "segmented", role: "group", "aria-label": "Yol türü" }, METRICS.map((m) => h("button", {
        type: "button", "data-alt-metric": m.key, "aria-pressed": String(this.metric === m.key),
        onclick: () => { this.metric = m.key; this.alternatives = null; this.render(); this.a.drawMap(); },
      }, m.name))),
      h("button", { type: "button", class: "primary full", id: "find-alternatives",
        disabled: !this.a.ready || this.a.app.busy || this.from === this.to,
        onclick: () => this.findAlternatives() }, "Yolları bul"));
    const found = this.alternatives;
    if (!found) return [form];
    const closed = found.unobstructed;
    return [form, ...[
      found.warnings.length ? h("div", { class: "notice" }, h("b", {}, "!"),
        h("span", {}, found.warnings.map((w) => h("div", {}, w)))) : null,
      closed ? h("div", { class: "block closed-road" }, h("i", { class: "route-key closed" }),
        h("span", {}, `Engel olmasaydı: ${km(closed.distance_km, 2)}, ${duration(closed.minutes)}. Bu yol şu an kapalı.`)) : null,
      h("ul", { class: "options" }, found.routes.map((route, i) => {
        const item = h("button", { type: "button", "data-alternative": "ABC"[i],
          onclick: () => this.a.app.map.fit(route.coords) },
        h("span", { class: `letter ${ALT_STYLES[i]}` }, "ABC"[i]),
        h("span", { class: "what" },
          h("b", {}, `${duration(route.minutes)}, ${km(route.distance_km, 2)}`),
          h("span", { class: "muted" }, i === 0 ? (found.metric === "fastest" ? "En hızlı açık yol" : "En kısa açık yol")
            : `A ile ortak kesim %${number(100 * route.shared_with_best, 0)}`),
          h("span", { class: "chips" }, riskChips(route.risk))));
        item.addEventListener("pointerenter", () => this.a.app.map.setHighlight(`alt:${i}`));
        item.addEventListener("pointerleave", () => this.a.app.map.setHighlight(""));
        return h("li", {}, item);
      })),
    ].filter(Boolean)];
  }

  async findAlternatives() {
    const a = this.a, slug = a.project.slug;
    const data = { slug, origin: this.from, destination: this.to, metric: this.metric,
      scenario: structuredClone(a.scenario), roles: { ...a.roles } };
    const output = await a.app.runTask(() => post("alternatives", data));
    if (!output || a.project?.slug !== slug) return;
    this.alternatives = output;
    this.render();
    a.drawMap();
    const all = [...output.routes, output.unobstructed].filter(Boolean).flatMap((r) => r.coords);
    a.app.map.fit(all);
  }

  // ---- centrality -----------------------------------------------------------------
  centralView(r) {
    if (!r.centrality.length) return [h("div", { class: "empty" }, "Geçiş verisi yok.")];
    const [hub, passes] = r.centrality[0];
    const shown = this.allCentral ? r.centrality : r.centrality.slice(0, CENTRALITY_PREVIEW);
    const points = Object.fromEntries(this.a.project.points.map((p) => [p.id, p]));
    const top = chartBlock({
      id: "central", title: "Rotaların en çok geçtiği noktalar",
      note: `Ağ merkezi: ${hub} (${passes} bağlantı bu noktadan geçiyor veya burada bitiyor). Bu nokta kapanırsa en çok bağlantı etkilenir.`,
      graphic: () => bars(shown.map(([id, count]) => ({
        label: id, value: count, text: String(count), rest: count < passes, role: r.roles[id],
        tip: `${id}\n${roleInfo[r.roles[id]]?.name || ""}\n${count} geçiş`,
        onClick: () => points[id] && this.a.app.map.focus(points[id].lat, points[id].lon),
      }))),
      table: () => dataTable([["Sıra", true], ["Nokta", false], ["Rol", false], ["Geçiş", true]],
        r.centrality.map(([id, count], i) => [i + 1, id, roleInfo[r.roles[id]]?.name || "–", count])),
    });
    const more = r.centrality.length > CENTRALITY_PREVIEW ? h("div", { class: "block" },
      h("button", { type: "button", class: "link",
        onclick: () => { this.allCentral = !this.allCentral; this.render(); } },
      this.allCentral ? "Daha az göster" : `Tümünü göster (${r.centrality.length})`)) : null;
    return [top, more].filter(Boolean);
  }

  // ---- saved records ----------------------------------------------------------------
  savedView() {
    const routes = this.a.project.routes;
    if (!routes.length) {
      return [h("div", { class: "empty" }, h("h2", {}, "Kayıtlı rota yok"),
        h("p", {}, "Bir analiz yapıp “Rotayı kaydet” düğmesine basın. Kayıtlar burada karşılaştırılır."))];
    }
    const chart = chartBlock({
      id: "compare", title: "Kayıtlı rotaların karşılaştırması",
      note: "Her kaydın en kısa ağında kullanılan yol uzunluğu. Açmak için tıklayın.",
      graphic: () => bars(routes.map((route) => ({
        label: route.name, value: route.network_km, text: km(route.network_km),
        rest: Boolean(this.activeRoute) && route.stem !== this.activeRoute,
        tip: `${route.name}\nKullanılan yol: ${km(route.network_km, 2)}\n${route.links} bağlantı, ${route.zones} engel`,
        onClick: () => this.open(route.stem) }))),
      table: () => dataTable([["Rota", false], ["Engel", true], ["Yol km", true], ["En hızlı süre", true]],
        routes.map((x) => [x.name, x.zones, number(x.network_km, 2), duration(x.metrics.fastest?.minutes)])),
    });
    const list = h("ul", { class: "saved" }, routes.map((route) => h("li", {},
      h("span", { class: "name" }, route.name),
      h("button", { type: "button", "data-open": route.stem, onclick: () => this.open(route.stem) }, "Aç"),
      h("button", { type: "button", class: "danger", onclick: () => this.remove(route) }, "Sil"))));
    return [chart, list];
  }

  async save() {
    const name = await promptDialog("Rotayı kaydet", `Rota ${this.a.project.routes.length + 1}`, "Kaydet");
    if (!name) return;
    await this.a.app.attempt(async () => {
      const reply = await post("save-route", { slug: this.a.project.slug, name });
      this.a.project.routes = reply.routes;
      this.activeRoute = reply.stem;
      this.render();
      toast(`“${name}” kaydedildi. Aynı adla tekrar kaydederseniz güncellenir.`);
    });
  }

  async open(stem) {
    const a = this.a;
    await a.app.attempt(async () => {
      const { results, scenario } = await post("load-route", { slug: a.project.slug, stem });
      clearTimeout(a.runTimer);
      a.current = results;
      a.stale = false;
      this.activeRoute = stem;
      this.selectedLink = -1;
      this.alternatives = null;
      if (!results[this.metric]) this.metric = "shortest";
      const first = results.shortest || results.fastest;
      a.roles = { ...first.roles };
      const same = (s) => JSON.stringify([s.zones.map((z) => [z.lat, z.lon, z.radius_m, z.kind, z.factor]),
        s.traffic, s.avoid]);
      this.savedScenario = same(scenario) === same(a.scenario) ? null : scenario;
      a.points.search = "";
      a.renderBody();
      a.renderFooter();
      this.render();
      a.drawMap();
      a.app.map.fit(first.links.flatMap((l) => l.coords));
    });
  }

  useSaved() {
    this.a.scenario = this.savedScenario;
    this.savedScenario = null;
    this.a.zones.reset();
    this.a.modeChanged();
    this.a.scenarioChanged();
  }

  async remove(route) {
    if (!await confirmDialog("Kayıtlı rotayı sil", `“${route.name}” silinsin mi?`, "Sil")) return;
    await this.a.app.attempt(async () => {
      const reply = await post("delete-route", { slug: this.a.project.slug, stem: route.stem });
      this.a.project.routes = reply.routes;
      if (this.activeRoute === route.stem) this.activeRoute = "";
      this.render();
    });
  }

  async export(kind) {
    await this.a.app.attempt(async () => {
      const name = await exportFile({ kind, slug: this.a.project.slug });
      if (name) toast(`${name} kaydedildi.`);
    });
  }
}
