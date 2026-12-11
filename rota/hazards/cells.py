"""Areas stored as grid cells (about 55 x 45 m in Turkey).

A row is a latitude band; each row holds sorted, non-overlapping column runs
[first, last]. This is compact for large forests and fast to look up.
"""
import math
from bisect import bisect_right

SIZE = 0.0005           # cell edge in degrees


def row_of(lat: float) -> int:
    return math.floor(lat / SIZE)


def col_of(lon: float) -> int:
    return math.floor(lon / SIZE)


def centre(row: int, col: int):
    return (row + 0.5) * SIZE, (col + 0.5) * SIZE


class Cells:
    def __init__(self):
        self.rows = {}              # row -> [[first, last], ...]
        self._dirty = set()

    def __bool__(self):
        return bool(self.rows)

    def add(self, row: int, first: int, last: int = None) -> None:
        self.rows.setdefault(row, []).append([first, first if last is None else last])
        self._dirty.add(row)

    def update(self, other: "Cells") -> None:
        for row, runs in other.rows.items():
            for first, last in runs:
                self.add(row, first, last)

    def _tidy(self, row: int) -> None:
        merged = []
        for first, last in sorted(self.rows[row]):
            if merged and first <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], last)
            else:
                merged.append([first, last])
        self.rows[row] = merged
        self._dirty.discard(row)

    def tidy(self) -> "Cells":
        for row in list(self._dirty):
            self._tidy(row)
        return self

    def has(self, row: int, col: int) -> bool:
        if row in self._dirty:
            self._tidy(row)
        runs = self.rows.get(row)
        if not runs:
            return False
        at = bisect_right(runs, [col, math.inf]) - 1
        return at >= 0 and runs[at][1] >= col

    def contains(self, lat: float, lon: float) -> bool:
        return self.has(row_of(lat), col_of(lon))

    def count(self) -> int:
        self.tidy()
        return sum(last - first + 1 for runs in self.rows.values() for first, last in runs)

    def rects(self):
        """(south, west, north, east) for every run."""
        self.tidy()
        for row, runs in self.rows.items():
            for first, last in runs:
                yield row * SIZE, first * SIZE, (row + 1) * SIZE, (last + 1) * SIZE

    def to_data(self) -> list:
        self.tidy()
        return [[row, [v for run in runs for v in run]] for row, runs in sorted(self.rows.items())]

    @classmethod
    def from_data(cls, data) -> "Cells":
        cells = cls()
        for row, flat in data:
            for first, last in zip(flat[::2], flat[1::2]):
                cells.add(int(row), int(first), int(last))
        return cells.tidy()

    # ---- shapes ---------------------------------------------------------------
    def disk(self, lat: float, lon: float, radius_m: float) -> None:
        """The cell at the centre and every cell whose centre is within the radius."""
        metres_row = SIZE * 111_195.0
        metres_col = metres_row * max(0.05, math.cos(math.radians(lat)))
        row, col = row_of(lat), col_of(lon)
        self.add(row, col)
        reach = int(radius_m / metres_row) + 1
        for r in range(row - reach, row + reach + 1):
            dy = ((r + 0.5) * SIZE - lat) / SIZE * metres_row
            if abs(dy) > radius_m:
                continue
            half = math.sqrt(radius_m ** 2 - dy ** 2) / metres_col
            exact = lon / SIZE - 0.5
            first, last = math.ceil(exact - half), math.floor(exact + half)
            if first <= last:
                self.add(r, first, last)

    def line(self, coords, step_m: float = 25.0, radius_m: float = 0.0, clip=None) -> None:
        """Cells along a [(lat, lon), ...] line."""
        for lat, lon in sample(coords, step_m, clip):
            if radius_m:
                self.disk(lat, lon, radius_m)
            else:
                self.add(row_of(lat), col_of(lon))

    def polygon(self, rings, clip=None) -> None:
        """Fill and outline. rings: lists of (lat, lon); together they must be closed
        (holes and split outlines are handled by the even-odd rule).
        clip: (south, west, north, east) limits the work to the project area."""
        crossings = {}
        lo = row_of(clip[0]) if clip else None
        hi = row_of(clip[2]) if clip else None
        for ring in rings:
            for (lat1, lon1), (lat2, lon2) in zip(ring, ring[1:]):
                if lat1 == lat2:
                    continue
                if lat1 > lat2:
                    lat1, lon1, lat2, lon2 = lat2, lon2, lat1, lon1
                first = math.ceil(lat1 / SIZE - 0.5)
                last = math.ceil(lat2 / SIZE - 0.5) - 1
                if clip:
                    first, last = max(first, lo), min(last, hi)
                slope = (lon2 - lon1) / (lat2 - lat1)
                for row in range(first, last + 1):
                    lat = (row + 0.5) * SIZE
                    crossings.setdefault(row, []).append(lon1 + (lat - lat1) * slope)
        for row, xs in crossings.items():
            xs.sort()
            for west, east in zip(xs[::2], xs[1::2]):
                if clip:
                    west, east = max(west, clip[1]), min(east, clip[3])
                first = math.ceil(west / SIZE - 0.5)
                last = math.floor(east / SIZE - 0.5)
                if first <= last:
                    self.add(row, first, last)
        for ring in rings:      # the outline, so narrow strips of wood are not lost
            self.line(ring, clip=clip)


def inside(lat, lon, box) -> bool:
    return box[0] <= lat <= box[2] and box[1] <= lon <= box[3]


def sample(coords, step_m: float, clip=None):
    """Points along a line, at most step_m apart (optionally only inside clip)."""
    previous = None
    for lat, lon in coords:
        if previous is not None:
            plat, plon = previous
            dy = (lat - plat) * 111_195.0
            dx = (lon - plon) * 111_195.0 * math.cos(math.radians(lat))
            steps = max(1, int(math.hypot(dx, dy) / step_m) + 1)
            if not clip or not (max(plat, lat) < clip[0] or min(plat, lat) > clip[2]
                                or max(plon, lon) < clip[1] or min(plon, lon) > clip[3]):
                for i in range(steps):
                    point = (plat + (lat - plat) * i / steps, plon + (lon - plon) * i / steps)
                    if not clip or inside(*point, clip):
                        yield point
        previous = (lat, lon)
    if previous is not None and (not clip or inside(*previous, clip)):
        yield previous
