"""Download and prepare the risk data of a project area."""
import datetime
import logging

from .. import config
from ..download import download_tiles
from ..errors import DownloadError, check_cancel
from . import cells as grid
from .cells import Cells
from .data import HazardData
from .osm import (building_levels, building_year, build_hazard_query, lines_of,
                  split_hazard)
from .terrain import tiles_for

log = logging.getLogger(__name__)
MARGIN = 0.005                  # degrees kept around the project area


def area_of(tiles):
    """(south, west, north, east) around all tiles, with a small margin."""
    boxes = [t.bbox for t in tiles]
    return (min(b[0] for b in boxes) - MARGIN, min(b[1] for b in boxes) - MARGIN,
            max(b[2] for b in boxes) + MARGIN, max(b[3] for b in boxes) + MARGIN)


def read_osm(element_lists, clip, cancel=None):
    """(forest Cells, waterways [(kind, line)], buildings, stats)"""
    forest, water, buildings = Cells(), {}, {}
    seen_areas, total = set(), 0
    for elements in element_lists:
        for item in elements:
            check_cancel(cancel)
            kind, tags = item.get("type"), item.get("tags", {})
            if kind == "count":
                total += int(tags.get("ways", tags.get("total", 0)))
            elif "center" in item:
                buildings[item["id"]] = [item["center"]["lat"], item["center"]["lon"],
                                         building_year(tags.get("start_date")),
                                         building_levels(tags.get("building:levels", ""))]
            elif "waterway" in tags:
                for line in lines_of(item):
                    water[item["id"]] = (tags["waterway"], line)
            elif (kind, item.get("id")) not in seen_areas:
                seen_areas.add((kind, item.get("id")))
                forest.polygon(lines_of(item), clip)
    found = list(buildings.values())
    stats = {"buildings_total": total,
             "buildings_dated": sum(b[2] is not None for b in found),
             "buildings_old": sum(b[2] is not None and b[2] < config.OLD_BUILDING_YEAR
                                  for b in found),
             "buildings_tall_undated": sum(b[2] is None and (b[3] or 0) >= 8 for b in found),
             "forest_areas": len(seen_areas), "waterways": len(water)}
    return forest.tidy(), list(water.values()), found, stats


def low_ground_by_water(water, terrain, boxes, clip, progress, cancel=None) -> Cells:
    """Cells close to a waterway and only a little higher than its surface."""
    found, seen = Cells(), {}
    for number, (kind, line) in enumerate(water):
        if number % 50 == 0:
            check_cancel(cancel)
            progress(number, len(water), "Taşkın taraması: su yatakları inceleniyor...")
        radius, rise = config.FLOOD_REACH.get(kind, config.FLOOD_REACH["stream"])
        for lat, lon in grid.sample(line, 60.0, clip):
            if not any(grid.inside(lat, lon, box) for box in boxes):
                continue
            level = terrain.height(lat, lon)
            if level is None:
                continue
            around = Cells()
            around.disk(lat, lon, radius)
            around.tidy()
            for row, runs in around.rows.items():
                for first, last in runs:
                    for col in range(first, last + 1):
                        height = seen.get((row, col))
                        if height is None:
                            height = terrain.height(*grid.centre(row, col))
                            seen[row, col] = height = 1e9 if height is None else height
                        if height <= level + rise:
                            found.add(row, col)
    return found.tidy()


def hollows(net, terrain, progress, cancel=None) -> Cells:
    """Places on roads that lie clearly below nearly everything around them
    (water collects there in heavy rain)."""
    metres = config.HOLLOW_RING_M
    wanted = set()
    for edge in net.edges:
        for lat, lon in grid.sample(edge.coords, 50.0):
            wanted.add((grid.row_of(lat), grid.col_of(lon)))
    found = Cells()
    for number, (row, col) in enumerate(sorted(wanted)):
        if number % 5000 == 0:
            check_cancel(cancel)
            progress(number, len(wanted), "Taşkın taraması: çukur yerler aranıyor...")
        lat, lon = grid.centre(row, col)
        here = terrain.height(lat, lon)
        if here is None:
            continue
        dy = metres / 111_195.0
        dx = dy * 1.3                   # roughly the same distance at mid latitudes
        higher = 0
        for oy, ox in ((1, 0), (-1, 0), (0, 1), (0, -1),
                       (.7, .7), (.7, -.7), (-.7, .7), (-.7, -.7)):
            other = terrain.height(lat + oy * dy, lon + ox * dx)
            higher += other is not None and other >= here + config.HOLLOW_DEPTH_M
        if higher >= 7:
            found.add(row, col)
    return found.tidy()


def build_hazards(tiles, net, client, cache, terrain, progress=lambda done, total, text: None,
                  cancel=None, refresh=False, on_tile=lambda tile, state: None) -> HazardData:
    """Resumable like the road download. If only the height data fails, the rest is
    still returned and stats["terrain"] says so."""
    if refresh:
        for tile in tiles:
            cache.delete(tile)
    leaves = download_tiles(tiles, cache, client, progress, cancel, on_tile,
                            query=build_hazard_query, split=split_hazard, what="Risk verisi")
    clip = area_of(tiles)

    def stored():
        for tile in leaves:
            data = cache.load(tile)
            if data is None:
                raise DownloadError(f"Önbellekte eksik risk parçası: {tile.key}.")
            yield data

    progress(0, 0, "Orman alanları ve binalar işleniyor...")
    forest, water, buildings, stats = read_osm(stored(), clip, cancel)
    data = HazardData(areas={"fire": forest}, buildings=buildings, stats=stats,
                      downloaded=datetime.date.today().isoformat())
    boxes = [(s - MARGIN, w - MARGIN, n + MARGIN, e + MARGIN)
             for s, w, n, e in (t.bbox for t in tiles)]
    try:
        terrain.download(tiles_for(boxes), progress, cancel)
        flood = low_ground_by_water(water, terrain, boxes, clip, progress, cancel)
        flood.update(hollows(net, terrain, progress, cancel))
        data.areas["flood"] = flood.tidy()
        stats["terrain"] = "ok"
    except DownloadError as exc:
        log.warning("terrain: %s", exc)
        stats["terrain"] = "failed"
        stats["terrain_error"] = str(exc)
    return data
