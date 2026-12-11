"""Woods, waterways and building ages from OpenStreetMap (Overpass)."""
import re

from .. import config

CACHE_VERSION = "hazard-v1"         # change when the query below changes
TALL_LEVELS = 8
_YEAR = re.compile(r"(1[5-9]\d\d|20\d\d)")
_CENTURY = re.compile(r"^\s*C(\d{1,2})\b", re.IGNORECASE)


def build_hazard_query(area) -> str:
    box = ",".join(f"{v:.7f}" for v in area.bbox)
    return (
        '[out:json][timeout:90][maxsize:134217728];'
        f'(way["natural"~"^(wood|scrub)$"]({box});way["landuse"="forest"]({box});'
        f'relation["natural"~"^(wood|scrub)$"]({box});relation["landuse"="forest"]({box}););'
        'out geom qt;'
        f'way["waterway"~"^(river|stream|canal)$"]["tunnel"!~"^(yes|culvert)$"]({box});'
        'out geom qt;'
        f'way["building"]({box})->.b;.b out count;'
        '(way.b["start_date"];way.b["building:levels"~"^([89]|[1-9][0-9]+)$"];);'
        'out tags center qt;')


def split_hazard(elements, tiles) -> dict:
    """Share a block's answer among its tiles: each item to every tile it reaches.
    The building total of the block is kept with the first tile only."""
    out = {tile: [] for tile in tiles}
    for item in elements:
        if item.get("type") == "count":
            out[tiles[0]].append(item)
            continue
        box = _bounds(item)
        if box is None:
            continue
        hits = [t for t in tiles
                if not (box[2] < t.bbox[0] or box[0] > t.bbox[2]
                        or box[3] < t.bbox[1] or box[1] > t.bbox[3])]
        for tile in hits or tiles[:1]:
            out[tile].append(item)
    return out


def _bounds(item):
    if "center" in item:
        c = item["center"]
        return c["lat"], c["lon"], c["lat"], c["lon"]
    points = [p for line in lines_of(item) for p in line]
    if not points:
        return None
    lats, lons = [p[0] for p in points], [p[1] for p in points]
    return min(lats), min(lons), max(lats), max(lons)


def lines_of(item) -> list:
    """[[(lat, lon), ...]] of a way, or of every member of a relation."""
    parts = [item.get("geometry")] if item.get("type") == "way" else \
        [m.get("geometry") for m in item.get("members", [])]
    lines = []
    for part in parts:
        line = [(p["lat"], p["lon"]) for p in part or [] if p]
        if len(line) > 1:
            lines.append(line)
    return lines


def building_year(text):
    """The construction year in an OSM start_date value, or None."""
    text = str(text or "")
    match = _YEAR.search(text)
    if match:
        return int(match.group(1))
    match = _CENTURY.match(text)
    return (int(match.group(1)) - 1) * 100 if match else None


def building_levels(text):
    try:
        return int(float(str(text).split(";")[0]))
    except ValueError:
        return None


def is_building_risk(year, levels) -> bool:
    """Old buildings, and tall ones whose age is unknown."""
    if year is not None:
        return year < config.OLD_BUILDING_YEAR
    return levels is not None and levels >= TALL_LEVELS
