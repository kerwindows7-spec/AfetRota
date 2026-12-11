"""Import a GraphML file saved by OSMnx (the first version of this program),
so that an already downloaded city never has to be downloaded again."""
import ast
import re
import xml.etree.ElementTree as ET

from .costs import speed_kmh
from .errors import GraphError, check_cancel
from .geo import haversine_m
from .network import RoadNetwork, road_flags

_NUMBER_PAIR = re.compile(r"(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)\s+(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)")


def _highway(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("["):
        try:
            return "|".join(str(v) for v in ast.literal_eval(text))
        except (ValueError, SyntaxError):
            return text.strip("[]").replace("'", "").replace(", ", "|")
    return text


def import_graphml(path, cancel=None) -> RoadNetwork:
    net = RoadNetwork()
    names = {}                  # key id -> attribute name
    try:
        context = ET.iterparse(str(path), events=("start", "end"))
        graph, count = None, 0
        for event, element in context:
            tag = element.tag.rsplit("}", 1)[-1]
            if event == "start":
                if tag == "graph":
                    graph = element
                continue
            if tag == "key":
                names[element.get("id")] = element.get("attr.name")
                continue
            if tag not in ("node", "edge"):
                continue
            data = {names.get(d.get("key")): d.text for d in element
                    if d.tag.rsplit("}", 1)[-1] == "data"}
            if tag == "node":
                net.add_node(element.get("id"), float(data["y"]), float(data["x"]))
            else:
                u, v = element.get("source"), element.get("target")
                a, b = net.nodes[u], net.nodes[v]
                line = [(float(y), float(x))
                        for x, y in _NUMBER_PAIR.findall(data.get("geometry") or "")]
                if not line:
                    line = [a, b]
                elif haversine_m(*line[0], *a) > haversine_m(*line[-1], *a):
                    line.reverse()
                length = float(data.get("length") or haversine_m(*a, *b))
                highway = _highway(data.get("highway"))
                net.add_edge(u, v, length, highway, line,
                             speed_kmh(highway, data.get("maxspeed")), road_flags(data))
            count += 1
            if count % 5000 == 0:
                check_cancel(cancel)
                if graph is not None:
                    graph.clear()           # keep memory use flat
    except (ET.ParseError, OSError, KeyError, ValueError, TypeError) as exc:
        raise GraphError(f"GraphML okunamadı: {exc!r}") from exc
    if not net.edges:
        raise GraphError("GraphML dosyasında yol bulunamadı.")
    return net.largest_component()
