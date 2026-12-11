"""Route calculation. Works fully offline on a loaded RoadNetwork.

Method: minimum spanning tree over the best road connections between the selected
points, with a hierarchy for primary/secondary/tertiary points. "Best" is either the
shortest distance or the shortest estimated travel time (the metric).

Banned points and "block" zones remove roads; "slow" zones lengthen travel time; risk
layers the user wants to avoid make those roads less attractive without removing them.

Speed: instead of one Dijkstra search per point, a single search starts from all
points at once (Mehlhorn, 1988). It yields the same spanning tree, and attaching
points to their nearest higher-level point needs only one more search per level.
"""
import heapq
import itertools
import time
from collections import Counter
from dataclasses import asdict, dataclass, field

from . import config, costs
from .costs import road_group
from .errors import RotaError, check_cancel
from .geo import haversine_m
from .scenario import BLOCK, LAYER_NAMES, Scenario, edges_in_circles

STANDARD, PRIMARY, SECONDARY, TERTIARY, BANNED = (
    "standard", "primary", "secondary", "tertiary", "banned")
ROLES = (STANDARD, PRIMARY, SECONDARY, TERTIARY, BANNED)
ROLE_NAMES = {STANDARD: "Standart", PRIMARY: "Birincil", SECONDARY: "İkincil",
              TERTIARY: "Üçüncül", BANNED: "Yasaklı"}
SHORTEST, FASTEST = "shortest", "fastest"
METRICS = (SHORTEST, FASTEST)
METRIC_NAMES = {SHORTEST: "En kısa yol", FASTEST: "En hızlı yol"}


@dataclass
class Link:
    origin: str
    destination: str
    distance_km: float
    coords: list
    direct_km: float = None         # straight-line distance between the two points
    minutes: float = None           # estimated travel time
    risk: dict = field(default_factory=dict)        # risk layer -> km of this link


@dataclass
class RouteResult:
    roles: dict
    links: list
    total_km: float                 # sum of all links (shared roads counted each time)
    network_km: float               # length of road actually used (shared counted once)
    centrality: list                # [(point id, pass count)] most used first
    warnings: list = field(default_factory=list)
    road_mix: dict = field(default_factory=dict)    # road group -> km of used road
    unconnected: int = 0            # selected points outside the largest connected group
    baseline_km: float = None       # total_km without any obstacle (same links)
    seconds: float = None           # calculation time
    metric: str = SHORTEST
    minutes: float = None           # sum of the links' travel times
    baseline_minutes: float = None
    risk_km: dict = field(default_factory=dict)     # risk layer -> km of used road
    traffic: str = "free"
    zones: int = 0                  # number of block / slow zones taken into account
    avoided: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "RouteResult":
        data = dict(data)
        data["links"] = [Link(**link) for link in data["links"]]
        data["centrality"] = [tuple(row) for row in data["centrality"]]
        return cls(**data)


def blocked_edges(net, centres, radius_m=config.BANNED_RADIUS_M) -> set:
    """All roads within radius_m of any of the (lat, lon) centres."""
    return set().union(*edges_in_circles(net, [(lat, lon, radius_m) for lat, lon in centres]))


class Conditions:
    """What a scenario and the risk data mean for the roads of one network."""

    def __init__(self, net, scenario=None, risk=None, banned=()):
        self.net = net
        self.scenario = scenario or Scenario()
        self.risk = risk or {}              # layer -> {edge index: metres at risk}
        zones = self.scenario.zones
        inside = edges_in_circles(net, [(z.lat, z.lon, z.radius_m) for z in zones])
        self.closed = set()                 # closed by block zones
        self.slow = {}                      # edge index -> travel time factor
        for zone, edges in zip(zones, inside):
            if zone.kind == BLOCK:
                self.closed |= edges
            else:
                for index in edges:
                    self.slow[index] = max(zone.factor, self.slow.get(index, 1.0))
        self.banned = blocked_edges(net, banned)
        self.blocked = self.closed | self.banned
        self.avoided = [layer for layer in self.scenario.avoid if self.risk.get(layer)]

    @property
    def restricted(self) -> bool:
        return bool(self.blocked or self.slow or self.avoided)

    def seconds(self, index, with_zones=True) -> float:
        edge = self.net.edges[index]
        value = costs.seconds(edge.length, edge.speed, edge.highway, self.scenario.traffic)
        return value * self.slow.get(index, 1.0) if with_zones else value

    def weights(self, metric, restricted=True):
        """Routing weight per edge, or None for the plain shortest-distance weights."""
        edges = self.net.edges
        if metric == FASTEST:
            weights = [self.seconds(i, restricted) * (edge.cost / edge.length if edge.length
                                                       else 1.0)    # same road penalty
                       for i, edge in enumerate(edges)]
        elif restricted and self.avoided:
            weights = [edge.cost for edge in edges]
        else:
            return None
        if restricted:
            for layer in self.avoided:
                for index, metres in self.risk[layer].items():
                    share = min(1.0, metres / max(edges[index].length, 1.0))
                    weights[index] *= 1.0 + (config.AVOID_FACTOR - 1.0) * share
        return weights

    def measure(self, edge_indices) -> tuple:
        """(metres, seconds, {layer: metres at risk}) over these edges."""
        metres = secs = 0.0
        risk = Counter()
        for index in edge_indices:
            metres += self.net.edges[index].length
            secs += self.seconds(index)
            for layer, edges in self.risk.items():
                if index in edges:
                    risk[layer] += edges[index]
        return metres, secs, risk

    def snap(self, points) -> tuple:
        """({point id: road node}, warnings). A point inside a closed zone is joined to
        the nearest road that is still open."""
        net, closed = self.net, self.closed

        def open_node(node):
            return any(index not in closed for index in net.adj[node].values())

        snapped, warnings = {}, []
        for point in points:
            node, gap = net.nearest_node(point.lat, point.lon)
            if closed and not open_node(node):
                node, gap = net.nearest_node(point.lat, point.lon, open_node)
            if any(z.kind == BLOCK
                   and haversine_m(point.lat, point.lon, z.lat, z.lon) <= z.radius_m
                   for z in self.scenario.zones):
                warnings.append(f"{point.id}: yol kapatma alanının içinde. Rota en yakın "
                                f"açık yola kadar gider ({gap:.0f} m uzakta).")
            elif gap > config.FAR_SNAP_WARNING_M:
                warnings.append(f"{point.id}: en yakın yol {gap / 1000:.1f} km uzakta "
                                "(harita bu noktayı kapsamıyor olabilir).")
            snapped[point.id] = node
        return snapped, warnings


class Search:
    """Dijkstra from several start nodes at once: every settled node knows which
    start is nearest (owner), how far it is (dist) and the way back (previous)."""

    def __init__(self, net, starts, blocked=frozenset(), weights=None):
        self.net, self.blocked = net, blocked
        edges = net.edges
        self.cost = weights.__getitem__ if weights is not None else lambda i: edges[i].cost
        self.dist = {node: 0.0 for node in starts}
        self.owner = {node: node for node in starts}
        self.previous, self.settled = {}, set()
        self._count = itertools.count()         # tie breaker: ids are never compared
        self.heap = [(0.0, next(self._count), node) for node in starts]

    def frontier(self) -> float:
        """Distance of the next node to be settled (infinite when finished)."""
        while self.heap and self.heap[0][2] in self.settled:
            heapq.heappop(self.heap)
        return self.heap[0][0] if self.heap else float("inf")

    def step(self):
        """Settle one node and return it; call only while frontier() is finite."""
        d, _, node = heapq.heappop(self.heap)
        self.settled.add(node)
        for neighbour, index in self.net.adj[node].items():
            if neighbour in self.settled or index in self.blocked:
                continue
            candidate = d + self.cost(index)
            if candidate < self.dist.get(neighbour, float("inf")):
                self.dist[neighbour] = candidate
                self.previous[neighbour] = node
                self.owner[neighbour] = self.owner[node]
                heapq.heappush(self.heap, (candidate, next(self._count), neighbour))
        return node

    def path_to_start(self, node) -> list:
        path = [node]
        while path[-1] in self.previous:
            path.append(self.previous[path[-1]])
        return path


def _check_every(counter, cancel):
    if counter % 4096 == 0:
        check_cancel(cancel)


class _Groups:
    def __init__(self):
        self.parent = {}

    def find(self, item):
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def join(self, a, b) -> bool:
        ra, rb = self.find(a), self.find(b)
        self.parent[ra] = rb
        return ra != rb


def spanning_tree(net, ids, snapped, blocked=frozenset(), cancel=None, weights=None) -> list:
    """Minimum spanning tree of the best road connections between the points.

    Returns [(point a, point b, [node path from a to b])]. Points that cannot reach
    each other end up in separate trees.
    """
    first_at, links = {}, []
    for pid in ids:                     # points sharing a road node: zero-length link
        node = snapped[pid]
        if node in first_at:
            links.append((first_at[node], pid, [node]))
        else:
            first_at[node] = pid
    search = Search(net, list(first_at), blocked, weights)
    groups, candidates = _Groups(), []
    wanted = len(first_at) - 1
    tie = itertools.count()
    steps = 0
    while wanted > 0:
        horizon = search.frontier()
        # every connection not yet discovered costs at least `horizon`, so
        # cheaper candidates can safely be accepted now (Kruskal order)
        while candidates and candidates[0][0] <= horizon and wanted > 0:
            _, _, u, v = heapq.heappop(candidates)
            a, b = search.owner[u], search.owner[v]
            if groups.join(a, b):
                path = search.path_to_start(u)[::-1] + search.path_to_start(v)
                links.append((first_at[a], first_at[b], path))
                wanted -= 1
        if horizon == float("inf"):
            break
        node = search.step()
        steps += 1
        _check_every(steps, cancel)
        for neighbour, index in net.adj[node].items():
            if (neighbour in search.settled and index not in blocked
                    and search.owner[neighbour] != search.owner[node]
                    and groups.find(search.owner[neighbour])
                    != groups.find(search.owner[node])):
                length = search.dist[node] + search.cost(index) + search.dist[neighbour]
                heapq.heappush(candidates, (length, next(tie), node, neighbour))
    return links


def nearest_in_pool(net, sources, pool, snapped, blocked=frozenset(), cancel=None,
                    weights=None) -> dict:
    """{source: (pool point, [node path from source])} for every source that can
    reach the pool. One search serves all sources."""
    first_at = {}
    for pid in pool:
        first_at.setdefault(snapped[pid], pid)
    search = Search(net, list(first_at), blocked, weights)
    remaining = {snapped[s] for s in sources}
    steps = 0
    while remaining and search.frontier() != float("inf"):
        remaining.discard(search.step())
        steps += 1
        _check_every(steps, cancel)
    found = {}
    for source in sources:
        node = snapped[source]
        if node in search.settled:
            found[source] = (first_at[search.owner[node]], search.path_to_start(node))
    return found


def connect(net, by_role: dict, snapped: dict, blocked=frozenset(), cancel=None,
            weights=None) -> list:
    """Apply the hierarchy. Returns [(origin, destination, node path)]."""
    std, pri = by_role[STANDARD], by_role[PRIMARY]
    sec, ter = by_role[SECONDARY], by_role[TERTIARY]
    top = pri or sec or ter
    if not top:
        return spanning_tree(net, std, snapped, blocked, cancel, weights)

    def nearest(sources, pool):
        return nearest_in_pool(net, sources, pool, snapped, blocked, cancel, weights)

    chosen = []
    for sources, pool in ((std, ter or sec or pri), (ter, sec or pri), (sec, pri)):
        if not (sources and pool):
            continue
        found = nearest(sources, pool)
        missing = [s for s in sources if s not in found]
        if missing and pri and pool is not pri:         # fall back to primary points
            found.update(nearest(missing, pri))
        chosen += [(s, *found[s]) for s in sources if s in found]
    return chosen + spanning_tree(net, top, snapped, blocked, cancel, weights)


def _edges_of(net, path) -> list:
    return [net.adj[u][v] for u, v in zip(path, path[1:])]


def _line(net, path) -> list:
    """The road shape along a node path."""
    line = [net.nodes[path[0]]]
    for u, v in zip(path, path[1:]):
        edge = net.edges[net.adj[u][v]]
        line.extend((edge.coords if edge.u == u else edge.coords[::-1])[1:])
    return [list(c) for c in line]


def _risk_km(risk) -> dict:
    return {layer: metres / 1000.0 for layer, metres in risk.items() if metres > 0}


def _solve(conditions, metric, points, roles, by_role, snapped, cancel) -> RouteResult:
    """One metric. `points` maps id -> Point."""
    net = conditions.net
    active = [p for r in ROLES if r != BANNED for p in by_role[r]]
    connections = connect(net, by_role, snapped, conditions.blocked, cancel,
                          conditions.weights(metric))
    if not connections:
        raise RotaError("Rota bulunamadı: kapalı / yasaklı alanlar geçişe izin vermiyor "
                        "veya seçilen roller bağlantı oluşturmuyor.")
    warnings = []
    links, passes = [], Counter()
    at_node = {}
    for pid in active:
        at_node.setdefault(snapped[pid], []).append(pid)
    groups, used = _Groups(), set()
    for a, b, path in connections:
        edges = _edges_of(net, path)
        used.update(edges)
        metres, secs, risk = conditions.measure(edges)
        for node in path:
            passes.update(at_node.get(node, ()))
        direct = haversine_m(points[a].lat, points[a].lon, points[b].lat, points[b].lon)
        links.append(Link(a, b, metres / 1000.0, _line(net, path), direct / 1000.0,
                          secs / 60.0, _risk_km(risk)))
        groups.join(a, b)
    sizes = Counter(groups.find(p) for p in active)
    main = max(sizes, key=sizes.get)
    outside = [p for p in active if groups.find(p) != main]
    if outside:
        names = ", ".join(outside[:8]) + (" ..." if len(outside) > 8 else "")
        warnings.append("Uyarı: seçili noktaların tamamı tek bir ağda birleşmiyor "
                        f"(ana ağın dışında: {names}).")

    used_metres, _, used_risk = conditions.measure(used)
    mix = Counter()
    for index in used:
        mix[road_group(net.edges[index].highway)] += net.edges[index].length / 1000.0

    baseline_km = baseline_minutes = None
    if conditions.restricted:
        free = connect(net, by_role, snapped, frozenset(), cancel,
                       conditions.weights(metric, restricted=False))
        if len(free) > len(connections):
            warnings.append("Engeller nedeniyle bazı bağlantılar kurulamıyor. Harita "
                            "alanı dar ise projeyi “Geniş alan” kapsamıyla güncelleyin.")
        else:       # sums over links can only be compared for the same link count
            edges = [i for _, _, path in free for i in _edges_of(net, path)]
            baseline_km = sum(net.edges[i].length for i in edges) / 1000.0
            baseline_minutes = sum(conditions.seconds(i, False) for i in edges) / 60.0
    return RouteResult(
        roles={p: r for p, r in roles.items() if r in ROLES and p in points},
        links=links, total_km=sum(link.distance_km for link in links),
        network_km=used_metres / 1000.0, centrality=passes.most_common(),
        warnings=warnings, road_mix=dict(mix), unconnected=len(outside),
        baseline_km=baseline_km, metric=metric,
        minutes=sum(link.minutes for link in links), baseline_minutes=baseline_minutes,
        risk_km=_risk_km(used_risk), traffic=conditions.scenario.traffic,
        zones=len(conditions.scenario.zones), avoided=list(conditions.avoided))


def compute_all(net, points, roles: dict, progress=lambda done, total, text: None,
                cancel=None, metrics=METRICS, scenario=None, risk=None) -> dict:
    """{metric: RouteResult}. roles maps point id -> role; others are ignored.
    risk: {layer: {edge index: metres at risk}} from rota.hazards."""
    started = time.perf_counter()
    by_id = {p.id: p for p in points}
    by_role = {r: [p.id for p in points if roles.get(p.id) == r] for r in ROLES}
    active = [p for p in points if roles.get(p.id) in ROLES and roles[p.id] != BANNED]
    if len(active) < 2:
        raise RotaError("Analiz için en az 2 nokta seçmelisiniz (yasaklılar hariç).")
    total = len(metrics) + 1
    progress(0, total, "Noktalar yola bağlanıyor ve engeller işleniyor...")
    conditions = Conditions(net, scenario, risk,
                            [(by_id[p].lat, by_id[p].lon) for p in by_role[BANNED]])
    snapped, snap_warnings = conditions.snap(active)
    results = {}
    for number, metric in enumerate(metrics, 1):
        check_cancel(cancel)
        progress(number, total, f"{METRIC_NAMES[metric]} ağı hesaplanıyor...")
        result = _solve(conditions, metric, by_id, roles, by_role, snapped, cancel)
        result.warnings[:0] = snap_warnings
        result.seconds = time.perf_counter() - started
        results[metric] = result
    return results


def compute_routes(net, points, roles: dict, progress=lambda done, total, text: None,
                   cancel=None, metric=SHORTEST, scenario=None, risk=None) -> RouteResult:
    """compute_all for a single metric."""
    return compute_all(net, points, roles, progress, cancel, (metric,), scenario, risk)[metric]


# ---- alternative routes between two points -----------------------------------

def _point_to_point(net, start, goal, blocked, weights, cancel):
    """[node path from start to goal] or None."""
    search = Search(net, [start], blocked, weights)
    steps = 0
    while search.frontier() != float("inf"):
        if search.step() == goal:
            return search.path_to_start(goal)[::-1]
        steps += 1
        _check_every(steps, cancel)
    return None


def alternatives(net, origin, destination, metric=SHORTEST, scenario=None, risk=None,
                 banned=(), count=3, progress=lambda done, total, text: None,
                 cancel=None) -> dict:
    """Up to `count` clearly different routes between two Points, best first.

    Method: after each route its roads are made less attractive and the search is
    repeated. "unobstructed" is the route there would be without any block or ban,
    given when it differs from the best open route.
    """
    if origin.id == destination.id:
        raise RotaError("Başlangıç ve bitiş için iki farklı nokta seçin.")
    progress(0, 0, "Alternatif yollar aranıyor...")
    conditions = Conditions(net, scenario, risk, banned)
    snapped, warnings = conditions.snap([origin, destination])
    start, goal = snapped[origin.id], snapped[destination.id]
    base = conditions.weights(metric)
    weights = list(base) if base is not None else [e.cost for e in net.edges]
    plain = list(weights)

    def describe(path, edges):
        metres, secs, risks = conditions.measure(edges)
        return {"coords": _line(net, path), "distance_km": metres / 1000.0,
                "minutes": secs / 60.0, "risk": _risk_km(risks)}

    routes, taken = [], []
    for _ in range(count * 4):
        check_cancel(cancel)
        path = _point_to_point(net, start, goal, conditions.blocked, weights, cancel)
        if path is None:
            break
        edges = _edges_of(net, path)
        length = sum(net.edges[i].length for i in edges) or 1.0
        current = set(edges)
        overlap = [sum(net.edges[i].length for i in other if i in current) / length
                   for other in taken]
        stretched = taken and (sum(plain[i] for i in edges)
                               > config.ALTERNATIVE_MAX_STRETCH * sum(plain[i] for i in taken[0]))
        if not stretched and all(o <= config.ALTERNATIVE_MAX_OVERLAP for o in overlap):
            routes.append({**describe(path, edges),
                           "shared_with_best": overlap[0] if overlap else None})
            taken.append(edges)
            if len(routes) == count or not edges:
                break
        for index in edges:
            weights[index] *= config.ALTERNATIVE_PENALTY

    unobstructed = None
    if conditions.blocked:
        free = _point_to_point(net, *(net.nearest_node(p.lat, p.lon)[0]
                                      for p in (origin, destination)),
                               frozenset(), conditions.weights(metric, restricted=False),
                               cancel)
        if free is not None:
            edges = _edges_of(net, free)
            if conditions.blocked.intersection(edges):
                metres = sum(net.edges[i].length for i in edges)
                secs = sum(conditions.seconds(i, False) for i in edges)
                unobstructed = {"coords": _line(net, free), "distance_km": metres / 1000.0,
                                "minutes": secs / 60.0}
    if not routes:
        warnings.append("Bu iki nokta arasında açık yol yok.")
    elif len(routes) < count:
        warnings.append("Yeterince farklı başka bir yol bulunamadı.")
    return {"origin": origin.id, "destination": destination.id, "metric": metric,
            "routes": routes, "unobstructed": unobstructed, "warnings": warnings}


# ---- text report --------------------------------------------------------------

def duration(minutes: float) -> str:
    total = int(round(minutes))
    if total < 1:
        return "<1 dk"
    return f"{total // 60} sa {total % 60} dk" if total >= 60 else f"{total} dk"


def text_report(result: RouteResult, scenario=None) -> str:
    lines = ["=== MST & HİYERARŞİK YÖNLENDİRME ANALİZİ ===",
             f"Yöntem: {METRIC_NAMES.get(result.metric, result.metric)}"]
    if result.minutes is not None:
        lines.append(f"Trafik varsayımı: {costs.TRAFFIC_NAMES.get(result.traffic, result.traffic)}"
                     " (süreler tahminidir, canlı trafik verisi değildir)")
    if scenario and scenario.zones:
        lines += ["", "HARİTADAKİ ENGELLER:"]
        for number, zone in enumerate(scenario.zones, 1):
            kind = "Yol kapatma" if zone.kind == BLOCK else f"Yavaş bölge (süre x{zone.factor:g})"
            lines.append(f"- {zone.name or number}: {kind}, merkez {zone.lat:.5f}, "
                         f"{zone.lon:.5f}, yarıçap {zone.radius_m:.0f} m")
    lines += ["", "OPTİMİZE ROTALAR:"]
    for link in result.links:
        text = f"[*] {link.origin} -> {link.destination} | {link.distance_km:.3f} km"
        if link.minutes is not None:
            text += f" | yaklaşık {duration(link.minutes)}"
        if link.risk:
            text += " | risk: " + ", ".join(f"{LAYER_NAMES[k]} {v:.2f} km"
                                            for k, v in link.risk.items())
        lines.append(text)
    lines += ["", f"KÜMÜLATİF AĞ MESAFESİ: {result.total_km:.3f} km",
              f"KULLANILAN YOL UZUNLUĞU (ortak kesimler tek): {result.network_km:.3f} km"]
    if result.minutes is not None:
        lines.append(f"BAĞLANTI SÜRELERİ TOPLAMI (tahmini): {duration(result.minutes)}")
    if result.risk_km:
        lines += ["", "KULLANILAN YOLDA RİSKLİ KESİMLER:"]
        lines += [f"- {LAYER_NAMES[k]}: {v:.2f} km" for k, v in result.risk_km.items()]
    if result.centrality:
        lines += ["", "AĞ MERKEZİLİĞİ (CENTRALITY):", f">> Ana Merkez: {result.centrality[0][0]}",
                  "", f"{'Sıra':<6}| {'Düğüm Kimliği':<35}| Geçiş Sayısı", "-" * 60]
        lines += [f"{i:<6}| {pid:<35}| {count}"
                  for i, (pid, count) in enumerate(result.centrality, 1)]
    if result.warnings:
        lines += ["", "UYARILAR:"] + result.warnings
    return "\n".join(lines) + "\n"
