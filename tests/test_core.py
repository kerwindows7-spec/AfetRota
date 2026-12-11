"""Run with:  python -m pytest      (no internet and no Qt needed)"""
import itertools
import json
import math
import random
import ssl
import threading
import urllib.error
import urllib.parse
import zipfile

import pytest

from rota import pipeline, routing as R
from rota.app.service import AppService
from rota.app.tiles import TileProxy
from rota.coverage import Tile, corridors, plan_tiles
from rota.download import (OverpassClient, TileCache, download_tiles, group_tiles,
                           split_elements)
from rota.errors import Cancelled, DownloadError, GraphError, ProjectError, RotaError
from tools import collect_licenses
from rota.geo import haversine_m, projector, segment_rect_distance
from rota.graphml_import import import_graphml
from rota.models import Point, Project, read_points_csv, write_points_csv
from rota.network import RoadNetwork
from rota.sample_ankara import ANKARA
from rota.storage import ProjectStore, slugify

PTS = [Point("A", 39.900, 32.800), Point("B", 39.900, 32.820), Point("C", 39.920, 32.820)]


def grid_elements():
    """A tiny town: a 3x3 street grid covering PTS."""
    ids = {(r, c): 100 + r * 3 + c for r in range(3) for c in range(3)}
    els = [{"type": "node", "id": ids[r, c], "lat": 39.9 + r * .01, "lon": 32.8 + c * .01}
           for r, c in ids]
    for i in range(3):
        els.append({"type": "way", "id": 1 + i, "nodes": [ids[i, c] for c in range(3)],
                    "tags": {"highway": "residential"}})
        els.append({"type": "way", "id": 11 + i, "nodes": [ids[r, i] for r in range(3)],
                    "tags": {"highway": "primary"}})
    return els


class FakeServer:
    def __init__(self, script=()):
        self.script, self.calls = list(script), []

    def __call__(self, url, body, headers, timeout, cancel):
        self.calls.append((url, urllib.parse.parse_qs(body.decode())["data"][0], headers))
        action = self.script.pop(0) if self.script else "ok"
        if isinstance(action, int):
            return action, {"Retry-After": "0"}, b""
        if isinstance(action, Exception):
            raise action
        if action == "heavy":
            return 200, {}, json.dumps({"elements": [], "remark":
                                        "runtime error: Query timed out"}).encode()
        if action == "junk":
            return 200, {}, b"<html>busy"
        return 200, {}, json.dumps({"elements": grid_elements()}).encode()


def client(server):
    return OverpassClient(["https://one/api", "https://two/api"], "test/1", server, 0, 0)


@pytest.fixture
def store(tmp_path):
    return ProjectStore(tmp_path)


# ---- planning -------------------------------------------------------------
def test_sample_and_plan_cover_every_point():
    assert len(ANKARA) == 50 and len({p.id for p in ANKARA}) == 50
    tiles = plan_tiles(ANKARA)
    for p in ANKARA:
        assert any(s <= p.lat <= n and w <= p.lon <= e for s, w, n, e in
                   (t.bbox for t in tiles))
    assert len(tiles) < len(corridors(ANKARA))


def test_every_corridor_sample_is_inside_a_tile():
    boxes = [t.bbox for t in plan_tiles(ANKARA)]
    for a, b, _ in corridors(ANKARA):
        for i in range(101):
            lat, lon = (a[k] + (b[k] - a[k]) * i / 100 for k in (0, 1))
            assert any(s - 1e-9 <= lat <= n + 1e-9 and w - 1e-9 <= lon <= e + 1e-9
                       for s, w, n, e in boxes)


def test_negative_coordinates_and_tile_children():
    pts = [Point("a", -33.45, -70.66), Point("b", -33.50, -70.60)]
    assert plan_tiles(pts) and plan_tiles(pts, "area")
    t = Tile(0, -707, -335)
    kids = t.children()
    assert len(kids) == 4 and min(k.bbox[0] for k in kids) == t.bbox[0]
    assert max(k.bbox[3] for k in kids) == t.bbox[3]
    assert Tile.from_key(kids[0].key) == kids[0]


def test_segment_rect_distance():
    rect = (0, 0, 1, 1)
    assert segment_rect_distance((-1, .5), (2, .5), rect) == 0
    assert segment_rect_distance((2, 0), (2, 1), rect) == pytest.approx(1)


# ---- downloading ----------------------------------------------------------
def test_download_resumes_without_refetching(tmp_path):
    cache, tiles = TileCache(tmp_path), [Tile(0, i, 0) for i in range(5)]
    broken = FakeServer(["ok", "ok"] + [OSError("offline")] * 100)
    with pytest.raises(DownloadError):
        download_tiles(tiles, cache, client(broken), block=1)
    assert sum(cache.load(t) is not None for t in tiles) == 2
    assert len(broken.calls) == 2 + 3 * OverpassClient.ATTEMPTS     # gives up early
    good = FakeServer()
    assert download_tiles(tiles, cache, client(good), block=1) == tiles
    assert len(good.calls) == 3


def test_retry_switches_server_and_identifies_app(tmp_path):
    server = FakeServer([429, 504, "junk", "ok"])
    download_tiles([Tile(0, 0, 0)], TileCache(tmp_path), client(server))
    assert [c[0] for c in server.calls][:2] == ["https://one/api", "https://two/api"]
    assert server.calls[0][2]["User-Agent"] == "test/1"
    assert '"highway"~' in server.calls[0][1]


def test_heavy_tile_is_split_and_remembered(tmp_path):
    cache, tile = TileCache(tmp_path), Tile(0, 3, 4)
    server = FakeServer(["heavy"])
    assert download_tiles([tile], cache, client(server)) == sorted(tile.children())
    assert cache.load(tile) is None and len(server.calls) == 5
    again = FakeServer()
    assert download_tiles([tile], cache, client(again)) == sorted(tile.children())
    assert not again.calls
    cache.delete(tile)
    assert not cache.is_split(tile)


def test_damaged_tile_is_downloaded_again(tmp_path):
    cache, tile = TileCache(tmp_path), Tile(0, 0, 0)
    download_tiles([tile], cache, client(FakeServer()))
    cache.path(tile).write_bytes(cache.path(tile).read_bytes()[:20])
    server = FakeServer()
    download_tiles([tile], cache, client(server))
    assert len(server.calls) == 1 and cache.load(tile)


def test_cancel(tmp_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        download_tiles([Tile(0, 0, 0)], TileCache(tmp_path), client(FakeServer()), cancel=cancel)


def test_no_partial_files_left(tmp_path):
    download_tiles([Tile(0, 0, 0)], TileCache(tmp_path), client(FakeServer()))
    assert not list(tmp_path.rglob("*.part"))


# ---- network --------------------------------------------------------------
def test_network_from_osm_deduplicates_and_keeps_shape():
    net = RoadNetwork.from_osm([grid_elements(), grid_elements()])
    assert len(net.nodes) == 9 and len(net.edges) == 12
    curved = [{"type": "node", "id": i, "lat": lat, "lon": lon} for i, lat, lon in
              [(1, 0, 0), (2, 0.001, 0.001), (3, 0, 0.002)]]
    curved.append({"type": "way", "id": 1, "nodes": [1, 2, 3], "tags": {"highway": "primary"}})
    net = RoadNetwork.from_osm([curved])
    assert len(net.edges) == 1 and len(net.edges[0].coords) == 3


def test_parallel_roads_and_loops_survive():
    nodes = [{"type": "node", "id": i, "lat": lat, "lon": lon} for i, lat, lon in
             [(1, 0, 0), (2, .001, .001), (3, 0, .002), (4, -.002, .001)]]
    ways = [{"type": "way", "id": i, "nodes": n, "tags": {"highway": "primary"}}
            for i, n in [(1, [1, 2, 3]), (2, [1, 4, 3])]]
    net = RoadNetwork.from_osm([nodes + ways])
    assert {2, 4} & set(net.nodes) and len(net.edges) == 3
    banned = R.blocked_edges(net, [(.001, .001)], 30)       # block one of the two roads
    assert R.nearest_in_pool(net, ["s"], ["t"], {"s": 1, "t": 3}, banned)
    ring = nodes + [{"type": "way", "id": 9, "nodes": [1, 2, 3, 4, 1],
                     "tags": {"highway": "primary"}}]
    assert len(RoadNetwork.from_osm([ring]).nodes) >= 3


def test_save_load_and_damage(tmp_path):
    net = RoadNetwork.from_osm([grid_elements()])
    net.save(tmp_path / "g.gz")
    loaded = RoadNetwork.load(tmp_path / "g.gz")
    assert loaded.nodes == net.nodes and len(loaded.edges) == len(net.edges)
    (tmp_path / "g.gz").write_bytes(b"broken")
    with pytest.raises(GraphError):
        RoadNetwork.load(tmp_path / "g.gz")


# ---- pipeline and storage ---------------------------------------------------
def test_build_open_repair_share(store, tmp_path):
    project = Project("Çankaya İlçesi", PTS)
    pipeline.build_project(store, project, client(FakeServer()))
    folder = store.folder(project.slug)
    (folder / "graph.json.gz").write_bytes(b"x")                     # backup repairs
    assert pipeline.open_network(store, project).edges
    for name in ("graph.json.gz", "graph.backup.json.gz"):           # cache repairs
        (folder / name).write_bytes(b"x")
    net = pipeline.open_network(store, store.load(project.slug))
    result = R.compute_routes(net, PTS, {p.id: R.STANDARD for p in PTS})
    store.save_route(project.slug, "Deneme rotası", result)
    store.export_package(project.slug, tmp_path / "p.rota")
    other = ProjectStore(tmp_path / "other")
    copy = other.import_package(tmp_path / "p.rota")
    stem = other.list_routes(copy.slug)[0][0]
    assert other.load_route(copy.slug, stem).total_km == pytest.approx(result.total_km)
    assert other.load_network(copy.slug).edges
    assert other.import_package(tmp_path / "p.rota").slug.endswith("-2")


def test_failed_rebuild_keeps_old_project(store):
    project = Project("x", PTS)
    pipeline.build_project(store, project, client(FakeServer()))
    changed = Project("x", PTS + [Point("D", 41.0, 29.0)], slug=project.slug)
    with pytest.raises(DownloadError):
        pipeline.build_project(store, changed, client(FakeServer([OSError()] * 999)))
    assert len(store.load("x").points) == 3 and store.load_network("x").edges


def test_hostile_or_wrong_package(store, tmp_path):
    with zipfile.ZipFile(tmp_path / "bad.rota", "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(ProjectError):
        store.import_package(tmp_path / "bad.rota")
    assert not store.list() and not (store.root / "evil.txt").exists()


def test_slug_and_csv(tmp_path):
    assert slugify("İzmir Şehir!") == "izmir-sehir" and slugify("CON") != "con"
    assert slugify("東京") == "proje"
    write_points_csv(tmp_path / "a.csv", PTS)
    assert read_points_csv(tmp_path / "a.csv") == PTS
    (tmp_path / "b.csv").write_text("id;lat;lon\nA;39,9;32,8\n", encoding="utf-8")
    assert read_points_csv(tmp_path / "b.csv") == [Point("A", 39.9, 32.8)]


# ---- GraphML import (the format written by osmnx.save_graphml) ---------------
def test_import_graphml(tmp_path):
    nx = pytest.importorskip("networkx")
    g = nx.MultiDiGraph(crs="epsg:4326")
    g.add_node(1, x="32.80", y="39.90")
    g.add_node(2, x="32.81", y="39.90")
    g.add_node(3, x="32.82", y="39.90")
    g.add_node(4, x="33.5", y="40.5")                # disconnected: dropped
    g.add_node(5, x="33.6", y="40.5")
    shape = "LINESTRING (32.81 39.9, 32.805 39.901, 32.8 39.9)"
    for u, v in ((1, 2), (2, 1)):
        g.add_edge(u, v, length="900.5", highway="['residential', 'service']", geometry=shape)
    g.add_edge(2, 3, length="850", highway="service")
    g.add_edge(4, 5, length="1", highway="primary")
    nx.write_graphml(g, tmp_path / "old.graphml")
    net = import_graphml(tmp_path / "old.graphml")
    assert len(net.nodes) == 3 and len(net.edges) == 2
    first = net.edges[net.adj["1"]["2"]]
    assert first.cost == 900.5 and len(first.coords) == 3
    start = net.nodes[first.u]
    assert haversine_m(*first.coords[0], *start) < 1          # oriented u -> v
    assert net.edges[net.adj["2"]["3"]].cost == 85000


# ---- routing ----------------------------------------------------------------
def random_net(seed, n=60):
    rng = random.Random(seed)
    net = RoadNetwork()
    for i in range(n):
        net.add_node(i, 39.9 + rng.random() * .1, 32.8 + rng.random() * .1)
    pairs = [(i, rng.randrange(i)) for i in range(1, n)]
    pairs += [tuple(rng.sample(range(n), 2)) for _ in range(n)]
    for u, v in pairs:
        a, b = net.nodes[u], net.nodes[v]
        net.add_edge(u, v, haversine_m(*a, *b) * (1 + rng.random()),
                     rng.choice(["primary", "residential", "service"]), [a, b])
    return net, rng


def original_logic(nx, graph, cats, nodes):
    """The route-choosing code of the first version, kept as a reference."""
    act = [p for r in ("std", "pri", "sec", "ter") for p in cats[r]]
    pm = {}
    for s in act:
        ds, tr = nx.single_source_dijkstra(graph, nodes[s], weight="weight")
        for t in act:
            if s != t and nodes[t] in tr:
                pm[s, t] = (ds[nodes[t]], tr[nodes[t]])
    paths = []

    def mst(group):
        K = nx.Graph()
        for u, v in itertools.combinations(group, 2):
            if (u, v) in pm:
                K.add_edge(u, v, weight=pm[u, v][0])
        paths.extend(nx.minimum_spanning_tree(K).edges())

    pri, sec, ter, std = cats["pri"], cats["sec"], cats["ter"], cats["std"]
    if not (pri or sec or ter):
        mst(std)
    else:
        def route_nearest(src, pool):
            if not pool:
                return
            for s in src:
                options = [(pm[s, t][0], t) for t in pool if s != t and (s, t) in pm]
                if options:
                    paths.append((s, min(options)[1]))
        for s, p in [(std, ter or sec or pri), (ter, sec or pri), (sec, pri)]:
            route_nearest(s, p)
        mst(pri or sec or ter)
    return sorted(tuple(sorted(p)) for p in paths)


@pytest.mark.parametrize("seed", range(300))
def test_same_connections_as_first_version(seed):
    nx = pytest.importorskip("networkx")
    net, rng = random_net(seed)
    points = [Point(f"p{i}", *net.nodes[i]) for i in rng.sample(range(60), 9)]
    roles = {p.id: rng.choice([R.STANDARD] if seed % 3 == 0 else
                              [R.STANDARD, R.PRIMARY, R.SECONDARY, R.TERTIARY])
             for p in points}
    graph = nx.Graph()
    for e in net.edges:
        graph.add_edge(e.u, e.v, weight=e.cost)
    cats = {key: [p.id for p in points if roles[p.id] == role] for key, role in
            [("std", R.STANDARD), ("pri", R.PRIMARY), ("sec", R.SECONDARY),
             ("ter", R.TERTIARY)]}
    nodes = {p.id: net.nearest_node(p.lat, p.lon)[0] for p in points}
    expected = original_logic(nx, graph, cats, nodes)
    try:
        result = R.compute_routes(net, points, roles)
    except Exception:
        assert not expected
        return
    assert sorted(tuple(sorted((l.origin, l.destination))) for l in result.links) == expected
    assert result.network_km <= result.total_km + 1e-9


def test_banned_point_forces_detour():
    net = RoadNetwork.from_osm([grid_elements()])
    pts = PTS[:2] + [Point("X", 39.900, 32.810)]
    free = R.compute_routes(net, pts, {"A": R.STANDARD, "B": R.STANDARD})
    ban = R.compute_routes(net, pts, {"A": R.STANDARD, "B": R.STANDARD, "X": R.BANNED})
    assert ban.total_km > free.total_km * 1.5
    projected = projector(39.9)(39.9, 32.81)
    assert all(abs(projector(39.9)(*c)[0] - projected[0]) > 150
               or abs(projector(39.9)(*c)[1] - projected[1]) > 150
               for c in ban.links[0].coords)
    assert "KÜMÜLATİF" in R.text_report(ban)


# ---- the fast search must agree with a full search from every point ------------
def reference_connections(nx, graph, by_role, snapped):
    """One Dijkstra per point and a spanning tree over all pairs (the old way)."""
    act = [p for r in R.ROLES if r != R.BANNED for p in by_role[r]]
    dist = {}
    for s in act:
        reach = nx.single_source_dijkstra_path_length(graph, snapped[s], weight="weight")
        for t in act:
            if s != t and snapped[t] in reach:
                dist[s, t] = reach[snapped[t]]
    chosen = []

    def tree(group):
        K = nx.Graph()
        K.add_nodes_from(group)
        K.add_weighted_edges_from((a, b, dist[a, b]) for a, b in
                                  itertools.combinations(group, 2) if (a, b) in dist)
        chosen.extend(dist[a, b] for a, b in nx.minimum_spanning_tree(K).edges())

    std, pri = by_role[R.STANDARD], by_role[R.PRIMARY]
    sec, ter = by_role[R.SECONDARY], by_role[R.TERTIARY]
    top = pri or sec or ter
    if not top:
        tree(std)
    else:
        for sources, pool in ((std, ter or sec or pri), (ter, sec or pri), (sec, pri)):
            for s in sources if pool else []:
                options = [dist[s, t] for t in pool if (s, t) in dist]
                if not options and pri:
                    options = [dist[s, t] for t in pri if (s, t) in dist]
                if options:
                    chosen.append(min(options))
        tree(top)
    return sorted(chosen)


@pytest.mark.parametrize("seed", range(400))
def test_fast_search_gives_shortest_costs_with_bans_and_shared_nodes(seed):
    nx = pytest.importorskip("networkx")
    net, rng = random_net(seed, 50)
    blocked = set(rng.sample(range(len(net.edges)), len(net.edges) // 4))
    graph = nx.Graph()
    graph.add_nodes_from(net.nodes)
    graph.add_weighted_edges_from((e.u, e.v, e.cost) for i, e in enumerate(net.edges)
                                  if i not in blocked)
    ids = [f"p{i}" for i in range(12)]
    snapped = {p: rng.randrange(30) for p in ids}           # duplicates are likely
    roles = [R.STANDARD] if seed % 2 else [R.STANDARD, R.PRIMARY, R.SECONDARY, R.TERTIARY]
    by_role = {r: [] for r in R.ROLES}
    for p in ids:
        by_role[rng.choice(roles)].append(p)
    got = R.connect(net, by_role, snapped, blocked)
    costs = []
    for a, b, path in got:
        assert path[0] == snapped[a] and path[-1] == snapped[b]
        assert all(net.adj[u][v] not in blocked for u, v in zip(path, path[1:]))
        costs.append(sum(net.edges[net.adj[u][v]].cost for u, v in zip(path, path[1:])))
    assert sorted(costs) == pytest.approx(reference_connections(nx, graph, by_role, snapped))


def test_nearest_node_index_matches_full_scan():
    net, rng = random_net(3, 500)
    for _ in range(300):
        lat, lon = 39.7 + rng.random() * .5, 32.6 + rng.random() * .5
        k = math.cos(math.radians(lat))
        want = min(net.nodes, key=lambda n: (net.nodes[n][0] - lat) ** 2
                   + ((net.nodes[n][1] - lon) * k) ** 2)
        assert net.nearest_node(lat, lon)[0] == want
    assert net.nearest_node(10.0, 10.0)[0] in net.nodes


def test_result_extras_and_old_saved_routes():
    net = RoadNetwork.from_osm([grid_elements()])
    pts = PTS[:2] + [Point("X", 39.900, 32.810)]
    result = R.compute_routes(net, pts, {"A": R.STANDARD, "B": R.STANDARD, "X": R.BANNED})
    assert result.baseline_km < result.total_km
    assert sum(result.road_mix.values()) == pytest.approx(result.network_km)
    assert result.links[0].direct_km < result.links[0].distance_km
    old = result.to_dict()
    for key in ("road_mix", "unconnected", "baseline_km", "seconds"):
        del old[key]
    del old["links"][0]["direct_km"]
    assert R.RouteResult.from_dict(old).links[0].direct_km is None


# ---- grouped requests and server health --------------------------------------
def test_blocks_reduce_requests_and_fill_every_tile(tmp_path):
    planned = plan_tiles(ANKARA)
    server, states = FakeServer(), []
    cache = TileCache(tmp_path)
    leaves = download_tiles(planned, cache, client(server),
                            on_tile=lambda t, s: states.append((t, s)))
    assert len(server.calls) == len(group_tiles(planned)) < len(planned) / 2
    assert set(planned) <= set(leaves)
    assert all(cache.load(t) is not None for t in leaves)
    assert {t for t, s in states if s == "done"} == set(leaves)


def test_split_elements_keeps_crossing_roads():
    tiles = [Tile(0, 0, 0), Tile(0, 1, 0), Tile(0, 2, 0)]
    els = [{"type": "node", "id": 1, "lat": .05, "lon": .05},
           {"type": "node", "id": 2, "lat": .05, "lon": .25},     # jumps over tile 1
           {"type": "node", "id": 3, "lat": .05, "lon": .06},
           {"type": "way", "id": 7, "nodes": [1, 2], "tags": {"highway": "primary"}},
           {"type": "way", "id": 8, "nodes": [1, 3], "tags": {"highway": "primary"}}]
    parts = split_elements(els, tiles)
    ids = [sorted(e["id"] for e in parts[t] if e["type"] == "way") for t in tiles]
    assert ids == [[7, 8], [7], [7]]
    assert {e["id"] for e in parts[tiles[1]] if e["type"] == "node"} == {1, 2}


def test_heavy_block_falls_back_to_single_tiles(tmp_path):
    tiles = [Tile(0, 0, 0), Tile(0, 1, 0)]
    server = FakeServer(["heavy"])
    assert download_tiles(tiles, TileCache(tmp_path), client(server)) == tiles
    assert len(server.calls) == 3


def test_broken_server_is_rested(tmp_path):
    def transport(url, body, headers, timeout, cancel):
        calls.append(url)
        if "two" in url:
            raise urllib.error.URLError(ssl.SSLError("WRONG_VERSION_NUMBER"))
        if len(calls) == 1:
            return 502, {}, b""
        return 200, {}, json.dumps({"elements": grid_elements()}).encode()

    calls = []
    flaky = OverpassClient(["https://one/api", "https://two/api"], "t", transport, 0, 0.01)
    download_tiles([Tile(0, i, 0) for i in range(4)], TileCache(tmp_path), flaky, block=1)
    assert sum("two" in url for url in calls) == 1          # not tried again and again


# ---- the application service (what the interface calls) ------------------------
def test_service_build_open_compute_export(tmp_path):
    service = AppService(tmp_path, settings={"overpass_endpoints": ["x"]},
                         client_factory=lambda _s: client(FakeServer()))

    def finish(reply):
        service.tasks.wait(20)
        status = service.tasks.status()
        assert status["id"] == reply["task"] and status["state"] == "done", status
        return status["result"]

    points = [{"id": p.id, "lat": p.lat, "lon": p.lon} for p in PTS]
    assert service.plan(points)["requests"] >= 1
    slug = finish(service.build("Deneme", points))["slug"]
    assert service.build("Deneme", points)["confirm"] == "overwrite"
    with pytest.raises(RotaError):
        service.compute(slug, {"A": "standard", "B": "standard"})     # not open yet
    finish(service.open(slug))
    assert service.roads(slug)[:4] == (4).to_bytes(4, "little")
    finish(service.compute(slug, {"A": "standard", "B": "standard"}))
    assert service.save_route(slug, "r1")["routes"][0]["links"] == 1
    for kind in ("report", "links", "package"):
        name, _, write = service.export(kind, slug)
        write(tmp_path / name)
        assert (tmp_path / name).stat().st_size > 50
    for bad in ("..", "../x", "a/b", "a\\b", "C:", ""):
        with pytest.raises(RotaError):
            service.project(bad)
    service.delete_project(slug)
    assert not service.state()["projects"]


def test_csv_export_is_not_run_as_a_formula(tmp_path):
    service = AppService(tmp_path, settings={})
    name, _, write = service.export("points", points=[{"id": "=cmd()", "lat": 1, "lon": 2}])
    write(tmp_path / name)
    assert "'=cmd()" in (tmp_path / name).read_text(encoding="utf-8-sig")


def test_tile_proxy_offline_returns_nothing_quickly(tmp_path):
    proxy = TileProxy(tmp_path, "http://127.0.0.1:9/{z}/{x}/{y}.png", "t", timeout=1)
    assert proxy.get(1, 0, 0) is None and proxy.get(25, 0, 0) is None
    (tmp_path / "1" / "0").mkdir(parents=True)
    (tmp_path / "1" / "0" / "0.png").write_bytes(b"png")
    assert proxy.get(1, 0, 0) == b"png"


def test_licence_collection(tmp_path):
    collect_licenses.collect(tmp_path, roots=["pytest"])
    assert any("pytest" in f.name for f in (tmp_path / "licenses").iterdir())
