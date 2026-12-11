"""Projects and saved routes on disk, plus sharing them as a single .rota file."""
import json
import logging
import shutil
import unicodedata
import zipfile
from pathlib import Path

from .errors import GraphError, ProjectError
from .fileio import atomic_write_bytes, read_json, write_json
from .hazards.data import HazardData
from .models import Project
from .network import RoadNetwork
from .routing import METRICS, RouteResult
from .scenario import Scenario

log = logging.getLogger(__name__)
GRAPH, BACKUP, META = "graph.json.gz", "graph.backup.json.gz", "project.json"
SCENARIO, HAZARDS = "scenario.json", "hazards.json.gz"
MAX_PACKAGE_FILE = 600 * 1024 * 1024


def slugify(name: str) -> str:
    """A safe file name on every operating system."""
    text = name.strip().replace("ı", "i").replace("İ", "I")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = "".join(c if c.isalnum() else "-" for c in text.lower())
    text = "-".join(part for part in text.split("-") if part)[:60]
    reserved = {"con", "prn", "aux", "nul"} | {f"{p}{i}" for p in ("com", "lpt") for i in range(10)}
    if not text:
        return "proje"
    return f"{text}-proje" if text in reserved else text


class ProjectStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.projects_dir = self.root / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)

    def folder(self, slug: str) -> Path:
        return self.projects_dir / slug

    def exists(self, slug: str) -> bool:
        return (self.folder(slug) / META).exists()

    def list(self) -> list:
        found = []
        for meta in sorted(self.projects_dir.glob(f"*/{META}")):
            try:
                found.append(self.load(meta.parent.name))
            except ProjectError as exc:
                log.warning("project %s skipped: %s", meta.parent.name, exc)
        return found

    def load(self, slug: str) -> Project:
        try:
            data = read_json(self.folder(slug) / META)
        except (OSError, ValueError) as exc:
            raise ProjectError(f"Proje okunamadı ({slug}): {exc}") from exc
        return Project.from_dict(data, slug)

    def save(self, project: Project) -> None:
        project.slug = project.slug or slugify(project.name)
        write_json(self.folder(project.slug) / META, project.to_dict())

    def delete(self, slug: str) -> None:
        shutil.rmtree(self.folder(slug))

    # ---- road network -------------------------------------------------------
    def has_graph(self, slug: str) -> bool:
        return any((self.folder(slug) / n).exists() for n in (GRAPH, BACKUP))

    def save_network(self, slug: str, net: RoadNetwork) -> None:
        folder = self.folder(slug)
        net.save(folder / GRAPH)
        atomic_write_bytes(folder / BACKUP, (folder / GRAPH).read_bytes())

    def load_network(self, slug: str) -> RoadNetwork:
        """Load the graph; a damaged copy is repaired from the other one."""
        folder = self.folder(slug)
        errors = []
        for good, other in ((GRAPH, BACKUP), (BACKUP, GRAPH)):
            try:
                net = RoadNetwork.load(folder / good)
            except GraphError as exc:
                errors.append(str(exc))
                continue
            if good == BACKUP:
                log.warning("graph of %s restored from backup", slug)
                atomic_write_bytes(folder / other, (folder / good).read_bytes())
            return net
        raise GraphError(errors[0])

    # ---- scenario and risk data ---------------------------------------------
    def load_scenario(self, slug: str) -> Scenario:
        path = self.folder(slug) / SCENARIO
        if not path.exists():
            return Scenario()
        try:
            return Scenario.from_dict(read_json(path))
        except (OSError, ValueError, ProjectError) as exc:
            log.warning("scenario of %s ignored: %s", slug, exc)
            return Scenario()

    def save_scenario(self, slug: str, scenario: Scenario) -> None:
        write_json(self.folder(slug) / SCENARIO, scenario.to_dict())

    def load_hazards(self, slug: str):
        """HazardData, or None when none was downloaded or imported."""
        path = self.folder(slug) / HAZARDS
        return HazardData.load(path) if path.exists() else None

    def save_hazards(self, slug: str, data) -> None:
        if data is None:
            (self.folder(slug) / HAZARDS).unlink(missing_ok=True)
        else:
            data.save(self.folder(slug) / HAZARDS)

    # ---- saved routes -------------------------------------------------------
    def list_routes(self, slug: str) -> list:
        """[(file stem, display name)]"""
        out = []
        for path in sorted((self.folder(slug) / "routes").glob("*.json")):
            try:
                out.append((path.stem, read_json(path)["name"]))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log.warning("route %s skipped: %s", path, exc)
        return out

    def save_route(self, slug: str, name: str, results, scenario=None) -> str:
        """results: {metric: RouteResult}, or one RouteResult."""
        if isinstance(results, RouteResult):
            results = {results.metric: results}
        stem = slugify(name)
        write_json(self.folder(slug) / "routes" / f"{stem}.json", {
            "name": name, "results": {m: r.to_dict() for m, r in results.items()},
            "scenario": (scenario or Scenario()).to_dict()})
        return stem

    def load_saved(self, slug: str, stem: str):
        """({metric: RouteResult}, Scenario). Reads files of older versions too."""
        try:
            data = read_json(self.folder(slug) / "routes" / f"{stem}.json")
            raw = data["results"] if "results" in data else {"shortest": data["result"]}
            results = {m: RouteResult.from_dict(raw[m]) for m in METRICS if m in raw}
            if not results:
                raise ValueError("no result inside")
            return results, Scenario.from_dict(data.get("scenario"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProjectError(f"Kayıtlı rota okunamadı: {exc}") from exc

    def load_route(self, slug: str, stem: str) -> RouteResult:
        """The first (normally the shortest) result of a saved route."""
        return next(iter(self.load_saved(slug, stem)[0].values()))

    def delete_route(self, slug: str, stem: str) -> None:
        (self.folder(slug) / "routes" / f"{stem}.json").unlink(missing_ok=True)

    # ---- sharing ------------------------------------------------------------
    def export_package(self, slug: str, target) -> None:
        folder = self.folder(slug)
        if not (folder / GRAPH).exists():
            raise ProjectError("Bu projenin henüz yol verisi yok.")
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in (META, GRAPH, SCENARIO, HAZARDS):
                if (folder / name).exists():
                    archive.write(folder / name, name)
            for route in (folder / "routes").glob("*.json"):
                archive.write(route, f"routes/{route.name}")

    def import_package(self, source) -> Project:
        """Only expected file names are read, so a hostile archive cannot escape."""
        try:
            with zipfile.ZipFile(source) as archive:
                if any(i.file_size > MAX_PACKAGE_FILE for i in archive.infolist()):
                    raise ProjectError("Paket içindeki bir dosya çok büyük.")
                names = set(archive.namelist())
                if not {META, GRAPH} <= names:
                    raise ProjectError("Bu dosya bir proje paketi değil.")
                project = Project.from_dict(json.loads(archive.read(META).decode("utf-8")))
                base, number = slugify(project.name), 2
                project.slug = base
                while self.folder(project.slug).exists():
                    project.slug, number = f"{base}-{number}", number + 1
                folder = self.folder(project.slug)
                try:
                    atomic_write_bytes(folder / GRAPH, archive.read(GRAPH))
                    self.save_network(project.slug, RoadNetwork.load(folder / GRAPH))
                    if SCENARIO in names:
                        self.save_scenario(project.slug, Scenario.from_dict(
                            json.loads(archive.read(SCENARIO).decode("utf-8"))))
                    if HAZARDS in names:
                        atomic_write_bytes(folder / HAZARDS, archive.read(HAZARDS))
                        HazardData.load(folder / HAZARDS)       # reject a damaged file
                    for name in names:
                        parts = name.split("/")
                        if (len(parts) == 2 and parts[0] == "routes" and name.endswith(".json")):
                            stem = slugify(parts[1][:-5])
                            atomic_write_bytes(folder / "routes" / f"{stem}.json",
                                               archive.read(name))
                    self.save(project)
                except Exception:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise
                return project
        except (OSError, zipfile.BadZipFile, ValueError) as exc:
            raise ProjectError(f"Paket açılamadı: {exc}") from exc
