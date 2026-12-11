"""STEP 1 of a build: decide which map tiles must be downloaded.

Overlapping corridors collapse into a set of tiles, so no road is requested twice.
"""
import itertools
import math
from dataclasses import dataclass

from . import config
from .geo import M_PER_DEG, convex_hull, point_in_polygon, projector, segment_rect_distance


@dataclass(frozen=True, order=True)
class Tile:
    level: int
    ix: int
    iy: int

    @property
    def size(self) -> float:
        return config.TILE_DEG / (2 ** self.level)

    @property
    def key(self) -> str:
        return f"{self.level}_{self.ix}_{self.iy}"

    @property
    def bbox(self):
        """(south, west, north, east)"""
        s = self.size
        return (round(self.iy * s, 7), round(self.ix * s, 7),
                round((self.iy + 1) * s, 7), round((self.ix + 1) * s, 7))

    def children(self):
        return [Tile(self.level + 1, 2 * self.ix + dx, 2 * self.iy + dy)
                for dy in (0, 1) for dx in (0, 1)]

    @classmethod
    def from_key(cls, key: str) -> "Tile":
        return cls(*(int(v) for v in key.split("_")))


def corridors(points):
    """[((lat, lon), (lat, lon), buffer_m)] linking the points."""
    to_xy = projector(sum(p.lat for p in points) / len(points))
    xy = [to_xy(p.lat, p.lon) for p in points]
    pairs = {}
    for i, a in enumerate(xy):
        near = sorted((math.dist(a, b), j) for j, b in enumerate(xy) if j != i)
        for _, j in near[:config.K_NEAREST]:
            pairs[tuple(sorted((i, j)))] = config.LOCAL_BUFFER_M
    index = {p: i for i, p in enumerate(xy)}
    outer = [index[p] for p in convex_hull(xy)]
    for i, j in itertools.combinations(outer, 2):
        pairs[tuple(sorted((i, j)))] = config.ARTERY_BUFFER_M
    return [((points[i].lat, points[i].lon), (points[j].lat, points[j].lon), width)
            for (i, j), width in sorted(pairs.items())]


def _tiles_near(a, b, buffer_m, to_xy, cos_lat):
    pad_lat = buffer_m / M_PER_DEG
    pad_lon = pad_lat / cos_lat
    size = config.TILE_DEG
    xa, xb = to_xy(*a), to_xy(*b)
    for ix in range(math.floor((min(a[1], b[1]) - pad_lon) / size),
                    math.floor((max(a[1], b[1]) + pad_lon) / size) + 1):
        for iy in range(math.floor((min(a[0], b[0]) - pad_lat) / size),
                        math.floor((max(a[0], b[0]) + pad_lat) / size) + 1):
            tile = Tile(0, ix, iy)
            s, w, n, e = tile.bbox
            (x0, y0), (x1, y1) = to_xy(s, w), to_xy(n, e)
            if segment_rect_distance(xa, xb, (x0, y0, x1, y1)) <= buffer_m:
                yield tile


def plan_tiles(points, mode: str = "corridor") -> list:
    mean_lat = sum(p.lat for p in points) / len(points)
    to_xy = projector(mean_lat)
    cos_lat = max(0.05, math.cos(math.radians(mean_lat)))
    tiles = set()
    if mode == "corridor":
        for a, b, width in corridors(points):
            tiles.update(_tiles_near(a, b, width, to_xy, cos_lat))
    elif mode in ("area", "wide"):
        margin = config.ARTERY_BUFFER_M if mode == "area" else config.WIDE_BUFFER_M
        hull = convex_hull([(p.lon, p.lat) for p in points])
        for (x1, y1), (x2, y2) in zip(hull, hull[1:] + hull[:1]):
            tiles.update(_tiles_near((y1, x1), (y2, x2), margin, to_xy, cos_lat))
        if len(hull) >= 3:                      # fill the inside
            size = config.TILE_DEG
            xs, ys = [p[0] for p in hull], [p[1] for p in hull]
            for ix in range(math.floor(min(xs) / size), math.floor(max(xs) / size) + 1):
                for iy in range(math.floor(min(ys) / size), math.floor(max(ys) / size) + 1):
                    if point_in_polygon(((ix + .5) * size, (iy + .5) * size), hull):
                        tiles.add(Tile(0, ix, iy))
    else:
        raise ValueError(f"unknown coverage mode: {mode}")
    return sorted(tiles)
