"""Ground height from the open "Terrain Tiles" set (Mapzen / Tilezen, hosted by AWS).

Each tile is a 256 x 256 PNG; height in metres = red * 256 + green + blue / 256 - 32768.
Only red and green are decoded (1 m steps are enough for a flood screening).
"""
import math
import struct
import threading
import time
import urllib.error
import urllib.request
import zlib
from array import array
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .. import config
from ..errors import Cancelled, DownloadError, check_cancel
from ..fileio import atomic_write_bytes

ATTRIBUTION = ("Terrain Tiles by Mapzen/Tilezen: SRTM (NASA), 3DEP (USGS), "
               "GMTED2010 (USGS), ETOPO1 (NOAA) and other sources")


def decode_png(data: bytes) -> array:
    """Heights (row by row) of a terrarium tile. 8-bit RGB / RGBA, not interlaced."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    at, header, compressed = 8, None, []
    while at + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            compressed.append(body)
        elif kind == b"IEND":
            break
        at += length + 12
    if not header:
        raise ValueError("PNG header missing")
    width, height, depth, colour, _, _, interlace = header
    if (width, height, depth, interlace) != (256, 256, 8, 0) or colour not in (2, 6):
        raise ValueError("unsupported PNG layout")
    bpp = 3 if colour == 2 else 4
    stride = width * bpp
    raw = zlib.decompress(b"".join(compressed))
    if len(raw) != (stride + 1) * height:
        raise ValueError("PNG data has the wrong size")
    heights = array("f", bytes(4 * width * height))
    previous = [bytearray(width), bytearray(width)]     # red and green of the row above
    for y in range(height):
        start = y * (stride + 1)
        method = raw[start]
        current = []
        for channel in range(2):        # PNG filters work on each channel separately
            line = bytearray(raw[start + 1 + channel:start + 1 + stride:bpp])
            above = previous[channel]
            if method == 1:                             # left
                left = 0
                for x in range(width):
                    left = line[x] = (line[x] + left) & 255
            elif method == 2:                           # up
                for x in range(width):
                    line[x] = (line[x] + above[x]) & 255
            elif method == 3:                           # average
                left = 0
                for x in range(width):
                    left = line[x] = (line[x] + ((left + above[x]) >> 1)) & 255
            elif method == 4:                           # Paeth
                left = corner = 0
                for x in range(width):
                    up = above[x]
                    guess = left + up - corner
                    a, b, c = abs(guess - left), abs(guess - up), abs(guess - corner)
                    near = left if a <= b and a <= c else up if b <= c else corner
                    left = line[x] = (line[x] + near) & 255
                    corner = up
            elif method != 0:
                raise ValueError("unknown PNG filter")
            current.append(line)
        previous = current
        red, green = current
        offset = y * width
        for x in range(width):
            heights[offset + x] = red[x] * 256 + green[x] - 32768
    return heights


def tile_position(lat: float, lon: float, zoom: int = config.TERRAIN_ZOOM):
    """(tile x, tile y, pixel x, pixel y)"""
    n = 2 ** zoom
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    tx, ty = int(x), int(y)
    return tx, ty, int((x - tx) * 256), int((y - ty) * 256)


def tiles_for(boxes, zoom: int = config.TERRAIN_ZOOM) -> list:
    found = set()
    for south, west, north, east in boxes:
        x0, y0, _, _ = tile_position(north, west, zoom)
        x1, y1, _, _ = tile_position(south, east, zoom)
        found.update((x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1))
    return sorted(found)


def http_get(url, headers, timeout):
    """Return (status, bytes)."""
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""


class Terrain:
    """Downloads tiles into a cache shared by all projects and reads heights."""

    def __init__(self, root: Path, url: str, user_agent: str, transport=http_get,
                 backoff_s=1.0):
        self.root = Path(root)
        self.url, self.user_agent, self.transport = url, user_agent, transport
        self.backoff_s = backoff_s
        self._decoded = {}

    def path(self, tile) -> Path:
        return self.root / str(config.TERRAIN_ZOOM) / f"{tile[0]}_{tile[1]}.png"

    def _fetch(self, tile, stop):
        url = self.url.format(z=config.TERRAIN_ZOOM, x=tile[0], y=tile[1])
        problem = ""
        for attempt in range(3):
            if stop.is_set():
                return
            try:
                status, data = self.transport(url, {"User-Agent": self.user_agent}, 60)
                if status == 200:
                    decode_png(data)                # never cache a broken file
                    atomic_write_bytes(self.path(tile), data)
                    return
                problem = f"HTTP {status}"
            except (OSError, ValueError, zlib.error, struct.error) as exc:
                problem = str(exc)
            time.sleep(self.backoff_s * (attempt + 1))
        raise DownloadError(f"Yükseklik verisi indirilemedi: {problem}")

    def download(self, tiles, progress=lambda done, total, text: None, cancel=None) -> None:
        missing = [t for t in tiles if not self.path(t).exists()]
        if not missing:
            return
        stop = threading.Event()
        failures = 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(self._fetch, tile, stop) for tile in missing]
            try:
                for done, future in enumerate(as_completed(futures), 1):
                    check_cancel(cancel)
                    try:
                        future.result()
                    except DownloadError as exc:
                        failures += 1
                        problem = exc
                        if failures >= 4:
                            raise
                    progress(done, len(missing),
                             f"Yükseklik verisi: {done}/{len(missing)} parça")
            except (Cancelled, DownloadError):
                stop.set()
                for future in futures:
                    future.cancel()
                raise
        if failures:
            raise problem

    def height(self, lat: float, lon: float):
        """Metres above sea level, or None where no tile is available."""
        tx, ty, px, py = tile_position(lat, lon)
        key = (tx, ty)
        if key not in self._decoded:
            try:
                self._decoded[key] = decode_png(self.path(key).read_bytes())
            except (OSError, ValueError, zlib.error, struct.error):
                self.path(key).unlink(missing_ok=True)      # damaged: fetched again
                self._decoded[key] = None
        tile = self._decoded[key]
        return None if tile is None else tile[py * 256 + px]
