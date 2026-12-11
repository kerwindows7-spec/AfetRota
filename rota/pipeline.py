"""Joins the steps: plan tiles -> download -> build network -> save."""
import logging

from . import config
from .coverage import Tile, plan_tiles
from .download import OverpassClient, TileCache, download_tiles
from .errors import DownloadError, GraphError, ProjectError, check_cancel
from .graphml_import import import_graphml
from .hazards.build import build_hazards
from .hazards.osm import CACHE_VERSION as HAZARD_CACHE
from .hazards.terrain import Terrain
from .models import validate_points
from .network import RoadNetwork
from .storage import slugify

log = logging.getLogger(__name__)


def make_client(settings) -> OverpassClient:
    return OverpassClient(settings["overpass_endpoints"], config.user_agent(settings))


def tile_cache(store) -> TileCache:
    return TileCache(store.root / "cache" / "overpass")


def hazard_cache(store) -> TileCache:
    return TileCache(store.root / "cache" / "overpass", HAZARD_CACHE)


def make_terrain(store, settings) -> Terrain:
    url = settings.get("terrain_url") or config.DEFAULT_SETTINGS["terrain_url"]
    return Terrain(store.root / "cache" / "terrain", url, config.user_agent(settings))


def build_risk(store, project, net, client, terrain,
               progress=lambda done, total, text: None, cancel=None, refresh=False,
               on_tile=lambda tile, state: None):
    """Download the risk data of a project area; imported files are kept."""
    tiles = plan_tiles(project.points, project.coverage)
    data = build_hazards(tiles, net, client, hazard_cache(store), terrain, progress,
                         cancel, refresh, on_tile)
    try:
        old = store.load_hazards(project.slug)
    except ProjectError as exc:             # damaged: replaced by the new data
        log.warning("%s: %s", project.slug, exc)
        old = None
    if old:
        data.imports = old.imports
    progress(0, 0, "Risk verisi kaydediliyor...")
    store.save_hazards(project.slug, data)
    return data


def _assemble(tiles, cache, cancel) -> RoadNetwork:
    def elements():
        for tile in tiles:
            check_cancel(cancel)
            data = cache.load(tile)
            if data is None:
                raise DownloadError(f"Önbellekte eksik parça: {tile.key}. Tekrar indirin.")
            yield data

    net = RoadNetwork.from_osm(elements(), cancel).largest_component()
    if not net.edges:
        raise GraphError("Seçilen bölgede araç yolu bulunamadı. Koordinatları kontrol edin.")
    return net


def build_project(store, project, client, progress=lambda done, total, text: None,
                  cancel=None, refresh=False,
                  on_tile=lambda tile, state: None) -> RoadNetwork:
    """Download (or resume) and build a project's road network.

    An existing project keeps its old data until the new build has fully succeeded.
    """
    validate_points(project.points)
    project.slug = project.slug or slugify(project.name)
    if not store.exists(project.slug) or not store.has_graph(project.slug):
        store.save(project)                 # draft: can be reopened and resumed
    planned = plan_tiles(project.points, project.coverage)
    log.info("%s: %d tiles planned (%s)", project.name, len(planned), project.coverage)
    cache = tile_cache(store)
    if refresh:
        for tile in planned:
            cache.delete(tile)
    leaves = download_tiles(planned, cache, client, progress, cancel, on_tile)
    progress(0, 0, "Yol ağı oluşturuluyor...")
    net = _assemble(leaves, cache, cancel)
    progress(0, 0, "Yol ağı kaydediliyor...")
    project.source = "overpass"
    project.tiles = [t.key for t in leaves]
    store.save_network(project.slug, net)
    store.save(project)
    return net


def import_project(store, project, graphml_path, progress=lambda done, total, text: None,
                   cancel=None) -> RoadNetwork:
    validate_points(project.points)
    progress(0, 0, "GraphML okunuyor (büyük dosyalarda bir süre alabilir)...")
    net = import_graphml(graphml_path, cancel)
    project.source, project.tiles = "graphml", []
    progress(0, 0, "Yol ağı kaydediliyor...")
    project.slug = project.slug or slugify(project.name)
    store.save_network(project.slug, net)
    store.save(project)
    return net


def open_network(store, project, progress=lambda done, total, text: None,
                 cancel=None) -> RoadNetwork:
    """Load a project's network; rebuild it offline from cached tiles if damaged."""
    progress(0, 0, f"{project.name} yol ağı yükleniyor...")
    try:
        net = store.load_network(project.slug)
        return net if net.detailed else _upgrade(store, project, net, progress, cancel)
    except GraphError as exc:
        log.warning("%s: %s", project.name, exc)
        if not project.tiles:
            raise GraphError(f"{exc}\nOluşturucu sekmesinden yeniden indirin "
                             "veya GraphML'i tekrar içe aktarın.") from exc
        progress(0, 0, "Dosya bozuk; indirilen parçalardan yeniden kuruluyor...")
        try:
            net = _assemble([Tile.from_key(k) for k in project.tiles],
                            tile_cache(store), cancel)
        except DownloadError as missing:
            raise GraphError(f"{exc}\n{missing}") from missing
        store.save_network(project.slug, net)
        return net


def _upgrade(store, project, net, progress, cancel) -> RoadNetwork:
    """Data from an older version lacks speed limits and bridges. When the downloaded
    parts are still on disk, rebuild with them (offline); otherwise keep the old data."""
    cache = tile_cache(store)
    tiles = [Tile.from_key(k) for k in project.tiles]
    if not tiles or not all(cache.path(t).exists() for t in tiles):
        return net
    progress(0, 0, "Eski proje güncelleniyor (hız sınırı ve köprü bilgisi ekleniyor)...")
    try:
        better = _assemble(tiles, cache, cancel)
    except (DownloadError, GraphError) as exc:
        log.warning("%s not upgraded: %s", project.slug, exc)
        return net
    store.save_network(project.slug, better)
    return better
