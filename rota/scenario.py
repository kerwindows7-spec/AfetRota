"""The situation on the ground, entered by the user: road blocks, traffic, what to avoid."""
import math
from dataclasses import asdict, dataclass, field

from . import config
from .costs import TRAFFIC
from .errors import ProjectError
from .geo import point_segment_distance, projector

BLOCK, SLOW = "block", "slow"
LAYERS = ("fire", "quake", "flood")
LAYER_NAMES = {"fire": "Orman yangını", "quake": "Deprem", "flood": "Taşkın"}


@dataclass
class Zone:
    """A disk on the map. "block": roads touching it are closed. "slow": travel time on
    them is multiplied by factor (a traffic report from the field)."""
    lat: float
    lon: float
    radius_m: float
    kind: str = BLOCK
    factor: float = 3.0
    name: str = ""


@dataclass
class Scenario:
    zones: list = field(default_factory=list)
    traffic: str = "free"
    avoid: list = field(default_factory=list)       # risk layers the routes stay away from

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> "Scenario":
        """Validate data from a file or the interface."""
        if not data:
            return cls()
        try:
            zones = []
            for item in data.get("zones", []):
                zone = Zone(float(item["lat"]), float(item["lon"]), float(item["radius_m"]),
                            str(item.get("kind", BLOCK)), float(item.get("factor", 3.0)),
                            str(item.get("name", ""))[:60])
                if zone.kind not in (BLOCK, SLOW):
                    raise ValueError(f"unknown zone kind {zone.kind}")
                if not (-85 <= zone.lat <= 85 and -180 <= zone.lon <= 180
                        and math.isfinite(zone.radius_m) and math.isfinite(zone.factor)):
                    raise ValueError("zone outside the allowed range")
                zone.radius_m = min(config.MAX_ZONE_M, max(config.MIN_ZONE_M, zone.radius_m))
                zone.factor = min(20.0, max(1.0, zone.factor))
                zones.append(zone)
            if len(zones) > config.MAX_ZONES:
                raise ValueError("too many zones")
            traffic = data.get("traffic", "free")
            if traffic not in TRAFFIC:
                raise ValueError(f"unknown traffic condition {traffic}")
            avoid = [layer for layer in LAYERS if layer in data.get("avoid", [])]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ProjectError(f"Senaryo (engel) bilgisi geçersiz: {exc}") from exc
        return cls(zones, traffic, avoid)


def edges_in_circles(net, circles) -> list:
    """circles: [(lat, lon, radius_m)]. Returns one set of edge indices per circle:
    every road with some part inside it."""
    found = [set() for _ in circles]
    if not circles:
        return found
    boxes = net.edge_boxes()
    for number, (lat, lon, radius) in enumerate(circles):
        to_xy = projector(lat)
        centre = to_xy(lat, lon)
        pad_lat = radius / 111_000.0
        pad_lon = pad_lat / max(0.05, math.cos(math.radians(lat)))
        south, north = lat - pad_lat, lat + pad_lat
        west, east = lon - pad_lon, lon + pad_lon
        for index, (s, w, n, e) in enumerate(boxes):
            if n < south or s > north or e < west or w > east:
                continue
            xy = [to_xy(*c) for c in net.edges[index].coords]
            if any(point_segment_distance(centre, a, b) <= radius
                   for a, b in zip(xy, xy[1:])):
                found[number].add(index)
    return found
