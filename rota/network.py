"""STEP 3 of a build: turn raw road data into a routable network, save and load it."""
import math
import zlib
from pathlib import Path

from . import config
from .costs import speed_kmh
from .errors import GraphError, check_cancel
from .fileio import read_json_gz, write_json_gz
from .geo import haversine_m

FORMAT_VERSION = 2            # 2 adds speed and road features; 1 can still be read
BRIDGE, TUNNEL, FORD, FLOOD_PRONE = "b", "t", "f", "s"      # letters in Edge.flags
GRID, MAX_RINGS = 0.005, 40      # spatial index cell (degrees) and search limit


class Edge:
    __slots__ = ("u", "v", "length", "highway", "coords", "cost", "speed", "flags")

    def __init__(self, u, v, length, highway, coords, speed=None, flags=""):
        self.u, self.v = u, v
        self.length = length          # metres
        self.highway = highway        # OSM class; several are joined with "|"
        self.coords = coords          # [(lat, lon), ...] from u to v
        preferred = any(h in config.PREFERRED_HIGHWAYS for h in highway.split("|"))
        self.cost = length if preferred else length * config.PENALTY    # routing weight
        self.speed = speed or speed_kmh(highway)    # assumed km/h
        self.flags = flags                          # see BRIDGE, TUNNEL, ...


def road_flags(tags: dict) -> str:
    """Road features from OSM tags that matter in disasters."""
    def present(key):
        return str(tags.get(key) or "no").lower() not in ("no", "false", "0")

    return "".join(letter for key, letter in (("bridge", BRIDGE), ("tunnel", TUNNEL),
                                              ("ford", FORD), ("flood_prone", FLOOD_PRONE))
                   if present(key))


class RoadNetwork:
    """Undirected road graph (one-way rules are ignored, as in the first version)."""

    def __init__(self):
        self.nodes = {}         # id -> (lat, lon)
        self.edges = []         # [Edge]
        self.adj = {}           # id -> {neighbour: edge index}
        self._grid = None       # spatial index, built on first use
        self._boxes = None
        # False for data saved by older versions: speed limits, bridges unknown
        self.detailed = True

    # ---- construction -------------------------------------------------------
    def add_node(self, node, lat, lon):
        self.nodes[node] = (lat, lon)
        self.adj.setdefault(node, {})
        self._grid = None

    def add_edge(self, u, v, length, highway, coords, speed=None, flags=""):
        """Keep only the cheapest edge between two nodes."""
        if u == v:
            return
        edge = Edge(u, v, float(length), highway, coords, speed, flags)
        self._boxes = None
        old = self.adj[u].get(v)
        if old is None:
            self.adj[u][v] = self.adj[v][u] = len(self.edges)
            self.edges.append(edge)
        elif edge.cost < self.edges[old].cost:
            self.edges[old] = edge

    @classmethod
    def from_osm(cls, element_lists, cancel=None) -> "RoadNetwork":
        """Build from Overpass element lists; ways repeated across tiles count once."""
        coords, ways = {}, {}
        for elements in element_lists:
            check_cancel(cancel)
            for item in elements:
                if item["type"] == "node":
                    coords[item["id"]] = (item["lat"], item["lon"])
                elif item["type"] == "way" and "highway" in item.get("tags", {}):
                    tags = item["tags"]
                    ways[item["id"]] = (item["nodes"], (
                        tags["highway"], speed_kmh(tags["highway"], tags.get("maxspeed")),
                        road_flags(tags)))
        uses = {}
        for refs, _ in ways.values():
            for ref in refs:
                uses[ref] = uses.get(ref, 0) + 1

        net = cls()

        def link(refs, road):
            highway, speed, flags = road
            line = [coords[r] for r in refs]
            length = sum(haversine_m(*a, *b) for a, b in zip(line, line[1:]))
            for ref in (refs[0], refs[-1]):
                net.add_node(ref, *coords[ref])
            net.add_edge(refs[0], refs[-1], length, highway, line, speed, flags)

        def add_section(refs, road):
            """Split loops and parallel roads so that none of them gets lost."""
            if len(refs) < 2:
                return
            parallel = refs[0] == refs[-1] or refs[-1] in net.adj.get(refs[0], {})
            if parallel and len(refs) > 2:
                mid = len(refs) // 2
                add_section(refs[:mid + 1], road)
                add_section(refs[mid:], road)
            else:
                link(refs, road)

        for count, way_id in enumerate(sorted(ways)):
            if count % 2000 == 0:
                check_cancel(cancel)
            refs, road = ways[way_id]
            section = []
            for ref in refs:
                if ref not in coords:           # incomplete data: break the line here
                    add_section(section, road)
                    section = []
                    continue
                section.append(ref)
                if len(section) > 1 and uses[ref] > 1:      # junction
                    add_section(section, road)
                    section = [ref]
            add_section(section, road)
        return net

    def largest_component(self) -> "RoadNetwork":
        seen, best = set(), []
        for start in self.nodes:
            if start in seen:
                continue
            seen.add(start)
            group, stack = [start], [start]
            while stack:
                for nxt in self.adj[stack.pop()]:
                    if nxt not in seen:
                        seen.add(nxt)
                        group.append(nxt)
                        stack.append(nxt)
            if len(group) > len(best):
                best = group
        keep = set(best)
        out = RoadNetwork()
        out.detailed = self.detailed
        for node in best:
            out.add_node(node, *self.nodes[node])
        for e in self.edges:
            if e.u in keep:
                out.add_edge(e.u, e.v, e.length, e.highway, e.coords, e.speed, e.flags)
        return out

    # ---- queries ------------------------------------------------------------
    def edge_boxes(self) -> list:
        """[(south, west, north, east)] per edge, computed once."""
        if self._boxes is None:
            boxes = []
            for edge in self.edges:
                lats = [c[0] for c in edge.coords]
                lons = [c[1] for c in edge.coords]
                boxes.append((min(lats), min(lons), max(lats), max(lons)))
            self._boxes = boxes
        return self._boxes

    def nearest_node(self, lat, lon, accept=None):
        """Return (node id, distance in metres); only nodes passing accept(node)."""
        if not self.nodes:
            raise GraphError("Yol ağı boş.")
        if self._grid is None:
            grid = {}
            for node, (a, b) in self.nodes.items():
                grid.setdefault((math.floor(a / GRID), math.floor(b / GRID)), []).append(node)
            self._grid = grid
        k = math.cos(math.radians(lat))

        def squared(node):
            a, b = self.nodes[node]
            return (a - lat) ** 2 + ((b - lon) * k) ** 2

        row, col = math.floor(lat / GRID), math.floor(lon / GRID)
        best, best_d = None, float("inf")
        for ring in range(MAX_RINGS):
            for r in range(row - ring, row + ring + 1):
                edge_row = abs(r - row) == ring
                for c in (range(col - ring, col + ring + 1) if edge_row
                          else (col - ring, col + ring)):
                    for node in self._grid.get((r, c), ()):
                        d = squared(node)
                        if d < best_d and (accept is None or accept(node)):
                            best, best_d = node, d
            # anything outside the searched square is at least this far away
            if best is not None and best_d <= (ring * GRID * k) ** 2:
                break
        else:                               # very far from every road: check all
            best = min(filter(accept, self.nodes), key=squared, default=None)
        if best is None:
            raise GraphError("Kullanılabilir yol kalmadı.")
        return best, haversine_m(lat, lon, *self.nodes[best])

    # ---- persistence --------------------------------------------------------
    def save(self, path: Path) -> None:
        write_json_gz(Path(path), {
            "format": FORMAT_VERSION,
            "detailed": self.detailed,
            "nodes": [[n, lat, lon] for n, (lat, lon) in self.nodes.items()],
            "edges": [[e.u, e.v, round(e.length, 3), e.highway,
                       [[round(a, 7), round(b, 7)] for a, b in e.coords],
                       e.speed, e.flags]
                      for e in self.edges],
        })

    @classmethod
    def load(cls, path: Path) -> "RoadNetwork":
        try:
            data = read_json_gz(path)
            if data["format"] not in (1, FORMAT_VERSION):
                raise ValueError(f"unsupported format {data['format']}")
            net = cls()
            net.detailed = bool(data.get("detailed", False))
            for node, lat, lon in data["nodes"]:
                net.add_node(node, lat, lon)
            for u, v, length, highway, line, *extra in data["edges"]:
                speed, flags = extra if extra else (None, "")
                net.add_edge(u, v, length, highway, [tuple(c) for c in line],
                             speed and float(speed), str(flags))
        except (OSError, EOFError, ValueError, KeyError, TypeError, zlib.error) as exc:
            raise GraphError(f"Yol ağı dosyası bozuk veya eksik: {exc}") from exc
        if not net.edges:
            raise GraphError("Yol ağı dosyasında yol yok.")
        return net
