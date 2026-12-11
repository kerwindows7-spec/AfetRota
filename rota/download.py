"""STEP 2 of a build: download road data tile by tile.

* neighbouring tiles are fetched together (fewer requests), then stored one by one
* every finished tile is saved immediately, so an interrupted download resumes
* a busy or broken server is rested for a while and the next one is used at once
* an area that is too heavy for the server is requested in smaller pieces
* nothing here touches the GUI; progress is reported through a callback
Road data and risk data use the same machinery with their own query and cache.
"""
import gzip
import http.client
import json
import logging
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from . import config
from .coverage import Tile
from .errors import DownloadError, check_cancel
from .fileio import atomic_write_bytes, read_json_gz, write_json_gz

log = logging.getLogger(__name__)
CACHE_VERSION = "drive-v1"          # change when the query below changes


class _TooHeavy(Exception):
    """The server cannot answer this tile in one piece."""


class Block:
    """A rectangle of neighbouring level-0 tiles requested together."""

    def __init__(self, tiles):
        xs, ys = [t.ix for t in tiles], [t.iy for t in tiles]
        self.tiles = [Tile(0, x, y) for y in range(min(ys), max(ys) + 1)
                      for x in range(min(xs), max(xs) + 1)]
        first, last = self.tiles[0].bbox, self.tiles[-1].bbox
        self.bbox = (first[0], first[1], last[2], last[3])
        self.key = f"{self.tiles[0].key}+{len(self.tiles)}"
        self.level = 0


def group_tiles(tiles, size=config.BLOCK_TILES) -> list:
    """Group level-0 tiles that lie in the same size x size cell."""
    groups = {}
    for tile in tiles:
        groups.setdefault((tile.iy // size, tile.ix // size), []).append(tile)
    return [members[0] if len(members) == 1 else Block(members)
            for _, members in sorted(groups.items())]


def split_elements(elements, tiles) -> dict:
    """Share a block's answer among its tiles. A road goes to every tile that one of
    its segments touches (generous on purpose: repeats are removed when building)."""
    nodes = {e["id"]: e for e in elements if e["type"] == "node"}
    out = {tile: {} for tile in tiles}
    ways = {tile: [] for tile in tiles}
    size = tiles[0].size
    lookup = {(t.ix, t.iy): t for t in tiles}
    for way in (e for e in elements if e["type"] == "way"):
        refs = way["nodes"]
        line = [(nodes[r]["lon"], nodes[r]["lat"]) for r in refs if r in nodes]
        hit = set()
        for (x1, y1), (x2, y2) in zip(line, line[1:] or line):
            for ix in range(int(min(x1, x2) // size), int(max(x1, x2) // size) + 1):
                for iy in range(int(min(y1, y2) // size), int(max(y1, y2) // size) + 1):
                    if (ix, iy) in lookup:
                        hit.add(lookup[ix, iy])
        for tile in hit:
            ways[tile].append(way)
            out[tile].update((r, nodes[r]) for r in refs if r in nodes)
    return {tile: ways[tile] + list(out[tile].values()) for tile in tiles}


def build_query(area) -> str:
    classes = "|".join(config.DRIVE_HIGHWAYS)
    box = ",".join(f"{v:.7f}" for v in area.bbox)
    return ('[out:json][timeout:90][maxsize:134217728];'
            f'way["highway"~"^({classes})$"]["area"!="yes"]["access"!="private"]'
            f'["motor_vehicle"!="no"]["motorcar"!="no"]({box});'
            'out body qt;>;out skel qt;')


def http_post(url, body, headers, timeout, cancel):
    """Return (status, headers, bytes). Reads in chunks so cancel works mid-download."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            chunks = []
            while True:
                check_cancel(cancel)
                chunk = response.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
            data = b"".join(chunks)
            if response.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            return response.status, dict(response.headers), data
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), b""


class TileCache:
    """Shared by all projects: overlapping cities or edited projects reuse tiles."""

    def __init__(self, root: Path, version=CACHE_VERSION):
        self.root = Path(root) / version

    def path(self, tile: Tile) -> Path:
        return self.root / f"{tile.key}.json.gz"

    def _split_marker(self, tile: Tile) -> Path:
        return self.root / f"{tile.key}.split"

    def load(self, tile: Tile):
        """Return the tile's OSM elements, or None. A damaged file is removed."""
        path = self.path(tile)
        if not path.exists():
            return None
        try:
            return read_json_gz(path)["elements"]
        except (OSError, EOFError, ValueError, KeyError, TypeError, zlib.error) as exc:
            log.warning("damaged tile %s removed: %s", tile.key, exc)
            path.unlink(missing_ok=True)
            return None

    def store(self, tile: Tile, elements: list) -> None:
        write_json_gz(self.path(tile), {"elements": elements})

    def mark_split(self, tile: Tile) -> None:
        atomic_write_bytes(self._split_marker(tile), b"split")

    def is_split(self, tile: Tile) -> bool:
        return self._split_marker(tile).exists()

    def delete(self, tile: Tile) -> None:
        if self.is_split(tile):
            for child in tile.children():
                self.delete(child)
            self._split_marker(tile).unlink(missing_ok=True)
        self.path(tile).unlink(missing_ok=True)


def describe(error) -> tuple:
    """(short reason, seconds the server should be left alone, in backoff units)."""
    reason = getattr(error, "reason", error)
    if isinstance(reason, ssl.SSLError):
        return "güvenli bağlantı kurulamadı (ağ filtresi veya sunucu sorunu)", 120
    if isinstance(reason, socket.gaierror):
        return "sunucu adı çözülemedi (internet bağlantısı?)", 2
    if isinstance(reason, ConnectionRefusedError):
        return "bağlantı reddedildi", 12
    return str(reason), 1


class OverpassClient:
    ATTEMPTS = 6

    def __init__(self, endpoints, user_agent, transport=http_post, pause_s=1.0,
                 backoff_s=5.0):
        if not endpoints:
            raise DownloadError("Ayarlarda Overpass sunucusu tanımlı değil.")
        self.endpoints = list(endpoints)
        self.user_agent = user_agent
        self.transport = transport
        self.pause_s = pause_s            # politeness delay between requests
        self.backoff_s = backoff_s
        self._resting = {}                # url -> time.monotonic() when usable again

    def pause(self, seconds, cancel):
        if cancel is not None:
            cancel.wait(seconds)
        else:
            time.sleep(seconds)
        check_cancel(cancel)

    def _pick(self):
        """(url, seconds to wait first). Servers without a recent failure come first
        (in list order), then the one whose rest ends soonest."""
        url = min(self.endpoints, key=lambda u: self._resting.get(u, 0.0))
        return url, max(0.0, self._resting.get(url, 0.0) - time.monotonic())

    def fetch(self, area, cancel=None, notify=lambda text: None, query=build_query):
        """Return (elements, byte_count) for one tile or block."""
        body = urllib.parse.urlencode({"data": query(area)}).encode("ascii")
        headers = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip",
                   "Content-Type": "application/x-www-form-urlencoded"}
        heavy = 0
        problem = "bilinmeyen hata"
        for attempt in range(self.ATTEMPTS):
            check_cancel(cancel)
            url, delay = self._pick()
            if delay > 0:           # every server is resting: wait, but not too long
                delay = min(delay, self.backoff_s * (attempt + 1), 60.0)
                notify(f"{problem}; {delay:.0f} sn sonra yeniden denenecek")
                self.pause(delay, cancel)
            host = urllib.parse.urlparse(url).netloc
            rest = 2                # in units of backoff_s
            wait = None
            try:
                status, reply_headers, data = self.transport(url, body, headers, 120, cancel)
                if status == 200:
                    payload = json.loads(data.decode("utf-8"))
                    remark = str(payload.get("remark", ""))
                    if "runtime error" in remark.lower():
                        raise _TooHeavy(remark)     # partial data: never keep it
                    elements = payload["elements"]
                    self._resting.pop(url, None)
                    return elements, len(data)
                problem = f"{host}: sunucu meşgul veya hatalı (HTTP {status})"
                if status in (429, 406):
                    retry = str(reply_headers.get("Retry-After", ""))
                    wait = float(retry) if retry.isdigit() else self.backoff_s * 6
                elif status == 504:
                    heavy += 1
            except _TooHeavy:
                raise
            except (socket.timeout, TimeoutError):
                problem, heavy = f"{host}: zaman aşımı", heavy + 1
            except (urllib.error.URLError, http.client.HTTPException, OSError,
                    ValueError, KeyError, zlib.error) as exc:
                text, rest = describe(exc)
                problem = f"{host}: {text}"
            self._resting[url] = time.monotonic() + (
                wait if wait is not None else rest * self.backoff_s)
            log.warning("%s attempt %d: %s", area.key, attempt + 1, problem)
            if heavy >= 3:
                raise _TooHeavy(problem)
        raise DownloadError(problem)


def download_tiles(tiles, cache: TileCache, client: OverpassClient,
                   progress=lambda done, total, text: None, cancel=None,
                   on_tile=lambda tile, state: None, block=config.BLOCK_TILES,
                   query=build_query, split=split_elements, what="Yol verisi") -> list:
    """Make sure every tile is in the cache. Return the leaf tiles that cover the plan.

    on_tile(tile, "done" | "active" | "failed") reports each tile for the live map.
    Raises DownloadError if anything is missing; completed tiles stay cached.
    """
    cancel = cancel or threading.Event()
    leaves, missing = [], []

    def expand(tile):               # follow earlier splits
        if cache.is_split(tile):
            for child in tile.children():
                expand(child)
        elif cache.load(tile) is None:
            missing.append(tile)
        else:
            leaves.append(tile)
            on_tile(tile, "done")

    for tile in tiles:
        check_cancel(cancel)
        expand(tile)
    queue = group_tiles([t for t in missing if t.level == 0], block)
    queue += [t for t in missing if t.level > 0]
    failed, done, bytes_total, consecutive = [], 0, 0, 0

    while queue:
        check_cancel(cancel)
        area = queue.pop(0)
        members = area.tiles if isinstance(area, Block) else [area]
        total = done + len(queue) + 1
        label = f"{what}: istek {done + 1}/{total} · {bytes_total / 1e6:.1f} MB indirildi"
        progress(done, total, label)
        for tile in members:
            on_tile(tile, "active")

        def notify(text, done=done, total=total, label=label):
            progress(done, total, f"{label} · {text}")

        try:
            elements, size = client.fetch(area, cancel, notify, query)
            parts = (split(elements, members) if isinstance(area, Block)
                     else {area: elements})
            for tile, part in parts.items():
                cache.store(tile, part)
                leaves.append(tile)
                on_tile(tile, "done")
            bytes_total += size
            consecutive = 0
            done += 1
            if queue:
                client.pause(client.pause_s, cancel)
        except _TooHeavy as exc:
            log.info("%s too heavy: %s", area.key, exc)
            if isinstance(area, Block):             # ask for its tiles one by one
                queue[:0] = [t for t in members if cache.load(t) is None]
            elif area.level < config.MAX_SPLIT_LEVEL:
                cache.mark_split(area)
                on_tile(area, "split")
                queue[:0] = area.children()
            else:
                failed.append((area, str(exc)))
                on_tile(area, "failed")
                consecutive += 1
                done += 1
        except DownloadError as exc:
            for tile in members:
                failed.append((tile, str(exc)))
                on_tile(tile, "failed")
            consecutive += 1
            done += 1
        if consecutive >= 3:            # probably offline: stop instead of grinding on
            break
    if failed:
        left = len(failed) + sum(len(a.tiles) if isinstance(a, Block) else 1 for a in queue)
        raise DownloadError(
            f"{left} parça indirilemedi (son hata: {failed[-1][1]}). İnen parçalar "
            "kaydedildi; tekrar denediğinizde kaldığı yerden devam eder.")
    progress(done, done, f"İndirme tamamlandı ({bytes_total / 1e6:.1f} MB yeni veri)")
    return sorted(set(leaves))
