"""Plain data objects and point list (CSV) handling."""
import csv
from dataclasses import asdict, dataclass, field

from .errors import ProjectError


COVERAGES = ("wide", "area", "corridor")    # most room for detours ... smallest download


@dataclass(frozen=True)
class Point:
    id: str
    lat: float
    lon: float


@dataclass
class Project:
    name: str
    points: list
    coverage: str = "corridor"          # see COVERAGES
    source: str = "overpass"            # "overpass" or "graphml"
    tiles: list = field(default_factory=list)   # tile keys used to build the graph
    slug: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data.pop("slug")
        return data

    @classmethod
    def from_dict(cls, data: dict, slug: str = "") -> "Project":
        try:
            return cls(name=str(data["name"]),
                       points=[Point(str(p["id"]), float(p["lat"]), float(p["lon"]))
                               for p in data["points"]],
                       coverage=data.get("coverage", "corridor"),
                       source=data.get("source", "overpass"),
                       tiles=list(data.get("tiles", [])), slug=slug)
        except (KeyError, TypeError, ValueError) as exc:
            raise ProjectError(f"Proje dosyası okunamadı: {exc}") from exc


def validate_points(points) -> None:
    if len(points) < 2:
        raise ProjectError("En az 2 nokta gereklidir.")
    seen = set()
    for p in points:
        if not p.id.strip():
            raise ProjectError("Her noktanın bir adı olmalıdır.")
        if p.id in seen:
            raise ProjectError(f"Nokta adı tekrar ediyor: {p.id}")
        seen.add(p.id)
        if not (-85 <= p.lat <= 85 and -180 <= p.lon <= 180):
            raise ProjectError(f"Geçersiz koordinat: {p.id} ({p.lat}, {p.lon})")


def read_points_csv(path) -> list:
    try:
        with open(path, encoding="utf-8-sig", newline="") as handle:
            text = handle.read()
    except (OSError, UnicodeError) as exc:
        raise ProjectError(f"CSV okunamadı (UTF-8 olmalı): {exc}") from exc
    return parse_points_csv(text)


def parse_points_csv(text: str) -> list:
    """Columns: id,lat,lon. Comma or semicolon; a header row is optional.
    With ';' as separator a decimal comma (39,92) is accepted too."""
    lines = text.lstrip("\ufeff").splitlines()
    delimiter = ";" if lines and ";" in lines[0] else ","
    points = []
    for number, row in enumerate(csv.reader(lines, delimiter=delimiter), 1):
        if not any(cell.strip() for cell in row):
            continue
        try:
            lat, lon = (float(c.strip().replace(",", ".")) for c in row[1:3])
        except ValueError:
            if number == 1:
                continue                      # header
            raise ProjectError(f"CSV satır {number} hatalı: {row}")
        points.append(Point(row[0].strip(), lat, lon))
    return points


def write_points_csv(path, points) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "lat", "lon"])
        writer.writerows([p.id, p.lat, p.lon] for p in points)
