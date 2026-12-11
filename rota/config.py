"""All tunable constants and user settings live here."""
import json
import logging
import os
import sys
from pathlib import Path

from . import __version__

APP_NAME = "AfetRota"
USER_AGENT = f"{APP_NAME}/{__version__} (desktop disaster routing app)"

# Coverage planning (same shape as the first version: nearest neighbours + outer hull)
K_NEAREST = 4
LOCAL_BUFFER_M = 1500.0
ARTERY_BUFFER_M = 3000.0
WIDE_BUFFER_M = 5000.0    # "wide" coverage: room for detours around blocked places
TILE_DEG = 0.1            # size of one download tile in degrees
BLOCK_TILES = 2           # up to 2 x 2 neighbouring tiles are fetched in one request
MAX_SPLIT_LEVEL = 3       # a tile that is too heavy is split into 4, at most this many times

# Roads that are downloaded
DRIVE_HIGHWAYS = (
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "residential",
    "living_street", "unclassified", "road",
)
# Roads routed at their real length; every other class is multiplied by PENALTY
PREFERRED_HIGHWAYS = frozenset(DRIVE_HIGHWAYS) - {"road"}
PENALTY = 100.0
BANNED_RADIUS_M = 200.0
FAR_SNAP_WARNING_M = 1000.0

# Road blocks and "slow" zones placed on the map
MIN_ZONE_M, MAX_ZONE_M, MAX_ZONES = 10.0, 5000.0, 200
# Routes that should avoid a risk layer treat risky road as this many times longer
AVOID_FACTOR = 6.0
# Alternative routes: how strongly used roads are discouraged, and how different
# a further route has to be to be shown
ALTERNATIVE_PENALTY = 1.6
ALTERNATIVE_MAX_OVERLAP = 0.75
ALTERNATIVE_MAX_STRETCH = 2.5

# Risk data (screening rules; see rota/hazards)
OLD_BUILDING_YEAR = 2000        # built before: marked (Turkey's code changed 1998-2000)
UNDERPASS_MAX_M = 600.0         # shorter road tunnels count as underpasses that can flood
FLOOD_REACH = {                 # waterway: (distance to look, metres above the water)
    "river": (300.0, 4.0), "canal": (150.0, 2.0), "stream": (150.0, 2.5)}
HOLLOW_RING_M, HOLLOW_DEPTH_M = 300.0, 3.0      # a road this far below its surroundings
TERRAIN_ZOOM = 12               # about 30 m per pixel in Turkey

DEFAULT_SETTINGS = {
    # Tried in order; the next one is used when a server is busy or down.
    "overpass_endpoints": [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ],
    "contact": "",        # e-mail or web page, added to the User-Agent
    "online_tiles": True,
    "theme": "light",
    "tile_url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    "terrain_url": "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png",
}


def data_dir() -> Path:
    """Writable folder for projects and caches (never inside the EXE folder)."""
    override = os.environ.get("AFETROTA_DATA")
    if override:
        root = Path(override)
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME
    else:
        root = Path.home() / ".local" / "share" / APP_NAME.lower()
    root.mkdir(parents=True, exist_ok=True)
    return root


def load_settings(root: Path) -> dict:
    settings = dict(DEFAULT_SETTINGS)
    path = root / "settings.json"
    try:
        if path.exists():
            settings.update(json.loads(path.read_text(encoding="utf-8")))
        else:
            path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("settings.json ignored: %s", exc)
    return settings


def save_settings(root: Path, changes: dict) -> None:
    from .fileio import write_json

    path = root / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = dict(DEFAULT_SETTINGS)
    data.update(changes)
    write_json(path, data)


def user_agent(settings: dict) -> str:
    contact = str(settings.get("contact", "")).strip()
    return f"{USER_AGENT} {contact}".strip()


def setup_logging(root: Path) -> Path:
    from logging.handlers import RotatingFileHandler

    log_path = root / "afetrota.log"
    handlers = [RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=2,
                                    encoding="utf-8")]
    if sys.stderr is not None:          # windowed EXE has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    return log_path
