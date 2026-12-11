"""Run one step at a time from a terminal, to find exactly where a problem is.

    python -m rota plan     points.csv
    python -m rota build    points.csv --name Ankara
    python -m rota import   old.graphml points.csv --name Ankara
    python -m rota route    ankara "Kızılay1" "Emek2"
    python -m rota projects
"""
import argparse
import sys

from . import config, pipeline, routing
from .coverage import plan_tiles
from .errors import RotaError
from .hazards.index import index_roads
from .models import COVERAGES, Project, read_points_csv, validate_points
from .storage import ProjectStore, slugify


def _progress(done, total, text):
    print(text, flush=True)


def main(argv) -> int:
    parser = argparse.ArgumentParser(prog="rota", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "build"):
        cmd = sub.add_parser(name)
        cmd.add_argument("csv")
        cmd.add_argument("--coverage", choices=COVERAGES, default="wide")
        if name == "build":
            cmd.add_argument("--name", required=True)
            cmd.add_argument("--risk", action="store_true", help="also download risk data")
    cmd = sub.add_parser("import")
    cmd.add_argument("graphml")
    cmd.add_argument("csv")
    cmd.add_argument("--name", required=True)
    cmd = sub.add_parser("route")
    cmd.add_argument("project")
    cmd.add_argument("points", nargs="+", help="point names (all as standard points)")
    sub.add_parser("projects")
    args = parser.parse_args(argv)

    root = config.data_dir()
    config.setup_logging(root)
    store = ProjectStore(root)
    try:
        if args.command == "projects":
            for p in store.list():
                print(f"{p.slug:30} {p.name} ({len(p.points)} points)")
        elif args.command == "route":
            project = store.load(args.project)
            net = pipeline.open_network(store, project, _progress)
            unknown = set(args.points) - {p.id for p in project.points}
            if unknown:
                raise RotaError(f"Bilinmeyen nokta: {', '.join(sorted(unknown))}")
            scenario = store.load_scenario(project.slug)
            results = routing.compute_all(
                net, project.points, {p: routing.STANDARD for p in args.points}, _progress,
                scenario=scenario, risk=index_roads(net, store.load_hazards(project.slug)))
            for result in results.values():
                print(routing.text_report(result, scenario))
        else:
            points = read_points_csv(args.csv)
            validate_points(points)
            if args.command == "plan":
                tiles = plan_tiles(points, args.coverage)
                print(f"{len(points)} points -> {len(tiles)} download tiles")
                for t in tiles:
                    print(t.key, t.bbox)
                return 0
            if store.exists(slugify(args.name)):
                project = store.load(slugify(args.name))
                project.points = points
            else:
                project = Project(args.name, points, slug=slugify(args.name))
            if args.command == "build":
                project.coverage = args.coverage
                client = pipeline.make_client(config.load_settings(root))
                net = pipeline.build_project(store, project, client, _progress)
                if args.risk:
                    data = pipeline.build_risk(
                        store, project, net, client,
                        pipeline.make_terrain(store, config.load_settings(root)), _progress)
                    print("Risk:", data.stats)
            else:
                net = pipeline.import_project(store, project, args.graphml, _progress)
            print(f"OK: {project.slug} ({len(net.nodes)} nodes, {len(net.edges)} roads)")
    except RotaError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
