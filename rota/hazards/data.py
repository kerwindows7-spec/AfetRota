"""The risk data of one project: saving, loading and importing official GeoJSON."""
import json
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from ..errors import ProjectError
from ..fileio import read_json_gz, write_json_gz
from ..scenario import LAYERS
from . import cells as grid
from .cells import Cells
from .osm import is_building_risk

FORMAT = 1
BUILDING_RADIUS_M = 45.0            # roads this close to a risky building are marked
POINT_RADIUS_M, LINE_RADIUS_M = 60.0, 30.0      # for imported points and lines
MAX_IMPORT_BYTES = 60 * 1024 * 1024
MAX_IMPORT_CELLS = 4_000_000


@dataclass
class HazardData:
    areas: dict = field(default_factory=dict)   # layer -> Cells found in downloads
    buildings: list = field(default_factory=list)   # [lat, lon, year|None, levels|None]
    stats: dict = field(default_factory=dict)
    imports: list = field(default_factory=list)     # [{"name", "layer", "cells"}]
    downloaded: str = ""                            # date of the download

    def cells(self, layer: str) -> Cells:
        """Everything marked for a layer: downloads, buildings and imports."""
        out = Cells()
        if layer in self.areas:
            out.update(self.areas[layer])
        if layer == "quake":
            for lat, lon, year, levels in self.buildings:
                if is_building_risk(year, levels):
                    out.disk(lat, lon, BUILDING_RADIUS_M)
        for item in self.imports:
            if item["layer"] == layer:
                out.update(item["cells"])
        return out.tidy()

    def summary(self) -> dict:
        return {"downloaded": self.downloaded, "stats": self.stats,
                "imports": [{"name": i["name"], "layer": i["layer"]} for i in self.imports]}

    def save(self, path: Path) -> None:
        write_json_gz(Path(path), {
            "format": FORMAT, "downloaded": self.downloaded, "stats": self.stats,
            "areas": {k: v.to_data() for k, v in self.areas.items()},
            "buildings": self.buildings,
            "imports": [{**i, "cells": i["cells"].to_data()} for i in self.imports],
        })

    @classmethod
    def load(cls, path: Path) -> "HazardData":
        try:
            data = read_json_gz(path)
            if data["format"] != FORMAT:
                raise ValueError(f"unsupported format {data['format']}")
            return cls(
                areas={k: Cells.from_data(v) for k, v in data["areas"].items() if k in LAYERS},
                buildings=[[float(a), float(b), c, d] for a, b, c, d in data["buildings"]],
                stats=dict(data["stats"]), downloaded=str(data["downloaded"]),
                imports=[{"name": str(i["name"]), "layer": str(i["layer"]),
                          "cells": Cells.from_data(i["cells"])} for i in data["imports"]])
        except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError,
                zlib.error) as exc:
            raise ProjectError(f"Risk verisi dosyası bozuk: {exc}") from exc


def _geometries(node):
    """Every simple geometry in a GeoJSON object."""
    kind = node.get("type")
    if kind == "FeatureCollection":
        for feature in node.get("features", []):
            yield from _geometries(feature)
    elif kind == "Feature":
        if node.get("geometry"):
            yield from _geometries(node["geometry"])
    elif kind == "GeometryCollection":
        for geometry in node.get("geometries", []):
            yield from _geometries(geometry)
    else:
        yield node


def _line(raw) -> list:
    line = []
    for lon, lat, *_ in raw:
        if not (-180 <= lon <= 180 and -85 <= lat <= 85):
            raise ValueError("coordinates must be longitude / latitude (WGS 84)")
        line.append((float(lat), float(lon)))
    return line


def import_geojson(path, layer: str, name: str, clip) -> dict:
    """Read polygons, lines and points as risk areas of one layer.
    clip: (south, west, north, east) of the project; data outside it is ignored."""
    if layer not in LAYERS:
        raise ProjectError("Geçersiz risk türü.")
    found = Cells()
    try:
        if Path(path).stat().st_size > MAX_IMPORT_BYTES:
            raise ProjectError("GeoJSON dosyası çok büyük (en fazla 60 MB).")
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        for geometry in _geometries(data):
            kind, coords = geometry.get("type"), geometry.get("coordinates")
            if kind in ("Polygon", "MultiPolygon"):
                for polygon in [coords] if kind == "Polygon" else coords:
                    found.polygon([_line(ring) for ring in polygon], clip)
            elif kind in ("LineString", "MultiLineString"):
                for line in [coords] if kind == "LineString" else coords:
                    found.line(_line(line), 25.0, LINE_RADIUS_M, clip)
            elif kind in ("Point", "MultiPoint"):
                for lat, lon in _line([coords] if kind == "Point" else coords):
                    if grid.inside(lat, lon, clip):
                        found.disk(lat, lon, POINT_RADIUS_M)
            if sum(len(r) for r in found.rows.values()) > MAX_IMPORT_CELLS:
                raise ProjectError("GeoJSON verisi bu proje için çok ayrıntılı.")
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ProjectError(f"GeoJSON okunamadı: {exc}") from exc
    if not found:
        raise ProjectError("Dosyada proje alanının içine düşen veri bulunamadı.")
    return {"name": str(name)[:80], "layer": layer, "cells": found.tidy()}
