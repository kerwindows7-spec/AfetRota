"""Pack roads and risk areas into a compact binary form for the map in the interface."""
import array
import math
import sys

SCALE = 2 ** 22         # integer units per Web Mercator zoom-0 pixel
LEVELS = (              # same order as the road styles in web/js/map.js
    ("motorway", "motorway_link", "trunk", "trunk_link"),
    ("primary", "primary_link"),
    ("secondary", "secondary_link", "tertiary", "tertiary_link"),
)


def _world(lat, lon):
    lat = max(-85.0, min(85.0, lat))
    s = math.sin(math.radians(lat))
    return (round((lon + 180.0) / 360.0 * 256.0 * SCALE),
            round((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * 256.0 * SCALE))


def _pack(data) -> bytes:
    if sys.byteorder == "big":
        data.byteswap()
    return data.tobytes()


def encode_layer(rects, lines, points) -> bytes:
    """Int32 little-endian: count, rectangles (x0, y0, x1, y1); count, lines (n, x, y,
    ...); count, points (x, y). rects: (south, west, north, east)."""
    rects = list(rects)
    data = array.array("i", [len(rects)])
    for south, west, north, east in rects:
        data.extend(_world(north, west))
        data.extend(_world(south, east))
    data.append(len(lines))
    for line in lines:
        data.append(len(line))
        for lat, lon in line:
            data.extend(_world(lat, lon))
    data.append(len(points))
    for lat, lon in points:
        data.extend(_world(lat, lon))
    return _pack(data)


def encode_roads(net) -> bytes:
    """Int32 little-endian: levels, then per level: lines, then per line: n, x, y, ..."""
    level_of = {name: i for i, names in enumerate(LEVELS) for name in names}
    layers = [[] for _ in range(len(LEVELS) + 1)]
    for edge in net.edges:
        layers[level_of.get(edge.highway.split("|")[0], len(LEVELS))].append(edge.coords)
    data = array.array("i", [len(layers)])
    for lines in layers:
        data.append(len(lines))
        for line in lines:
            data.append(len(line))
            for lat, lon in line:
                data.extend(_world(lat, lon))
    return _pack(data)
