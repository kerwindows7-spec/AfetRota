"""Small geometry helpers (no external libraries). Coordinates are (lat, lon)."""
import math

EARTH_RADIUS_M = 6_371_009.0
M_PER_DEG = math.pi * EARTH_RADIUS_M / 180.0


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def projector(ref_lat: float):
    """Return f(lat, lon) -> (x, y) in metres; accurate enough at city scale."""
    kx = M_PER_DEG * math.cos(math.radians(ref_lat))

    def to_xy(lat, lon):
        return lon * kx, lat * M_PER_DEG

    return to_xy


def point_segment_distance(p, a, b) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / length2))
    return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy)


def _segment_hits_rect(a, b, rect) -> bool:
    """Liang-Barsky clipping test."""
    x0, y0, x1, y1 = rect
    dx, dy = b[0] - a[0], b[1] - a[1]
    lo, hi = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                lo = max(lo, r)
            else:
                hi = min(hi, r)
            if lo > hi:
                return False
    return True


def segment_rect_distance(a, b, rect) -> float:
    """Distance between segment ab and the rectangle (x0, y0, x1, y1); 0 if they touch."""
    if _segment_hits_rect(a, b, rect):
        return 0.0
    x0, y0, x1, y1 = rect
    best = min(point_segment_distance(c, a, b)
               for c in ((x0, y0), (x0, y1), (x1, y0), (x1, y1)))
    for px, py in (a, b):
        best = min(best, math.hypot(px - max(x0, min(px, x1)), py - max(y0, min(py, y1))))
    return best


def convex_hull(points):
    """Andrew's monotone chain on (x, y) tuples; counter-clockwise, no repeated end."""
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(pts) + half(reversed(pts))


def point_in_polygon(p, polygon) -> bool:
    x, y = p
    inside = False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside
