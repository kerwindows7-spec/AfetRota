"""Which roads are affected by each risk layer."""
from .. import config
from ..errors import check_cancel
from ..network import BRIDGE, FLOOD_PRONE, FORD, TUNNEL
from ..scenario import LAYERS
from . import cells as grid

SAMPLE_M = 20.0


def feature_risk(edge) -> set:
    """Layers a road belongs to because of its own mapped features."""
    layers = set()
    if BRIDGE in edge.flags or TUNNEL in edge.flags:
        layers.add("quake")
    underpass = TUNNEL in edge.flags and edge.length <= config.UNDERPASS_MAX_M
    if FORD in edge.flags or FLOOD_PRONE in edge.flags or underpass:
        layers.add("flood")
    return layers


def index_roads(net, data=None, cancel=None) -> dict:
    """{layer: {edge index: metres of that road at risk}}. Without downloaded data
    only the roads' own features (bridges, tunnels, fords) count."""
    areas = {layer: data.cells(layer) for layer in LAYERS} if data else {}
    areas = {layer: cells for layer, cells in areas.items() if cells}
    risk = {layer: {} for layer in LAYERS}
    for index, edge in enumerate(net.edges):
        if index % 5000 == 0:
            check_cancel(cancel)
        own = feature_risk(edge) if edge.flags else ()
        for layer in own:
            risk[layer][index] = edge.length
        if not areas:
            continue
        # share of the road's sample points that fall into a marked cell
        points = [(grid.row_of(a), grid.col_of(b))
                  for a, b in grid.sample(edge.coords, SAMPLE_M)]
        for layer, cells in areas.items():
            if layer in own:
                continue
            hits = sum(cells.has(row, col) for row, col in points)
            if hits:
                risk[layer][index] = edge.length * hits / len(points)
    return risk
