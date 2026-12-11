"""Everything the interface can ask for, as plain Python (no web or window code)."""
import csv
import io
import threading
from dataclasses import asdict
from pathlib import Path

from .. import __version__, config, pipeline, routing
from ..coverage import plan_tiles
from ..download import group_tiles
from ..errors import Cancelled, DownloadError, ProjectError, RotaError
from ..hazards.data import HazardData, import_geojson
from ..hazards.index import index_roads
from ..hazards.osm import is_building_risk
from ..models import COVERAGES, Point, Project, parse_points_csv, validate_points
from ..sample_ankara import ANKARA
from ..scenario import LAYER_NAMES, LAYERS, Scenario
from ..storage import ProjectStore, slugify
from .roads import encode_layer, encode_roads
from .tasks import TaskManager

MANY_TILES = 250


class Loaded:
    """The open project's road network with everything derived from it."""

    def __init__(self, slug, net, roads):
        self.slug, self.net, self.roads = slug, net, roads
        self.hazards = None         # HazardData or None
        self.risk = {}              # layer -> {edge index: metres at risk}
        self.layers = {}            # layer -> packed map data, built on demand
        self.problem = ""


def _points(raw) -> list:
    try:
        return [Point(str(p["id"]).strip(), float(p["lat"]), float(p["lon"])) for p in raw]
    except (KeyError, TypeError, ValueError) as exc:
        raise RotaError("Nokta listesinde geçersiz bir satır var.") from exc


def _csv_text(rows) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    for row in rows:                    # keep spreadsheets from reading text as formulas
        writer.writerow([f"'{v}" if isinstance(v, str) and v[:1] in "=+@" else v
                         for v in row])
    return "﻿" + out.getvalue()


class AppService:
    def __init__(self, root, settings=None, client_factory=pipeline.make_client,
                 terrain_factory=pipeline.make_terrain):
        self.root = Path(root)
        self.settings = settings or config.load_settings(self.root)
        self.store = ProjectStore(self.root)
        self.tasks = TaskManager()
        self.client_factory = client_factory
        self.terrain_factory = terrain_factory
        self._lock = threading.Lock()
        self._network = None                # Loaded
        self._results = {}                  # slug -> ({metric: RouteResult}, Scenario)

    # ---- reading ------------------------------------------------------------
    def state(self) -> dict:
        projects = [{"slug": p.slug, "name": p.name, "points": len(p.points),
                     "has_graph": self.store.has_graph(p.slug), "source": p.source}
                    for p in self.store.list()]
        return {"version": __version__, "projects": projects,
                "settings": {"online_tiles": bool(self.settings.get("online_tiles", True)),
                             "theme": self.settings.get("theme", "light"),
                             "last_project": self.settings.get("last_project", "")},
                "data_dir": str(self.root)}

    def project(self, slug: str) -> dict:
        project = self._load(slug)
        return {"slug": project.slug, "name": project.name, "coverage": project.coverage,
                "source": project.source, "has_graph": self.store.has_graph(slug),
                "points": [asdict(p) for p in project.points],
                "scenario": self.store.load_scenario(slug).to_dict(),
                "routes": self.routes(slug)}

    def routes(self, slug: str) -> list:
        out = []
        for stem, name in self.store.list_routes(slug):
            try:
                results, scenario = self.store.load_saved(slug, stem)
            except RotaError:
                continue
            first = next(iter(results.values()))
            out.append({"stem": stem, "name": name, "links": len(first.links),
                        "total_km": first.total_km, "network_km": first.network_km,
                        "zones": len(scenario.zones),
                        "metrics": {m: {"network_km": r.network_km, "minutes": r.minutes}
                                    for m, r in results.items()}})
        return out

    def _load(self, slug) -> Project:
        slug = str(slug or "")
        # a slug is one plain folder name: nothing that could leave the projects folder
        if not slug or slug in (".", "..") or any(c in slug for c in "/\\:"):
            raise ProjectError("Geçersiz proje.")
        return self.store.load(slug)

    def _loaded(self, slug) -> Loaded:
        with self._lock:
            loaded = self._network
        if not loaded or loaded.slug != slug:
            raise RotaError("Önce projenin yol ağı yüklenmeli.")
        return loaded

    def roads(self, slug: str) -> bytes:
        return self._loaded(slug).roads

    def layer(self, slug: str, layer: str) -> bytes:
        """Map data of one risk layer: areas, affected roads and risky buildings."""
        if layer not in LAYERS:
            raise RotaError("Geçersiz risk türü.")
        loaded = self._loaded(slug)
        packed = loaded.layers.get(layer)
        if packed is None:
            data = loaded.hazards
            rects = data.cells(layer).rects() if data else ()
            if layer == "quake" and data:       # buildings are shown as points, not areas
                imported = [i["cells"] for i in data.imports if i["layer"] == layer]
                rects = [r for cells in imported for r in cells.rects()]
            lines = [loaded.net.edges[i].coords for i in loaded.risk.get(layer, {})]
            points = [(a, b) for a, b, year, levels in data.buildings
                      if is_building_risk(year, levels)] if layer == "quake" and data else []
            packed = loaded.layers[layer] = encode_layer(rects, lines, points)
        return packed

    def _risk_summary(self, loaded: Loaded, project) -> dict:
        data = loaded.hazards
        outdated = False
        if data and "tiles" in data.stats:
            needed = {t.key for t in plan_tiles(project.points, project.coverage)}
            outdated = not needed <= set(data.stats["tiles"])
        summary = data.summary() if data else None
        if summary:
            summary["stats"] = {k: v for k, v in summary["stats"].items() if k != "tiles"}
        return {"data": summary, "outdated": outdated, "problem": loaded.problem,
                "detailed": loaded.net.detailed,
                "road_km": {layer: sum(loaded.risk.get(layer, {}).values()) / 1000.0
                            for layer in LAYERS}}

    # ---- background work ----------------------------------------------------
    def _read_risk(self, loaded: Loaded, cancel=None):
        loaded.hazards, loaded.problem, loaded.layers = None, "", {}
        try:
            loaded.hazards = self.store.load_hazards(loaded.slug)
        except ProjectError as exc:
            loaded.problem = str(exc)
        loaded.risk = index_roads(loaded.net, loaded.hazards, cancel)

    def _load_network(self, project, progress, cancel) -> Loaded:
        net = pipeline.open_network(self.store, project, progress, cancel)
        progress(0, 0, "Harita ve risk katmanları hazırlanıyor...")
        loaded = Loaded(project.slug, net, encode_roads(net))
        self._read_risk(loaded, cancel)
        with self._lock:
            self._network = loaded
        return loaded

    def open(self, slug: str) -> dict:
        project = self._load(slug)

        def work(progress, cancel, on_tile):
            loaded = self._load_network(project, progress, cancel)
            net = loaded.net
            return {"slug": slug, "nodes": len(net.nodes), "edges": len(net.edges),
                    "road_km": sum(e.length for e in net.edges) / 1000.0,
                    "risk": self._risk_summary(loaded, project)}

        return {"task": self.tasks.start("open", work)}

    def save_scenario(self, slug: str, scenario) -> dict:
        self._load(slug)
        self.store.save_scenario(slug, Scenario.from_dict(scenario))
        return {}

    def compute(self, slug: str, roles: dict, scenario=None) -> dict:
        project = self._load(slug)
        loaded = self._loaded(slug)
        scenario = Scenario.from_dict(scenario)

        def work(progress, cancel, on_tile):
            results = routing.compute_all(loaded.net, project.points, dict(roles), progress,
                                          cancel, scenario=scenario, risk=loaded.risk)
            self._results[slug] = (results, scenario)
            return {"slug": slug, "results": {m: r.to_dict() for m, r in results.items()}}

        return {"task": self.tasks.start("compute", work)}

    def alternatives(self, slug, origin, destination, metric="shortest", scenario=None,
                     roles=None) -> dict:
        project = self._load(slug)
        loaded = self._loaded(slug)
        scenario = Scenario.from_dict(scenario)
        points = {p.id: p for p in project.points}
        if origin not in points or destination not in points:
            raise RotaError("Başlangıç ve bitiş noktasını seçin.")
        if metric not in routing.METRICS:
            raise RotaError("Geçersiz rota türü.")
        banned = [(points[p].lat, points[p].lon) for p, role in dict(roles or {}).items()
                  if role == routing.BANNED and p in points
                  and p not in (origin, destination)]

        def work(progress, cancel, on_tile):
            return {"slug": slug, **routing.alternatives(
                loaded.net, points[origin], points[destination], metric, scenario,
                loaded.risk, banned, progress=progress, cancel=cancel)}

        return {"task": self.tasks.start("alternatives", work)}

    # ---- risk data -----------------------------------------------------------
    def _download_risk(self, project, net, refresh, progress, cancel, on_tile) -> str:
        """Returns a warning text ("" when everything arrived)."""
        data = pipeline.build_risk(
            self.store, project, net, self.client_factory(self.settings),
            self.terrain_factory(self.store, self.settings),
            progress, cancel, refresh, on_tile)
        data.stats["tiles"] = [t.key for t in plan_tiles(project.points, project.coverage)]
        self.store.save_hazards(project.slug, data)
        if data.stats.get("terrain") == "failed":
            return ("Yükseklik verisi indirilemedi; taşkın taraması yapılamadı. Diğer "
                    "risk verileri kaydedildi. Sonra yeniden deneyebilirsiniz.")
        return ""

    def risk_download(self, slug, refresh=False) -> dict:
        project = self._load(slug)

        def work(progress, cancel, on_tile):
            with self._lock:
                loaded = self._network
            if not loaded or loaded.slug != slug:
                loaded = self._load_network(project, progress, cancel)
            warning = self._download_risk(project, loaded.net, bool(refresh), progress,
                                          cancel, on_tile)
            progress(0, 0, "Riskli yollar belirleniyor...")
            self._read_risk(loaded, cancel)
            return {"slug": slug, "warning": warning,
                    "risk": self._risk_summary(loaded, project)}

        return {"task": self.tasks.start("risk", work)}

    def risk_import(self, slug, path, layer, name="") -> dict:
        project = self._load(slug)
        loaded = self._loaded(slug)
        if layer not in LAYERS:
            raise RotaError("Geçersiz risk türü.")

        def work(progress, cancel, on_tile):
            progress(0, 0, "GeoJSON okunuyor...")
            lats = [c[0] for c in loaded.net.nodes.values()]
            lons = [c[1] for c in loaded.net.nodes.values()]
            clip = (min(lats), min(lons), max(lats), max(lons))
            label = str(name).strip() or f"{LAYER_NAMES[layer]} verisi"
            item = import_geojson(path, layer, label, clip)
            data = self.store.load_hazards(slug) or HazardData()
            data.imports = [i for i in data.imports
                            if (i["name"], i["layer"]) != (item["name"], layer)] + [item]
            self.store.save_hazards(slug, data)
            self._read_risk(loaded, cancel)
            return {"slug": slug, "risk": self._risk_summary(loaded, project)}

        return {"task": self.tasks.start("risk-import", work)}

    def risk_clear_imports(self, slug) -> dict:
        project = self._load(slug)
        loaded = self._loaded(slug)

        def work(progress, cancel, on_tile):
            progress(0, 0, "İçe aktarılan veriler kaldırılıyor...")
            data = self.store.load_hazards(slug)
            if data:
                data.imports = []
                self.store.save_hazards(slug, data if data.downloaded else None)
            self._read_risk(loaded, cancel)
            return {"slug": slug, "risk": self._risk_summary(loaded, project)}

        return {"task": self.tasks.start("risk-clear", work)}

    def plan(self, points, coverage="wide") -> dict:
        points = [p for p in _points(points) if -85 <= p.lat <= 85 and -180 <= p.lon <= 180]
        if len(points) < 2:
            return {"tiles": [], "requests": 0, "cached": 0}
        try:
            planned = plan_tiles(points, coverage)
        except ValueError as exc:
            raise RotaError(str(exc)) from exc
        cache = pipeline.tile_cache(self.store)
        tiles = [{"bbox": t.bbox, "cached": cache.path(t).exists() or cache.is_split(t)}
                 for t in planned]
        missing = [t for t, info in zip(planned, tiles) if not info["cached"]]
        return {"tiles": tiles, "requests": len(group_tiles(missing)),
                "cached": len(planned) - len(missing)}

    def _new_project(self, name, points, coverage, editing, overwrite):
        """Return (project, None) or (None, question for the user)."""
        name = str(name).strip()
        if not name:
            raise RotaError("Proje adını yazın.")
        if coverage not in COVERAGES:
            raise RotaError("Geçersiz kapsam.")
        points = _points(points)
        validate_points(points)
        # an imported copy may live in a folder that differs from its name
        same = editing and self.store.exists(editing) and self._load(editing).name == name
        slug = editing if same else slugify(name)
        if self.store.exists(slug) and not same and not overwrite:
            return None, {"confirm": "overwrite",
                          "message": f"'{name}' adlı bir proje var. Üzerine yazılsın mı?"}
        return Project(name, points, coverage=coverage, slug=slug), None

    def _forget(self, slug):
        self._results.pop(slug, None)
        with self._lock:
            if self._network and self._network.slug == slug:
                self._network = None

    def build(self, name, points, coverage="wide", editing="", refresh=False,
              overwrite=False, large_ok=False, risk=False) -> dict:
        project, question = self._new_project(name, points, coverage, editing, overwrite)
        if question:
            return question
        count = len(plan_tiles(project.points, coverage))
        if count > MANY_TILES and not large_ok:
            return {"confirm": "large", "message":
                    f"Bu seçim {count} parça gerektiriyor ve ücretsiz sunucular için "
                    "ağır. Devam edilsin mi?"}

        def work(progress, cancel, on_tile):
            net = pipeline.build_project(self.store, project,
                                         self.client_factory(self.settings),
                                         progress, cancel, refresh, on_tile)
            self._forget(project.slug)          # only once the new data is in place
            warning = ""
            if risk:                            # the roads are safe on disk from here on
                try:
                    warning = self._download_risk(project, net, refresh, progress,
                                                  cancel, on_tile)
                except (DownloadError, Cancelled) as exc:
                    warning = (f"Yol verisi hazır, risk verisi tamamlanamadı: {exc} "
                               "“Koşullar” bölümünden yeniden deneyebilirsiniz.")
            return {"slug": project.slug, "warning": warning}

        return {"task": self.tasks.start("build", work), "slug": project.slug}

    def import_graphml(self, name, points, path, editing="", overwrite=False) -> dict:
        project, question = self._new_project(name, points, "corridor", editing, overwrite)
        if question:
            return question

        def work(progress, cancel, on_tile):
            pipeline.import_project(self.store, project, path, progress, cancel)
            self._forget(project.slug)
            return {"slug": project.slug}

        return {"task": self.tasks.start("import", work), "slug": project.slug}

    def import_package(self, path) -> dict:
        def work(progress, cancel, on_tile):
            progress(0, 0, "Proje paketi açılıyor...")
            return {"slug": self.store.import_package(path).slug}

        return {"task": self.tasks.start("package", work)}

    # ---- projects and saved routes -----------------------------------------
    def delete_project(self, slug) -> dict:
        self._load(slug)
        if self.tasks.busy:
            raise RotaError("Önce devam eden işlemin bitmesini bekleyin.")
        self._forget(slug)
        try:
            self.store.delete(slug)
        except OSError as exc:
            raise RotaError(f"Silinemedi: {exc}") from exc
        return {}

    def save_route(self, slug, name) -> dict:
        self._load(slug)
        last, name = self._results.get(slug), str(name).strip()
        if not last or not name:
            raise RotaError("Kaydedilecek bir sonuç ve rota adı gerekli.")
        stem = self.store.save_route(slug, name, *last)
        return {"stem": stem, "routes": self.routes(slug)}

    def load_route(self, slug, stem) -> dict:
        self._load(slug)
        results, scenario = self.store.load_saved(slug, slugify(str(stem)))
        self._results[slug] = (results, scenario)
        return {"results": {m: r.to_dict() for m, r in results.items()},
                "scenario": scenario.to_dict()}

    def delete_route(self, slug, stem) -> dict:
        self._load(slug)
        self.store.delete_route(slug, slugify(str(stem)))
        return {"routes": self.routes(slug)}

    def set_settings(self, changes: dict) -> dict:
        allowed = {}
        if "online_tiles" in changes:
            allowed["online_tiles"] = bool(changes["online_tiles"])
        if changes.get("theme") in ("light", "dark"):
            allowed["theme"] = changes["theme"]
        if "last_project" in changes:
            allowed["last_project"] = str(changes["last_project"])[:80]
        self.settings.update(allowed)
        config.save_settings(self.root, allowed)
        return {}

    # ---- files --------------------------------------------------------------
    def parse_csv(self, text) -> dict:
        return {"points": [asdict(p) for p in parse_points_csv(str(text))]}

    def sample(self) -> dict:
        return {"name": "Ankara", "points": [asdict(p) for p in ANKARA]}

    def export(self, kind, slug="", points=None):
        """Return (suggested file name, file type description, function(path))."""
        if kind == "points":
            text = _csv_text([["id", "lat", "lon"]]
                             + [[p.id, p.lat, p.lon] for p in _points(points or [])])
            return "noktalar.csv", "CSV (*.csv)", lambda path: _write(path, text)
        self._load(slug)
        if kind == "package":
            if not self.store.has_graph(slug):
                raise ProjectError("Bu projenin henüz yol verisi yok.")
            return (f"{slug}.rota", "AfetRota paketi (*.rota)",
                    lambda path: self.store.export_package(slug, path))
        last = self._results.get(slug)
        if not last:
            raise RotaError("Önce bir analiz yapın.")
        results, scenario = last
        if kind == "report":
            text = "\n\n".join(routing.text_report(r, scenario) for r in results.values())
            return f"{slug}-rapor.txt", "Metin (*.txt)", lambda path: _write(path, text)
        if kind == "links":
            def rounded(value, digits=3):
                return "" if value is None else round(value, digits)

            header = (["yontem", "baslangic", "bitis", "yol_km", "kus_ucusu_km", "tahmini_dk"]
                      + [f"risk_{layer}_km" for layer in LAYERS])
            rows = [[metric, l.origin, l.destination, rounded(l.distance_km),
                     rounded(l.direct_km), rounded(l.minutes, 1)]
                    + [rounded(l.risk.get(layer, 0.0)) for layer in LAYERS]
                    for metric, result in results.items() for l in result.links]
            text = _csv_text([header] + rows)
            return f"{slug}-baglantilar.csv", "CSV (*.csv)", lambda path: _write(path, text)
        raise RotaError("Bilinmeyen dışa aktarma türü.")


def _write(path, text):
    Path(path).write_bytes(text.encode("utf-8"))

