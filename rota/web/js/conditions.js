// Left panel, "Koşullar": traffic assumption, risk data and what routes should avoid.
import { pickFile, post } from "./api.js";
import { confirmDialog, h, km, LAYERS, layerInfo, number, toast } from "./util.js";

const TRAFFIC = [["free", "Akıcı"], ["busy", "Yoğun"], ["jam", "Sıkışık"]];

export class ConditionsPanel {
  constructor(analysis) {
    this.a = analysis;
    this.importLayer = "flood";
  }

  render(body) {
    this.body = body;
    const scenario = this.a.scenario;
    const traffic = h("div", { class: "segmented", role: "group", "aria-label": "Trafik durumu" },
      TRAFFIC.map(([key, label]) => h("button", {
        type: "button", "data-traffic": key, "aria-pressed": String(scenario.traffic === key),
        onclick: () => { scenario.traffic = key; this.a.scenarioChanged(); },
      }, label)));
    body.replaceChildren(
      h("div", { class: "block" }, h("h3", {}, "Trafik durumu"), traffic,
        h("p", { class: "muted" }, "Süreler yol türü ve hız sınırından tahmin edilir; canlı trafik verisi değildir. Tek yön ve dönüş yasakları hesaba katılmaz.")),
      h("div", { class: "block" }, h("h3", {}, "Rotalar kaçınsın"),
        LAYERS.map((layer) => this.avoidRow(layer)),
        h("p", { class: "muted" }, "Başka yol yoksa riskli kesim yine kullanılır.")),
      this.riskBlock());
  }

  avoidRow(layer) {
    const length = this.a.risk?.road_km?.[layer.key] || 0;
    const box = h("input", { type: "checkbox", id: `avoid-${layer.key}` });
    box.checked = this.a.scenario.avoid.includes(layer.key);
    box.disabled = !length && !box.checked;
    box.addEventListener("change", () => {
      const avoid = new Set(this.a.scenario.avoid);
      if (box.checked) avoid.add(layer.key); else avoid.delete(layer.key);
      this.a.scenario.avoid = LAYERS.map((l) => l.key).filter((k) => avoid.has(k));
      if (box.checked) this.a.layers.show(layer.key);
      this.a.scenarioChanged();
    });
    return h("label", { class: "switch spread" }, box, h("i", { class: `risk-key ${layer.key}` }),
      h("span", {}, layer.name),
      h("span", { class: "muted num" }, length ? `${km(length, 0)} yol` : "veri yok"));
  }

  riskBlock() {
    const risk = this.a.risk;
    const data = risk?.data;
    const busy = this.a.app.busy || !this.a.ready;
    const select = h("select", { id: "import-layer", "aria-label": "İçe aktarılacak risk türü" },
      LAYERS.map((l) => h("option", { value: l.key }, l.name)));
    select.value = this.importLayer;
    select.addEventListener("change", () => { this.importLayer = select.value; });
    const imports = data?.imports || [];
    return h("div", { class: "block" }, h("h3", {}, "Risk verisi"), ...[
      risk?.problem ? h("p", { class: "warn-text" }, risk.problem) : null,
      data?.downloaded ? this.facts(data) : h("p", {}, "Bu proje için orman, su yatağı, yükseklik ve bina verisi indirilmedi. Köprü ve tüneller yine de işaretlenir."),
      risk?.outdated ? h("p", { class: "warn-text" }, "Proje alanı büyümüş; risk verisi tamamını kapsamıyor. Güncelleyin.") : null,
      risk && !risk.detailed ? h("p", { class: "warn-text" }, "Bu projenin yol verisi eski: köprü, tünel ve hız sınırı bilgisi yok. Oluşturucu bölümünde yeniden indirin.") : null,
      h("div", { class: "row" },
        h("button", { type: "button", id: "risk-download", disabled: busy,
          onclick: () => this.download(Boolean(data?.downloaded)) },
        data?.downloaded ? "Güncelle (yeniden indir)" : "Risk verisini indir")),
      h("h4", {}, "Resmî veri ekle"),
      h("p", { class: "muted" }, "Kurumlardan alınan tehlike haritalarını GeoJSON (enlem-boylam, WGS 84) olarak ekleyebilirsiniz."),
      h("div", { class: "row" }, select,
        h("button", { type: "button", id: "risk-import", disabled: busy, onclick: () => this.importFile() }, "GeoJSON seç")),
      imports.length ? h("ul", { class: "imports" }, imports.map((i) =>
        h("li", {}, h("i", { class: `risk-key ${i.layer}` }), `${i.name} (${layerInfo[i.layer]?.name || i.layer})`))) : null,
      imports.length ? h("button", { type: "button", class: "link danger", disabled: busy,
        onclick: () => this.clearImports() }, "Eklenen dosyaları kaldır") : null,
      h("p", { class: "caveat" }, "Açık verilere dayalı bir ön taramadır, resmî tehlike haritası değildir. İşaretsiz bir yer güvenli demek değildir."),
    ].filter(Boolean));
  }

  /** What was actually found, so the user can judge how much to trust a layer. */
  facts(data) {
    const s = data.stats;
    const share = s.buildings_total ? (100 * s.buildings_dated) / s.buildings_total : 0;
    const row = (label, value) => [h("dt", {}, label), h("dd", { class: "num" }, value)];
    return h("dl", { class: "facts" },
      row("İndirme tarihi", new Date(data.downloaded).toLocaleDateString("tr-TR")),
      row("Orman ve çalılık alanı", number(s.forest_areas || 0, 0)),
      row("Su yatağı parçası", number(s.waterways || 0, 0)),
      row("Yükseklik verisi", s.terrain === "ok" ? "Var" : "İndirilemedi"),
      row("Haritadaki bina", number(s.buildings_total || 0, 0)),
      row("Yapım yılı bilinen", `${number(s.buildings_dated || 0, 0)} (%${number(share, share < 1 ? 2 : 0)})`),
      row("2000 öncesi", number(s.buildings_old || 0, 0)),
      row("Yılı bilinmeyen, 8+ katlı", number(s.buildings_tall_undated || 0, 0)));
  }

  refresh() {
    if (this.body?.isConnected && this.a.leftTab === "conditions") this.render(this.body);
  }

  async finish(output, message) {
    if (!output || this.a.project?.slug !== output.slug) return;
    await this.a.setRisk(output.risk);
    if (output.warning) toast(output.warning, "error"); else toast(message);
  }

  async download(refresh) {
    const slug = this.a.project.slug;
    if (refresh && !await confirmDialog("Risk verisini güncelle",
      "Risk verisi internetten yeniden indirilsin mi?", "Yeniden indir")) return;
    const output = await this.a.app.runTask(() => post("risk-download", { slug, refresh }));
    await this.finish(output, "Risk verisi hazır.");
  }

  async importFile() {
    const slug = this.a.project.slug, layer = this.importLayer;
    await this.a.app.attempt(async () => {
      const file = await pickFile("geojson", ".geojson,.json");
      if (!file) return;
      const output = await this.a.app.runTask(() => post("risk-import", { slug, layer, file }));
      if (output) this.a.layers.show(layer);
      await this.finish(output, "Dosya eklendi.");
    });
  }

  async clearImports() {
    const slug = this.a.project.slug;
    if (!await confirmDialog("Eklenen dosyaları kaldır", "İçe aktarılan risk verileri silinsin mi?", "Kaldır")) return;
    const output = await this.a.app.runTask(() => post("risk-clear-imports", { slug }));
    await this.finish(output, "Eklenen dosyalar kaldırıldı.");
  }
}
