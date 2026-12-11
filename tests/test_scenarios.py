"""Road blocks, fastest routes, alternatives and risk data (no internet needed)."""
import json
import random
import struct
import threading
import urllib.parse
import zlib

import pytest

from rota import config, costs, pipeline, routing
from rota.app.service import AppService
from rota.coverage import Tile, plan_tiles
from rota.download import OverpassClient, TileCache, download_tiles
from rota.errors import DownloadError, ProjectError, RotaError
from rota.geo import haversine_m
from rota.graphml_import import import_graphml
from rota.hazards import terrain as T
from rota.hazards.build import build_hazards, read_osm
from rota.hazards.cells import SIZE, Cells, col_of, row_of
from rota.hazards.data import HazardData, import_geojson
from rota.hazards.index import index_roads
from rota.hazards.osm import (building_year, build_hazard_query, is_building_risk,
                              split_hazard)
from rota.models import Point, Project
from rota.network import RoadNetwork
from rota.scenario import Scenario, Zone, edges_in_circles
from rota.storage import ProjectStore

S, B = routing.STANDARD, routing.BANNED
STEP = 0.002


def grid_net(n=11, highway=lambda row, col: "residential", lat0=39.9, lon0=32.8):
    """n x n street grid; highway(row, col) is the class of the road row (col None) or
    column (row None)."""
    net = RoadNetwork()
    for r in range(n):
        for c in range(n):
            net.add_node(r * 100 + c, lat0 + r * STEP, lon0 + c * STEP)
    for r in range(n):
        for c in range(n):
            a = r * 100 + c
            for b, kind in (((a + 1, highway(r, None)) if c + 1 < n else (None, None)),
                            ((a + 100, highway(None, c)) if r + 1 < n else (None, None))):
                if b is not None:
                    line = [net.nodes[a], net.nodes[b]]
                    net.add_edge(a, b, haversine_m(*line[0], *line[1]), kind, line)
    return net


def point(name, row, col, lat0=39.9, lon0=32.8):
    return Point(name, lat0 + row * STEP, lon0 + col * STEP)


A, Z = point("A", 5, 0), point("Z", 5, 10)
BOTH = {"A": S, "Z": S}


def zone(row, col, radius=120, kind="block", factor=4.0):
    p = point("x", row, col)
    return Zone(p.lat, p.lon, radius, kind, factor)


# ---- blocks ---------------------------------------------------------------------
def test_block_forces_a_detour_and_reports_the_extra():
    net = grid_net()
    free = routing.compute_routes(net, [A, Z], BOTH)
    blocked = routing.compute_routes(net, [A, Z], BOTH, scenario=Scenario([zone(5, 5)]))
    assert blocked.total_km > free.total_km
    assert blocked.baseline_km == pytest.approx(free.total_km)
    assert blocked.baseline_minutes == pytest.approx(free.minutes)
    z = zone(5, 5)
    closed = edges_in_circles(net, [(z.lat, z.lon, z.radius_m)])[0]
    line = [tuple(c) for c in blocked.links[0].coords]
    for a, b in zip(line, line[1:]):
        nodes = {v: k for k, v in net.nodes.items()}
        assert net.adj[nodes[a]][nodes[b]] not in closed


def test_several_blocks_can_cut_a_point_off():
    net = grid_net()
    wall = [zone(row, 5, 150) for row in range(11)]
    with pytest.raises(RotaError):
        routing.compute_routes(net, [A, Z], BOTH, scenario=Scenario(wall))
    third = point("C", 1, 1)
    result = routing.compute_routes(net, [A, Z, third], {**BOTH, "C": S},
                                    scenario=Scenario(wall))
    assert result.unconnected == 1 and "Z" in " ".join(result.warnings)


def test_point_inside_a_block_is_reached_up_to_the_open_road():
    net = grid_net()
    result = routing.compute_routes(net, [A, Z], BOTH, scenario=Scenario([zone(5, 10, 300)]))
    assert any("kapatma alanının içinde" in w for w in result.warnings)
    end = result.links[0].coords[-1] if result.links[0].destination == "Z" \
        else result.links[0].coords[0]
    assert haversine_m(*end, Z.lat, Z.lon) > 250


def test_blocks_match_a_reference_search():
    nx = pytest.importorskip("networkx")
    rng = random.Random(7)
    for _ in range(25):
        net = grid_net(highway=lambda r, c: rng.choice(["primary", "residential", "road"]))
        zones = [zone(rng.uniform(1, 9), rng.uniform(1, 9), rng.uniform(60, 250),
                      rng.choice(["block", "slow"])) for _ in range(3)]
        scenario = Scenario(zones, rng.choice(["free", "busy", "jam"]))
        conditions = routing.Conditions(net, scenario)
        for metric in routing.METRICS:
            weights = conditions.weights(metric)
            graph = nx.Graph()
            for i, edge in enumerate(net.edges):
                if i not in conditions.closed:
                    graph.add_edge(edge.u, edge.v,
                                   w=weights[i] if weights is not None else edge.cost)
            try:
                result = routing.compute_routes(net, [A, Z], BOTH, metric=metric,
                                                scenario=scenario)
            except RotaError:
                snapped = conditions.snap([A, Z])[0]
                assert not (snapped["A"] in graph and snapped["Z"] in graph
                            and nx.has_path(graph, snapped["A"], snapped["Z"]))
                continue
            snapped = conditions.snap([A, Z])[0]
            want = nx.dijkstra_path(graph, snapped["A"], snapped["Z"], weight="w")
            link = result.links[0]
            nodes = {v: k for k, v in net.nodes.items()}
            got = [nodes[tuple(c)] for c in link.coords]
            if got[0] != snapped["A"]:
                got.reverse()
            assert nx.path_weight(graph, got, "w") == pytest.approx(
                nx.path_weight(graph, want, "w"))


# ---- fastest route and travel time ------------------------------------------------
def test_fastest_prefers_the_quick_road():
    net = grid_net(highway=lambda r, c: "motorway" if r == 6 else "residential")
    results = routing.compute_all(net, [A, Z], BOTH)
    short, fast = results["shortest"], results["fastest"]
    assert fast.total_km > short.total_km and fast.minutes < short.minutes
    assert short.metric == "shortest" and fast.metric == "fastest"


def test_traffic_and_slow_zones_lengthen_time_not_distance():
    net = grid_net()
    free = routing.compute_all(net, [A, Z], BOTH)
    jam = routing.compute_all(net, [A, Z], BOTH, scenario=Scenario(traffic="jam"))
    assert jam["shortest"].total_km == pytest.approx(free["shortest"].total_km)
    assert jam["shortest"].minutes == pytest.approx(free["shortest"].minutes * 1.6)
    slow = routing.compute_all(net, [A, Z], BOTH,
                               scenario=Scenario([zone(5, 5, 100, "slow", 10)]))
    assert slow["shortest"].total_km == pytest.approx(free["shortest"].total_km)
    assert slow["shortest"].minutes > free["shortest"].minutes
    assert slow["fastest"].minutes < slow["shortest"].minutes     # goes around
    assert slow["shortest"].baseline_minutes == pytest.approx(free["shortest"].minutes)


def test_speed_limits():
    assert costs.parse_maxspeed("50") == 50
    assert costs.parse_maxspeed("30 mph") == pytest.approx(48.28, abs=.01)
    assert costs.parse_maxspeed("['70', '50']") == 50
    assert costs.parse_maxspeed("TR:urban") is None and costs.parse_maxspeed(None) is None
    assert costs.speed_kmh("primary", "100") == 85
    assert costs.speed_kmh("motorway|residential") == 25
    assert costs.speed_kmh("primary", "1000") == costs.MAX_SPEED


# ---- avoiding risk ------------------------------------------------------------------
def test_avoiding_a_risk_layer_goes_around_but_keeps_the_only_road():
    net = grid_net()
    risky = {i: e.length for i, e in enumerate(net.edges)
             if abs(e.coords[0][1] - point("m", 0, 5).lon) < 1e-9
             or abs(e.coords[1][1] - point("m", 0, 5).lon) < 1e-9}
    row5 = {i: m for i, m in risky.items()
            if net.edges[i].coords[0][0] == net.edges[i].coords[1][0] == A.lat}
    plain = routing.compute_routes(net, [A, Z], BOTH, risk={"fire": row5})
    around = routing.compute_routes(net, [A, Z], BOTH, risk={"fire": row5},
                                    scenario=Scenario(avoid=["fire"]))
    assert plain.risk_km["fire"] > 0 and not around.risk_km
    assert around.total_km > plain.total_km and around.avoided == ["fire"]
    forced = routing.compute_routes(net, [A, Z], BOTH, risk={"fire": risky},
                                    scenario=Scenario(avoid=["fire"]))
    assert forced.risk_km["fire"] > 0          # no way around: still connected


# ---- alternatives ---------------------------------------------------------------------
def test_alternatives_differ_and_show_the_closed_normal_road():
    net = grid_net()
    found = routing.alternatives(net, A, Z)
    assert len(found["routes"]) == 3 and found["unobstructed"] is None
    best = found["routes"][0]["distance_km"]
    assert all(r["distance_km"] >= best - 1e-9 for r in found["routes"])
    assert all(r["shared_with_best"] <= config.ALTERNATIVE_MAX_OVERLAP
               for r in found["routes"][1:])
    blocked = routing.alternatives(net, A, Z, "fastest", Scenario([zone(5, 5)]))
    assert blocked["routes"][0]["distance_km"] > best
    assert blocked["unobstructed"]["distance_km"] == pytest.approx(best)
    with pytest.raises(RotaError):
        routing.alternatives(net, A, A)
    wall = Scenario([zone(row, 5, 150) for row in range(11)])
    none = routing.alternatives(net, A, Z, scenario=wall)
    assert not none["routes"] and none["unobstructed"] and none["warnings"]


def test_alternatives_on_a_single_road_return_one():
    net = RoadNetwork()
    net.add_node(1, A.lat, A.lon)
    net.add_node(2, Z.lat, Z.lon)
    net.add_edge(1, 2, 1700, "primary", [net.nodes[1], net.nodes[2]])
    found = routing.alternatives(net, A, Z)
    assert len(found["routes"]) == 1 and found["warnings"]


def test_scenario_validation():
    good = Scenario.from_dict({"zones": [{"lat": 39, "lon": 32, "radius_m": 10 ** 9}],
                               "avoid": ["fire", "nonsense"]})
    assert good.zones[0].radius_m == config.MAX_ZONE_M and good.avoid == ["fire"]
    assert Scenario.from_dict(good.to_dict()) == good
    for bad in ({"zones": [{"lat": 999, "lon": 0, "radius_m": 5}]}, {"traffic": "x"},
                {"zones": [{"lat": float("nan"), "lon": 0, "radius_m": 5}]}, {"zones": [1]},
                {"zones": [{"lat": 0, "lon": 0, "radius_m": 50, "kind": "x"}]}, [1]):
        with pytest.raises(ProjectError):
            Scenario.from_dict(bad)


# ---- network data -----------------------------------------------------------------------
def test_osm_tags_reach_the_network_and_old_files_still_load(tmp_path):
    elements = [{"type": "node", "id": i, "lat": 39.9, "lon": 32.8 + i * .001} for i in (1, 2)]
    elements.append({"type": "way", "id": 5, "nodes": [1, 2], "tags": {
        "highway": "primary", "maxspeed": "80", "bridge": "yes", "tunnel": "no"}})
    net = RoadNetwork.from_osm([elements])
    net.save(tmp_path / "g.gz")
    loaded = RoadNetwork.load(tmp_path / "g.gz")
    assert (loaded.edges[0].speed, loaded.edges[0].flags, loaded.detailed) == (68.0, "b", True)
    from rota.fileio import write_json_gz
    write_json_gz(tmp_path / "old.gz", {"format": 1, "nodes": [[1, 39.9, 32.8], [2, 39.9, 32.81]],
                  "edges": [[1, 2, 850.0, "primary", [[39.9, 32.8], [39.9, 32.81]]]]})
    old = RoadNetwork.load(tmp_path / "old.gz")
    assert not old.detailed and old.edges[0].speed == 50


def test_graphml_keeps_speed_and_bridges(tmp_path):
    keys = ("y", "x", "length", "highway", "maxspeed", "bridge")
    text = "<graphml>" + "".join(f'<key id="{k}" attr.name="{k}"/>' for k in keys) + "<graph>"
    for node, lon in (("1", 32.8), ("2", 32.81)):
        text += (f'<node id="{node}"><data key="y">39.9</data>'
                 f'<data key="x">{lon}</data></node>')
    text += ('<edge source="1" target="2"><data key="highway">primary</data>'
             '<data key="length">850</data><data key="maxspeed">60</data>'
             '<data key="bridge">yes</data></edge></graph></graphml>')
    (tmp_path / "a.graphml").write_text(text, encoding="utf-8")
    edge = import_graphml(tmp_path / "a.graphml").edges[0]
    assert edge.speed == 51 and edge.flags == "b"


# ---- risk data ------------------------------------------------------------------------------
def square(south, west, north, east):
    return [(south, west), (south, east), (north, east), (north, west), (south, west)]


def test_cells_polygon_with_hole_and_split_outline():
    cells = Cells()
    outer = square(39.900, 32.800, 39.920, 32.820)
    hole = square(39.905, 32.805, 39.915, 32.815)
    cells.polygon([outer[:3], outer[2:], hole])         # outline given in two pieces
    assert cells.contains(39.902, 32.802) and cells.contains(39.918, 32.818)
    assert not cells.contains(39.910, 32.810) and not cells.contains(39.930, 32.810)
    clipped = Cells()
    clipped.polygon([square(30, 20, 50, 40)], clip=(39.9, 32.8, 39.91, 32.81))
    assert clipped.contains(39.905, 32.805) and clipped.count() < 600
    assert Cells.from_data(cells.to_data()).rows == cells.rows


def test_cells_disk_and_merge():
    cells = Cells()
    cells.disk(39.9, 32.8, 200)
    assert cells.contains(39.9, 32.8) and cells.contains(39.9015, 32.8)
    assert not cells.contains(39.903, 32.8)
    row = row_of(39.9)
    other = Cells()
    for first, last in ((5, 7), (8, 9), (20, 22), (6, 6)):
        other.add(row, first, last)
    assert other.tidy().rows[row] == [[5, 9], [20, 22]]
    assert other.has(row, 9) and not other.has(row, 10) and not other.has(row, 4)


def test_building_rules():
    assert building_year("1985-06-01") == 1985 and building_year("~1970s") == 1970
    assert building_year("C19") == 1800 and building_year("unknown") is None
    assert is_building_risk(1980, 2) and not is_building_risk(2015, 20)
    assert is_building_risk(None, 12) and not is_building_risk(None, 3)


def png(height_at, filters=(0, 1, 2, 3, 4), channels=3):
    """A terrarium tile, using every PNG filter type."""
    rows = []
    for y in range(256):
        row = bytearray()
        for x in range(256):
            value = int(height_at(x, y)) + 32768
            row += bytes([value >> 8, value & 255, (x * 7) & 255, 255][:channels])
        rows.append(row)
    raw, previous = bytearray(), bytearray(256 * channels)
    for y, row in enumerate(rows):
        method = filters[y % len(filters)]
        raw.append(method)
        for i, value in enumerate(row):
            left = row[i - channels] if i >= channels else 0
            up = previous[i]
            corner = previous[i - channels] if i >= channels else 0
            guess = left + up - corner
            a, b, c = abs(guess - left), abs(guess - up), abs(guess - corner)
            paeth = left if a <= b and a <= c else up if b <= c else corner
            raw.append((value - [0, left, up, (left + up) >> 1, paeth][method]) & 255)
        previous = row

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(
            ">I", zlib.crc32(kind + body))

    header = struct.pack(">IIBBBBB", 256, 256, 8, 2 if channels == 3 else 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


@pytest.mark.parametrize("channels", (3, 4))
def test_png_decoder(channels):
    rng = random.Random(1)
    wanted = [rng.randrange(-400, 5000) for _ in range(256 * 256)]
    heights = T.decode_png(png(lambda x, y: wanted[y * 256 + x], channels=channels))
    assert list(heights) == wanted
    for bad in (b"nonsense", png(lambda x, y: 0)[:100]):
        with pytest.raises((ValueError, zlib.error, struct.error)):
            T.decode_png(bad)


WATER_LAT = 39.9100


def hazard_elements(box):
    south, west, north, east = box
    geometry = lambda line: [{"lat": a, "lon": b} for a, b in line]
    return [
        {"type": "way", "id": 1, "tags": {"natural": "wood"},
         "geometry": geometry(square(39.9015, 32.8015, 39.9065, 32.8065))},
        {"type": "relation", "id": 2, "tags": {"landuse": "forest"}, "members": [
            {"type": "way", "geometry": geometry(square(39.915, 32.815, 39.918, 32.818))}]},
        {"type": "way", "id": 3, "tags": {"waterway": "river"},
         "geometry": geometry([(WATER_LAT, 32.79), (WATER_LAT, 32.83)])},
        {"type": "count", "id": 0, "tags": {"ways": "120", "total": "120"}},
        {"type": "way", "id": 4, "center": {"lat": 39.918, "lon": 32.802},
         "tags": {"building": "yes", "start_date": "1975"}},
        {"type": "way", "id": 5, "center": {"lat": 39.902, "lon": 32.818},
         "tags": {"building": "yes", "start_date": "2012", "building:levels": "20"}},
    ]


def hazard_transport(url, body, headers, timeout, cancel):
    query = urllib.parse.parse_qs(body.decode())["data"][0]
    if "highway" in query:
        elements = []
        net = grid_net()
        for node, (lat, lon) in net.nodes.items():
            elements.append({"type": "node", "id": node + 1, "lat": lat, "lon": lon})
        for i, edge in enumerate(net.edges):
            elements.append({"type": "way", "id": i, "nodes": [edge.u + 1, edge.v + 1],
                             "tags": {"highway": "residential"}})
    else:
        elements = hazard_elements((39.9, 32.8, 39.92, 32.82))
    return 200, {}, json.dumps({"elements": elements}).encode()


def valley_png(x, y, z=config.TERRAIN_ZOOM):
    """Flat at 900 m; ground near the river latitude is at 850 m, far away higher."""
    tx, ty, px, py = T.tile_position(WATER_LAT, 32.81)
    return png(lambda i, j: 850 if abs(j - py) <= 3 else 900, filters=(2,))


class FakeTerrainServer:
    def __init__(self):
        self.calls, self.fail = 0, False

    def __call__(self, url, headers, timeout):
        self.calls += 1
        if self.fail:
            return 503, b""
        return 200, valley_png(0, 0)


def fake_client():
    return OverpassClient(["https://fake/api"], "t", hazard_transport, 0, 0)


def fake_terrain(tmp_path, server):
    return T.Terrain(tmp_path / "terrain", "https://t/{z}/{x}/{y}.png", "t", server, 0)


TILES = [Tile(0, 328, 399)]


def test_hazard_query_and_split():
    query = build_hazard_query(TILES[0])
    for part in ('"natural"', '"waterway"', "out count", "start_date", "out geom"):
        assert part in query
    left, right = Tile(0, 327, 399), Tile(0, 328, 399)
    parts = split_hazard(hazard_elements((0, 0, 0, 0)), [left, right])
    assert [e["id"] for e in parts[right]] == [1, 2, 3, 4, 5]
    assert [e.get("type") for e in parts[left]].count("count") == 1
    assert any(e["id"] == 3 for e in parts[left])       # the river reaches both


def test_read_osm_counts_each_item_once():
    elements = hazard_elements((0, 0, 0, 0))
    forest, water, buildings, stats = read_osm(
        [elements, [e for e in elements if e["type"] != "count"]], (39.9, 32.8, 39.92, 32.82))
    assert stats == {"buildings_total": 120, "buildings_dated": 2, "buildings_old": 1,
                     "buildings_tall_undated": 0, "forest_areas": 2, "waterways": 1}
    assert len(water) == 1 and len(buildings) == 2
    assert forest.contains(39.904, 32.804) and forest.contains(39.9165, 32.8165)


def test_build_hazards_and_road_index(tmp_path):
    net = grid_net()
    server = FakeTerrainServer()
    data = build_hazards(TILES, net, fake_client(), TileCache(tmp_path, "hazard-v1"),
                         fake_terrain(tmp_path, server))
    assert data.stats["terrain"] == "ok" and server.calls > 0
    flood = data.cells("flood")
    assert flood.contains(WATER_LAT, 32.81) and not flood.contains(39.901, 32.81)
    risk = index_roads(net, data)
    lats = lambda layer: [net.edges[i].coords[0][0] for i in risk[layer]]
    assert risk["fire"] and risk["flood"] and risk["quake"]
    assert all(abs(lat - WATER_LAT) < .006 for lat in lats("flood"))
    assert all(lat > 39.915 for lat in lats("quake"))       # only near the 1975 building
    assert all(0 < metres <= net.edges[i].length + 1e-6
               for layer in risk.values() for i, metres in layer.items())
    data.save(tmp_path / "h.gz")
    again = HazardData.load(tmp_path / "h.gz")
    assert index_roads(net, again) == risk
    calls = server.calls
    build_hazards(TILES, net, fake_client(), TileCache(tmp_path, "hazard-v1"),
                  fake_terrain(tmp_path, server))
    assert server.calls == calls                    # everything came from the cache
    (tmp_path / "h.gz").write_bytes(b"damaged")
    with pytest.raises(ProjectError):
        HazardData.load(tmp_path / "h.gz")


def test_missing_height_data_keeps_the_rest(tmp_path):
    server = FakeTerrainServer()
    server.fail = True
    data = build_hazards(TILES, grid_net(), fake_client(), TileCache(tmp_path, "hazard-v1"),
                         fake_terrain(tmp_path, server))
    assert data.stats["terrain"] == "failed" and "flood" not in data.areas
    assert data.cells("fire") and data.cells("quake")


def test_bridges_and_underpasses_count_without_downloads():
    net = grid_net(3)
    net.edges[0].flags, net.edges[1].flags, net.edges[2].flags = "b", "t", "f"
    risk = index_roads(net)
    assert set(risk["quake"]) == {0, 1} and set(risk["flood"]) == {1, 2} and not risk["fire"]


def test_geojson_import(tmp_path):
    clip = (39.9, 32.8, 39.92, 32.82)
    ring = [[lon, lat] for lat, lon in square(39.901, 32.801, 39.904, 32.804)]
    path = tmp_path / "a.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [32.81, 39.91]}},
        {"type": "Feature", "geometry": {"type": "LineString",
                                         "coordinates": [[32.81, 39.915], [32.815, 39.915]]}},
        {"type": "Feature", "geometry": None}]}), encoding="utf-8")
    item = import_geojson(path, "flood", "DSİ", clip)
    for place in ((39.902, 32.802), (39.91, 32.81), (39.915, 32.812)):
        assert item["cells"].contains(*place)
    for bad in ('{"type": "Polygon", "coordinates": [[[500, 1], [1, 2], [500, 1]]]}',
                '{"type": "Point", "coordinates": [10, 10]}', "[1, 2]", "nonsense"):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(ProjectError):
            import_geojson(path, "flood", "x", clip)


# ---- the whole flow through the service -----------------------------------------------
def make_service(tmp_path, server):
    return AppService(
        tmp_path, settings={"overpass_endpoints": ["x"]},
        client_factory=lambda _s: fake_client(),
        terrain_factory=lambda store, _s: fake_terrain(store.root, server))


def finish(service, reply):
    service.tasks.wait(30)
    status = service.tasks.status()
    assert status["id"] == reply["task"] and status["state"] == "done", status
    return status["result"]


def test_service_risk_scenario_alternatives_and_sharing(tmp_path):
    server = FakeTerrainServer()
    service = make_service(tmp_path, server)
    points = [{"id": p.id, "lat": p.lat, "lon": p.lon} for p in (A, Z)]
    built = finish(service, service.build("Risk", points, risk=True))
    slug = built["slug"]
    assert built["warning"] == ""
    opened = finish(service, service.open(slug))
    assert opened["risk"]["data"]["stats"]["buildings_total"] > 0
    assert not opened["risk"]["outdated"]
    for layer in ("fire", "quake", "flood"):
        assert len(service.layer(slug, layer)) > 12
    scenario = {"zones": [{"lat": A.lat, "lon": 32.81, "radius_m": 120}], "traffic": "busy"}
    done = finish(service, service.compute(slug, BOTH, scenario))
    assert set(done["results"]) == {"shortest", "fastest"}
    assert done["results"]["shortest"]["zones"] == 1
    other = finish(service, service.alternatives(slug, "A", "Z", "fastest", scenario, BOTH))
    assert other["routes"]
    service.save_scenario(slug, scenario)
    assert service.project(slug)["scenario"]["traffic"] == "busy"
    saved = service.save_route(slug, "engelli")
    assert saved["routes"][0]["zones"] == 1
    assert service.load_route(slug, "engelli")["scenario"]["zones"]
    for kind in ("report", "links", "package"):
        name, _, write = service.export(kind, slug)
        write(tmp_path / name)
    assert "HARİTADAKİ ENGELLER" in (tmp_path / f"{slug}-rapor.txt").read_text(encoding="utf-8")

    geo = tmp_path / "x.geojson"
    geo.write_text(json.dumps({"type": "Point", "coordinates": [32.81, 39.912]}))
    imported = finish(service, service.risk_import(slug, geo, "fire", "AFAD"))
    assert imported["risk"]["data"]["imports"] == [{"name": "AFAD", "layer": "fire"}]
    again = finish(service, service.risk_download(slug, refresh=True))
    assert again["risk"]["data"]["imports"]              # kept on update
    cleared = finish(service, service.risk_clear_imports(slug))
    assert not cleared["risk"]["data"]["imports"] and cleared["risk"]["data"]["downloaded"]

    copy = finish(service, service.import_package(tmp_path / f"{slug}.rota"))["slug"]
    assert service.store.load_hazards(copy) and service.store.load_scenario(copy).zones
    assert service.store.load_saved(copy, "engelli")[1].zones


def test_risk_failure_still_builds_the_roads(tmp_path):
    server = FakeTerrainServer()

    def broken_hazards(url, body, headers, timeout, cancel):
        if "waterway" in urllib.parse.parse_qs(body.decode())["data"][0]:
            return 502, {}, b""
        return hazard_transport(url, body, headers, timeout, cancel)

    service = AppService(
        tmp_path, settings={"overpass_endpoints": ["x"]},
        client_factory=lambda _s: OverpassClient(["https://f/api"], "t", broken_hazards, 0, 0),
        terrain_factory=lambda store, _s: fake_terrain(store.root, server))
    points = [{"id": p.id, "lat": p.lat, "lon": p.lon} for p in (A, Z)]
    built = finish(service, service.build("Yarim", points, risk=True))
    assert "tamamlanamadı" in built["warning"]
    opened = finish(service, service.open(built["slug"]))
    assert opened["risk"]["data"] is None


def test_old_project_is_upgraded_offline(tmp_path):
    store = ProjectStore(tmp_path)
    project = Project("Eski", [A, Z], coverage="corridor")
    pipeline.build_project(store, project, fake_client())
    net = store.load_network(project.slug)
    net.detailed = False
    store.save_network(project.slug, net)
    upgraded = pipeline.open_network(store, project)
    assert upgraded.detailed and store.load_network(project.slug).detailed
    for tile in project.tiles:                      # without the parts: left as it is
        pipeline.tile_cache(store).delete(Tile.from_key(tile))
    store.save_network(project.slug, net)
    assert not pipeline.open_network(store, project).detailed


def test_old_saved_route_files_open(tmp_path):
    store = ProjectStore(tmp_path)
    result = routing.compute_routes(grid_net(), [A, Z], BOTH).to_dict()
    for key in ("metric", "minutes", "baseline_minutes", "risk_km", "traffic", "zones",
                "avoided"):
        del result[key]
    for link in result["links"]:
        del link["minutes"], link["risk"]
    folder = store.folder("p") / "routes"
    folder.mkdir(parents=True)
    (folder / "r.json").write_text(json.dumps({"name": "r", "result": result}))
    results, scenario = store.load_saved("p", "r")
    assert results["shortest"].minutes is None and not scenario.zones
