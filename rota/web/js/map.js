// Canvas map: project roads (offline), optional online tiles, download areas,
// routes and points. No external map library.
import { drawRisk, parseRisk } from "./risk-layer.js";
import { CELL, hideTip, roleInfo, SCALE, showTip, UNIT, ZONE_NAMES } from "./util.js";

const ROAD_WIDTH = [2.8, 2.3, 1.6, 1];
const ROAD_FROM_ZOOM = [2, 8, 9.8, 11.8];
const MIN_ZOOM = 2, MAX_ZOOM = 19;
const ROLE_FILL = {
  standard: "#1f6fd1", primary: "#c62f36", secondary: "#e8702a",
  tertiary: "#f2b90f", banned: "#7b46b8",
};
const DARK_LETTER = new Set(["secondary", "tertiary"]);
const RADIUS = { standard: 8.5, primary: 11.5, secondary: 10.5, tertiary: 9.5, banned: 9.5 };

// colour (CSS variable), width and dash of each kind of route line
const ROUTE_STYLES = {
  shortest: { colour: "--route-short", width: 5, dash: [] },
  fastest: { colour: "--route-fast", width: 3.6, dash: [9, 7] },
  "alt-a": { colour: "--route-short", width: 5.5, dash: [] },
  "alt-b": { colour: "--route-fast", width: 4.2, dash: [10, 6] },
  "alt-c": { colour: "--alt-c", width: 3.6, dash: [3, 6] },
  closed: { colour: "--route-closed", width: 3, dash: [2, 7] },
};
const perMetreAt = (lat, k) => (256 * k) / (40075016.7 * Math.cos((lat * Math.PI) / 180));

export function toWorld(lat, lon) {
  const s = Math.sin((Math.max(-85, Math.min(85, lat)) * Math.PI) / 180);
  return [((lon + 180) / 360) * 256, (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * 256];
}
export function toGeo(x, y) {
  return [(Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / 256))) * 180) / Math.PI,
    (x / 256) * 360 - 180];
}

function segmentDistance(p, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1];
  const length = dx * dx + dy * dy;
  const t = length ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length)) : 0;
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy);
}

export class MapView {
  constructor(element, tileUrl) {
    this.element = element;
    this.tileUrl = tileUrl;
    this.base = document.createElement("canvas");
    this.over = document.createElement("canvas");
    element.append(this.base, this.over);
    this.center = toWorld(39.92, 32.85);
    this.zoom = 10.5;
    this.online = false;
    this.roads = null;
    this.points = [];
    this.routes = [];
    this.areas = [];
    this.zones = [];
    this.selectedZone = -1;
    this.risk = {};                 // layer -> parsed risk data to draw
    this.highlight = "";
    this.placing = false;           // clicks place a disk instead of choosing points
    this.onClick = () => {};
    this.onPointMenu = () => {};
    this.onZoneDrag = () => {};
    this.onZoneClick = () => {};
    this.tiles = new Map();
    this.queue = [];
    this.loading = 0;
    this.dirty = { base: true, over: true };
    this.frame = 0;
    new ResizeObserver(() => this.resize()).observe(element);
    this.bindInput();
    this.resize();
  }

  // ---- content -----------------------------------------------------------
  setRoads(buffer) {
    this.roads = null;
    if (buffer) {
      const data = new Int32Array(buffer);
      let at = 0;
      const levels = data[at++];
      this.roads = [];
      for (let level = 0; level < levels; level++) {
        const cells = new Map();
        const lines = data[at++];
        for (let line = 0; line < lines; line++) {
          const count = data[at++];
          const cx = Math.floor(data[at] / SCALE / CELL), cy = Math.floor(data[at + 1] / SCALE / CELL);
          const key = `${cx}:${cy}`;
          let cell = cells.get(key);
          if (!cell) {
            cell = { x: cx * CELL, y: cy * CELL, path: new Path2D(),
              box: [Infinity, Infinity, -Infinity, -Infinity] };
            cells.set(key, cell);
          }
          for (let i = 0; i < count; i++) {
            const x = data[at++] / SCALE, y = data[at++] / SCALE;
            const px = (x - cell.x) * UNIT, py = (y - cell.y) * UNIT;
            if (i) cell.path.lineTo(px, py); else cell.path.moveTo(px, py);
            const b = cell.box;
            if (x < b[0]) b[0] = x;
            if (y < b[1]) b[1] = y;
            if (x > b[2]) b[2] = x;
            if (y > b[3]) b[3] = y;
          }
        }
        this.roads.push([...cells.values()]);
      }
    }
    this.draw(true);
  }

  setPoints(points) {
    this.points = points.map((p) => ({ ...p, world: toWorld(p.lat, p.lon) }));
    this.draw();
  }

  setZones(zones, selected) {
    this.zones = zones.map((z) => ({ ...z, world: toWorld(z.lat, z.lon) }));
    this.selectedZone = selected;
    this.draw();
  }

  setRisk(layer, buffer) {
    if (!buffer && !this.risk[layer]) return;
    if (!buffer) delete this.risk[layer];
    else if (this.risk[layer]?.buffer !== buffer) this.risk[layer] = parseRisk(buffer);
    else return;
    this.draw(true);
  }

  clearRisk() {
    this.risk = {};
    this.draw(true);
  }

  setRoutes(routes) {
    this.routes = routes.map((r) => {
      const world = r.coords.map(([a, b]) => toWorld(a, b));
      const xs = world.map((w) => w[0]), ys = world.map((w) => w[1]);
      const box = [Infinity, Infinity, -Infinity, -Infinity];
      for (let i = 0; i < world.length; i++) {
        box[0] = Math.min(box[0], xs[i]); box[1] = Math.min(box[1], ys[i]);
        box[2] = Math.max(box[2], xs[i]); box[3] = Math.max(box[3], ys[i]);
      }
      return { ...r, world, box };
    });
    this.draw();
  }

  /** Emphasise the route with this key ("" for none). */
  setHighlight(key) {
    if (this.highlight === key) return;
    this.highlight = key;
    this.draw();
  }
  setAreas(areas) { this.areas = areas; this.draw(); }
  setOnline(value) { this.online = value; this.draw(true); }
  themeChanged() { this.draw(true); }

  set placing(value) {
    this._placing = value;
    this.element.classList.toggle("placing", value);
  }
  get placing() { return this._placing; }

  fit(coords) {
    if (!coords.length) return;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const [lat, lon] of coords) {
      const [x, y] = toWorld(lat, lon);
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    }
    this.center = [(x0 + x1) / 2, (y0 + y1) / 2];
    const zoomX = Math.log2((this.width - 90) / Math.max(x1 - x0, 1e-9));
    const zoomY = Math.log2((this.height - 90) / Math.max(y1 - y0, 1e-9));
    this.zoom = Math.max(MIN_ZOOM, Math.min(15, zoomX, zoomY));
    this.viewChanged();
  }

  /** Is at least one of these places on screen? */
  shows(coords) {
    return coords.some(([lat, lon]) => {
      const [x, y] = this.screen(toWorld(lat, lon));
      return x >= 0 && y >= 0 && x <= this.width && y <= this.height;
    });
  }

  focus(lat, lon) {
    this.center = toWorld(lat, lon);
    this.zoom = Math.max(this.zoom, 13.5);
    this.viewChanged();
  }

  // ---- geometry ----------------------------------------------------------
  get k() { return 2 ** this.zoom; }
  screen([x, y]) {
    return [(x - this.center[0]) * this.k + this.width / 2,
      (y - this.center[1]) * this.k + this.height / 2];
  }
  world(x, y) {
    return [this.center[0] + (x - this.width / 2) / this.k,
      this.center[1] + (y - this.height / 2) / this.k];
  }
  zoomBy(delta, x = this.width / 2, y = this.height / 2) {
    const anchor = this.world(x, y);
    const zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, this.zoom + delta));
    const factor = 2 ** (this.zoom - zoom);
    this.center = [anchor[0] + (this.center[0] - anchor[0]) * factor,
      anchor[1] + (this.center[1] - anchor[1]) * factor];
    this.zoom = zoom;
    this.viewChanged();
  }
  viewChanged() { this.queue = []; this.draw(true); }

  resize() {
    this.width = Math.max(this.element.clientWidth, 100);
    this.height = Math.max(this.element.clientHeight, 100);
    this.ratio = window.devicePixelRatio || 1;
    for (const canvas of [this.base, this.over]) {
      canvas.width = Math.round(this.width * this.ratio);
      canvas.height = Math.round(this.height * this.ratio);
      canvas.style.width = `${this.width}px`;
      canvas.style.height = `${this.height}px`;
    }
    this.draw(true);
  }

  draw(base = false) {
    this.dirty.over = true;
    if (base) this.dirty.base = true;
    if (!this.frame) {
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        if (this.dirty.base) this.drawBase();
        if (this.dirty.over) this.drawOver();
        this.dirty = { base: false, over: false };
      });
    }
  }

  // ---- tiles -------------------------------------------------------------
  tile(z, x, y) {
    const key = `${z}/${x}/${y}`;
    const found = this.tiles.get(key);
    if (found?.ready) return found.image;
    if (!found || (found.failed && Date.now() - found.failed > 30000)) {
      if (!this.queue.some((q) => q.key === key)) this.queue.push({ key, z, x, y });
    }
    return null;
  }

  pump() {
    while (this.loading < 4 && this.queue.length) {
      const { key, z, x, y } = this.queue.shift();
      const entry = { image: new Image(), ready: false, failed: 0 };
      this.tiles.set(key, entry);
      this.loading++;
      entry.image.onload = () => { entry.ready = true; this.loading--; this.draw(true); this.pump(); };
      entry.image.onerror = () => { entry.failed = Date.now(); this.loading--; this.pump(); };
      entry.image.src = this.tileUrl(z, x, y);
      if (this.tiles.size > 400) this.tiles.delete(this.tiles.keys().next().value);
    }
  }

  // ---- drawing -----------------------------------------------------------
  css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

  drawBase() {
    const ctx = this.base.getContext("2d");
    ctx.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
    ctx.fillStyle = this.css("--map-bg");
    ctx.fillRect(0, 0, this.width, this.height);
    const [x0, y0] = this.world(0, 0), [x1, y1] = this.world(this.width, this.height);
    const found = [];
    let missing = !this.online;
    if (this.online) {
      const z = Math.max(0, Math.min(19, Math.round(this.zoom)));
      const n = 2 ** z, size = 256 / n;
      for (let tx = Math.floor(x0 / size); tx <= Math.floor(x1 / size); tx++) {
        for (let ty = Math.max(0, Math.floor(y0 / size)); ty <= Math.min(n - 1, Math.floor(y1 / size)); ty++) {
          const image = this.tile(z, ((tx % n) + n) % n, ty);
          if (image) found.push([image, tx * size, ty * size, size]);
          else missing = true;
        }
      }
      this.pump();
    }
    if (missing && this.roads) this.drawRoads(ctx, x0, y0, x1, y1);
    const dark = document.documentElement.dataset.theme === "dark";
    ctx.filter = dark ? "brightness(0.62) saturate(0.6)" : "saturate(0.6)";
    for (const [image, wx, wy, size] of found) {
      const [sx, sy] = this.screen([wx, wy]);
      ctx.drawImage(image, sx, sy, size * this.k + 0.6, size * this.k + 0.6);
    }
    ctx.filter = "none";
    drawRisk(ctx, this, x0, y0, x1, y1);
  }

  drawRoads(ctx, x0, y0, x1, y1) {
    const k = this.k, s = (k / UNIT) * this.ratio;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (let level = this.roads.length - 1; level >= 0; level--) {
      if (this.zoom < ROAD_FROM_ZOOM[level]) continue;
      ctx.strokeStyle = this.css(`--road-${level}`);
      ctx.lineWidth = ROAD_WIDTH[level] * (UNIT / k);
      for (const cell of this.roads[level]) {
        const b = cell.box;
        if (b[2] < x0 || b[0] > x1 || b[3] < y0 || b[1] > y1) continue;
        const [ox, oy] = this.screen([cell.x, cell.y]);
        ctx.setTransform(s, 0, 0, s, ox * this.ratio, oy * this.ratio);
        ctx.stroke(cell.path);
      }
    }
    ctx.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
  }

  drawOver() {
    const ctx = this.over.getContext("2d");
    ctx.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
    ctx.clearRect(0, 0, this.width, this.height);
    this.drawAreas(ctx);
    this.drawZones(ctx);
    this.drawRoutes(ctx);
    this.drawPoints(ctx);
    this.drawZoneHandles(ctx);
    this.drawScale(ctx);
  }

  drawAreas(ctx) {
    const styles = {
      planned: ["rgba(31,111,209,.08)", "#1f6fd1"], cached: ["rgba(17,118,60,.22)", "#11763c"],
      done: ["rgba(17,118,60,.30)", "#11763c"], active: ["rgba(242,185,15,.50)", "#a87f00"],
      failed: ["rgba(198,47,54,.38)", "#c62f36"], split: ["rgba(242,185,15,.15)", "#a87f00"],
    };
    for (const area of this.areas) {
      const [south, west, north, east] = area.bbox;
      const [ax, ay] = this.screen(toWorld(north, west)), [bx, by] = this.screen(toWorld(south, east));
      const [fill, stroke] = styles[area.state] || styles.planned;
      ctx.fillStyle = fill;
      ctx.strokeStyle = stroke;
      ctx.lineWidth = 1;
      ctx.fillRect(ax + 1, ay + 1, bx - ax - 2, by - ay - 2);
      ctx.strokeRect(ax + 1, ay + 1, bx - ax - 2, by - ay - 2);
    }
  }

  drawZones(ctx) {
    this.zones.forEach((zone, index) => {
      const [x, y] = this.screen(zone.world);
      const r = Math.max(3, zone.radius_m * perMetreAt(zone.lat, this.k));
      if (x + r < 0 || y + r < 0 || x - r > this.width || y - r > this.height) return;
      const block = zone.kind === "block";
      ctx.save();
      ctx.beginPath();
      ctx.arc(x, y, r, 0, 2 * Math.PI);
      ctx.fillStyle = block ? "rgba(32,34,40,.26)" : "rgba(242,185,15,.24)";
      ctx.fill();
      if (block) {                      // hatching: closed, not merely coloured
        ctx.save();
        ctx.clip();
        ctx.beginPath();
        const left = Math.max(x - r, -10), right = Math.min(x + r, this.width + 10);
        const top = Math.max(y - r, -10), bottom = Math.min(y + r, this.height + 10);
        const first = left - ((left - x) % 11) - (bottom - top);
        for (let at = first; at < right + 11; at += 11) {
          ctx.moveTo(at, bottom);
          ctx.lineTo(at + (bottom - top), top);
        }
        ctx.strokeStyle = "rgba(32,34,40,.42)";
        ctx.lineWidth = 2;
        ctx.stroke();
        ctx.restore();
        ctx.beginPath();
        ctx.arc(x, y, r, 0, 2 * Math.PI);
      }
      ctx.setLineDash(block ? [] : [6, 4]);
      const chosen = index === this.selectedZone;
      ctx.strokeStyle = chosen ? this.css("--accent") : block ? "#202228" : "#8a6700";
      ctx.lineWidth = chosen ? 3.5 : 2;
      ctx.stroke();
      ctx.restore();
    });
  }

  /** The centre mark of each disk, drawn on top: drag it to move the disk. */
  drawZoneHandles(ctx) {
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    this.zones.forEach((zone, index) => {
      const [x, y] = this.screen(zone.world);
      if (x < -20 || y < -20 || x > this.width + 20 || y > this.height + 20) return;
      const block = zone.kind === "block";
      ctx.beginPath();
      ctx.rect(x - 9, y - 9, 18, 18);
      ctx.fillStyle = block ? "#202228" : "#f2b90f";
      ctx.fill();
      ctx.strokeStyle = index === this.selectedZone ? this.css("--accent") : "#ffffff";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.fillStyle = block ? "#ffffff" : "#17110c";
      ctx.font = "700 12px system-ui, sans-serif";
      ctx.fillText(block ? "✕" : "!", x, y + 0.5);
    });
  }

  drawRoutes(ctx) {
    const casing = this.css("--route-casing"), accent = this.css("--accent");
    const lit = Boolean(this.highlight);
    const trace = (item) => {
      ctx.beginPath();
      item.world.forEach((w, i) => {
        const [x, y] = this.screen(w);
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      });
    };
    const stroke = (item, width, colour, alpha, dash = []) => {
      ctx.globalAlpha = alpha;
      ctx.strokeStyle = colour;
      ctx.lineWidth = width;
      ctx.setLineDash(dash);
      trace(item);
      ctx.stroke();
    };
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    // white edges first, then each kind of line in the order given
    for (const r of this.routes) {
      stroke(r, ROUTE_STYLES[r.style].width + 3.5, casing, lit ? 0.3 : r.style === "fastest" ? 0.55 : 0.9);
    }
    for (const r of this.routes) {
      const style = ROUTE_STYLES[r.style];
      stroke(r, style.width, this.css(style.colour), lit ? 0.3 : 1, style.dash);
    }
    const chosen = this.routes.find((r) => r.key === this.highlight);
    if (chosen) {
      stroke(chosen, 11, casing, 1);
      stroke(chosen, 7, accent, 1);
    }
    ctx.setLineDash([]);
    ctx.globalAlpha = 1;
    this.drawRouteLabels(ctx);
  }

  drawRouteLabels(ctx) {
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const r of this.routes) {
      if (!r.label) continue;
      // each label at a different share of its route, so shared stretches stay readable
      const share = { A: 0.5, B: 0.35, C: 0.65 }[r.label];
      const [x, y] = this.screen(r.world[Math.floor((r.world.length - 1) * share)]);
      ctx.beginPath();
      ctx.arc(x, y, 11, 0, 2 * Math.PI);
      ctx.fillStyle = this.css(ROUTE_STYLES[r.style].colour);
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
      ctx.fillStyle = "#ffffff";
      ctx.font = "700 12px system-ui, sans-serif";
      ctx.fillText(r.label, x, y + 0.5);
    }
  }

  drawPoints(ctx) {
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const order = [...this.points].sort((a, b) => Number(Boolean(a.role)) - Number(Boolean(b.role)));
    for (const p of order) {
      const [x, y] = this.screen(p.world);
      if (x < -40 || y < -40 || x > this.width + 40 || y > this.height + 40) continue;
      if (p.role === "banned") {           // the blocked radius, to scale
        const metres = 200;                 // BANNED_RADIUS_M in rota/config.py
        ctx.beginPath();
        ctx.arc(x, y, metres * perMetreAt(p.lat, this.k), 0, 2 * Math.PI);
        ctx.fillStyle = "rgba(123,70,184,.18)";
        ctx.fill();
        ctx.setLineDash([4, 3]);
        ctx.strokeStyle = ROLE_FILL.banned;
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.setLineDash([]);
      }
      const radius = p.role ? RADIUS[p.role] : 5;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, 2 * Math.PI);
      ctx.fillStyle = p.role ? ROLE_FILL[p.role] : "#ffffff";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = p.role ? "#ffffff" : "#1f6fd1";
      ctx.stroke();
      if (p.role) {                         // the letter identifies the role without colour
        ctx.fillStyle = DARK_LETTER.has(p.role) ? "#17110c" : "#ffffff";
        ctx.font = "700 10.5px system-ui, sans-serif";
        ctx.fillText(roleInfo[p.role].letter, x, y + 0.5);
      }
      if (p.role && this.zoom >= 12.8) {
        ctx.font = "600 12px system-ui, sans-serif";
        ctx.lineWidth = 3.5;
        ctx.strokeStyle = "rgba(255,255,255,.95)";
        ctx.strokeText(p.id, x, y - radius - 9);
        ctx.fillStyle = "#17222b";
        ctx.fillText(p.id, x, y - radius - 9);
      }
    }
  }

  drawScale(ctx) {
    const lat = toGeo(...this.center)[0];
    const metresPerPixel = (40075016.7 * Math.cos((lat * Math.PI) / 180)) / (256 * this.k);
    const target = metresPerPixel * 110;
    const power = 10 ** Math.floor(Math.log10(target));
    const length = [5, 2, 1].map((m) => m * power).find((v) => v <= target) || power;
    const pixels = length / metresPerPixel;
    const y = this.height - 12;
    const label = length >= 1000 ? `${length / 1000} km` : `${length} m`;
    ctx.fillStyle = "rgba(255,255,255,.88)";
    ctx.fillRect(8, y - 18, Math.max(pixels + 12, 52), 24);
    ctx.strokeStyle = "#17222b";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(14, y - 4); ctx.lineTo(14, y); ctx.lineTo(14 + pixels, y); ctx.lineTo(14 + pixels, y - 4);
    ctx.stroke();
    ctx.fillStyle = "#17222b";
    ctx.font = "11px system-ui, sans-serif";
    ctx.textAlign = "left";
    ctx.fillText(label, 14, y - 10);
    ctx.textAlign = "center";
  }

  // ---- input -------------------------------------------------------------
  zoneAt(x, y) {
    for (let i = this.zones.length - 1; i >= 0; i--) {
      const [px, py] = this.screen(this.zones[i].world);
      if (Math.abs(px - x) <= 11 && Math.abs(py - y) <= 11) return i;
    }
    return -1;
  }

  hit(x, y) {
    const zone = this.zoneAt(x, y);
    if (zone >= 0) return { zone };
    for (let i = this.points.length - 1; i >= 0; i--) {
      const [px, py] = this.screen(this.points[i].world);
      if (Math.hypot(px - x, py - y) <= (this.points[i].role ? 13 : 9)) return { point: this.points[i] };
    }
    const w = this.world(x, y), reach = 7 / this.k;
    for (let i = this.routes.length - 1; i >= 0; i--) {
      const { world, box } = this.routes[i];
      if (w[0] < box[0] - reach || w[0] > box[2] + reach || w[1] < box[1] - reach || w[1] > box[3] + reach) continue;
      for (let j = 1; j < world.length; j++) {
        if (segmentDistance(w, world[j - 1], world[j]) <= reach) return { route: i };
      }
    }
    return null;
  }

  bindInput() {
    const element = this.element;
    let start = null, last = null, dragged = false, hovered = "", zone = -1;
    const local = (e) => {
      const box = element.getBoundingClientRect();
      return [e.clientX - box.left, e.clientY - box.top];
    };
    element.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      start = last = local(e);
      dragged = false;
      zone = this.zoneAt(...start);
      element.setPointerCapture(e.pointerId);
    });
    element.addEventListener("pointermove", (e) => {
      const at = local(e);
      if (start) {
        if (Math.hypot(at[0] - start[0], at[1] - start[1]) > 4) dragged = true;
        if (dragged && zone >= 0) {
          hideTip();
          this.onZoneDrag(zone, ...toGeo(...this.world(...at)), false);
        } else if (dragged) {
          element.classList.add("dragging");
          hideTip();
          this.center = [this.center[0] - (at[0] - last[0]) / this.k,
            this.center[1] - (at[1] - last[1]) / this.k];
          last = at;
          this.viewChanged();
        }
        return;
      }
      const found = this.hit(...at);
      element.classList.toggle("pointing", Boolean(found?.point) && !this.placing);
      element.classList.toggle("moving", found?.zone !== undefined);
      const route = found?.route === undefined ? "" : this.routes[found.route].key || "";
      if (route !== hovered) { hovered = route; this.setHighlight(route); }
      if (found?.zone !== undefined) {
        const z = this.zones[found.zone];
        showTip(`${z.name || ZONE_NAMES[z.kind]}\nYarıçap ${Math.round(z.radius_m)} m\nTaşımak için sürükleyin`, e.clientX, e.clientY);
      } else if (found?.point) {
        const p = found.point;
        showTip(p.role ? `${p.id}\n${roleInfo[p.role].name}` : p.id, e.clientX, e.clientY);
      } else if (found && this.routes[found.route].tip) showTip(this.routes[found.route].tip, e.clientX, e.clientY);
      else hideTip();
    });
    element.addEventListener("pointerup", (e) => {
      if (!start) return;
      element.classList.remove("dragging");
      const at = local(e);
      if (zone >= 0) {
        if (dragged) this.onZoneDrag(zone, ...toGeo(...this.world(...at)), true);
        else this.onZoneClick(zone);
      } else if (!dragged) {
        const found = this.hit(...at);
        this.onClick(...toGeo(...this.world(...at)), found?.point?.id);
      }
      start = null;
      zone = -1;
    });
    element.addEventListener("pointercancel", () => {
      if (zone >= 0 && dragged) this.onZoneDrag(zone, ...toGeo(...this.world(...last)), true);
      start = null;
      zone = -1;
      element.classList.remove("dragging");
    });
    element.addEventListener("pointerleave", () => {
      hideTip();
      if (hovered) { hovered = ""; this.setHighlight(""); }
    });
    element.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      const found = this.hit(...local(e));
      if (found?.point) this.onPointMenu(found.point.id);
    });
    element.addEventListener("wheel", (e) => {
      e.preventDefault();
      const step = Math.max(-1, Math.min(1, -e.deltaY * (e.deltaMode ? 0.05 : 0.0025)));
      this.zoomBy(step, ...local(e));
    }, { passive: false });
    element.addEventListener("dblclick", (e) => {
      if (!this.hit(...local(e)) && !this.addingPoints && !this.placing) this.zoomBy(1, ...local(e));
    });
    element.addEventListener("keydown", (e) => {
      const pan = { ArrowLeft: [-60, 0], ArrowRight: [60, 0], ArrowUp: [0, -60], ArrowDown: [0, 60] }[e.key];
      if (pan) {
        this.center = [this.center[0] + pan[0] / this.k, this.center[1] + pan[1] / this.k];
        this.viewChanged();
      } else if (e.key === "+" || e.key === "=") this.zoomBy(0.5);
      else if (e.key === "-") this.zoomBy(-0.5);
      else return;
      e.preventDefault();
    });
  }
}
