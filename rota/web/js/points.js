// Left panel, "Noktalar": which points take part and with which role.
import { badge, h, nextRole, ROLES } from "./util.js";

export class PointsPanel {
  constructor(analysis) {
    this.a = analysis;
    this.search = "";
    this.visible = [];
  }

  render(body) {
    const search = h("input", { type: "search", class: "full", id: "point-search",
      placeholder: "Nokta ara (örn. Kızılay)", "aria-label": "Nokta ara" });
    search.value = this.search;
    search.addEventListener("input", () => { this.search = search.value; this.renderList(); });
    this.brushBox = h("div", { class: "brushes", role: "group", "aria-label": "Tıklama biçimi" });
    this.list = h("ul", { class: "points" });
    body.replaceChildren(
      h("div", { class: "block" },
        h("p", { class: "muted" }, "Haritada noktaya her tıklayışta rol sırayla değişir. Sağ tık seçimi kaldırır."),
        this.brushBox,
        h("details", {}, h("summary", {}, "Roller nasıl çalışır?"),
          h("p", {}, "Yalnızca standart noktalar seçiliyse hepsi en iyi toplam ağla bağlanır."),
          h("p", {}, "Öncelik varsa: standart noktalar en yakın üçüncüle, üçüncüller en yakın ikincile, ikinciller en yakın birincile bağlanır. Eksik basamak atlanır; en üst basamak kendi arasında bağlanır."),
          h("p", {}, "Yasaklı noktanın 200 m çevresindeki yollar kullanılmaz. Farklı boyutta kapatmalar için “Engeller” bölümünü kullanın."))),
      h("div", { class: "block" },
        h("div", { class: "row" },
          h("button", { type: "button", id: "select-all", onclick: () => this.selectAll() }, "Tümünü seç"),
          h("button", { type: "button", id: "select-visible", title: "Seçili rolü listede görünen noktalara verir",
            onclick: () => this.selectVisible() }, "Listeye uygula"),
          h("button", { type: "button", id: "clear-roles", onclick: () => this.a.clearRoles() }, "Temizle")),
        search),
      this.list);
    this.refresh();
  }

  refresh() {
    if (!this.brushBox?.isConnected) return;
    const counts = {};
    for (const role of Object.values(this.a.roles)) counts[role] = (counts[role] || 0) + 1;
    const brush = (key, mark, name, count) => h("button", {
      type: "button", class: "brush", "data-brush": key, "aria-pressed": String(this.a.brush === key),
      onclick: () => { this.a.brush = key; this.refresh(); },
    }, mark, name, h("span", { class: "count num" }, String(count || "")));
    this.brushBox.replaceChildren(
      brush("cycle", h("span", { class: "badge cycle", "aria-hidden": "true" }, "↻"), "Sırayla"),
      ...ROLES.map((role) => brush(role.key, badge(role.key), role.name, counts[role.key])));
    this.renderList();
  }

  renderList() {
    const needle = this.search.toLocaleLowerCase("tr");
    this.visible = this.a.project.points.filter((p) => p.id.toLocaleLowerCase("tr").includes(needle));
    const scroller = this.list.closest(".grow");
    const scroll = scroller?.scrollTop || 0;
    this.list.replaceChildren(...this.visible.map((point) => h("li", { "data-point": point.id },
      h("button", { type: "button", class: "name", title: `${point.id}: haritada göster`,
        onclick: () => this.a.app.map.focus(point.lat, point.lon) }, point.id),
      ROLES.map((role) => h("button", {
        type: "button", class: "role", "data-role": role.key, title: role.name,
        "aria-label": `${point.id}: ${role.name}`,
        "aria-pressed": String(this.a.roles[point.id] === role.key),
        onclick: () => this.toggle(point.id, role.key),
      }, role.letter)))));
    if (!this.visible.length) this.list.append(h("li", { class: "muted" }, "Aramaya uyan nokta yok."));
    if (scroller) scroller.scrollTop = scroll;
  }

  /** A click on a point on the map. */
  clicked(id) {
    if (this.a.brush === "cycle") this.set(id, nextRole(this.a.roles[id]));
    else this.toggle(id, this.a.brush);
  }

  toggle(id, role) { this.set(id, this.a.roles[id] === role ? undefined : role); }

  set(id, role) {
    if (role) this.a.roles[id] = role; else delete this.a.roles[id];
    this.a.rolesChanged();
  }

  /** Every point takes part; roles already chosen stay. */
  selectAll() {
    for (const p of this.a.project.points) this.a.roles[p.id] ||= "standard";
    this.a.rolesChanged();
  }

  selectVisible() {
    const role = this.a.brush === "cycle" ? "standard" : this.a.brush;
    for (const p of this.visible) this.a.roles[p.id] = role;
    this.a.rolesChanged();
  }
}
