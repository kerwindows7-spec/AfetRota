"""Optional online background map. Follows the OpenStreetMap tile usage policy:
identifies the app, caches for at least 7 days, fetches only what is on screen."""
import email.utils
import logging
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..fileio import atomic_write_bytes

log = logging.getLogger(__name__)
MAX_AGE_S = 7 * 24 * 3600
OFFLINE_PAUSE_S = 30


class TileProxy:
    def __init__(self, cache_dir, url_template: str, user_agent: str, timeout=8):
        self.cache_dir = Path(cache_dir)
        self.url, self.user_agent, self.timeout = url_template, user_agent, timeout
        self._slots = threading.Semaphore(2)        # at most two upstream requests
        self._offline_until = 0.0

    def get(self, z: int, x: int, y: int):
        """PNG bytes, or None when the tile is unavailable (offline is normal)."""
        if not (0 <= z <= 19 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
            return None
        path = self.cache_dir / str(z) / str(x) / f"{y}.png"
        try:
            cached = path.read_bytes()
            age = time.time() - path.stat().st_mtime
        except OSError:
            cached, age = None, None
        if cached and age < MAX_AGE_S:
            return cached
        if time.monotonic() < self._offline_until:
            return cached                           # fail fast; an old tile is fine
        headers = {"User-Agent": self.user_agent}
        if cached:
            headers["If-Modified-Since"] = email.utils.formatdate(
                path.stat().st_mtime, usegmt=True)
        try:
            with self._slots:
                if time.monotonic() < self._offline_until:
                    return cached
                request = urllib.request.Request(
                    self.url.format(z=z, x=x, y=y), headers=headers)
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = response.read()
            atomic_write_bytes(path, data)
            return data
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and cached:
                path.touch()
            return cached
        except (OSError, ValueError, KeyError) as exc:
            log.debug("map tile %s/%s/%s: %s", z, x, y, exc)
            self._offline_until = time.monotonic() + OFFLINE_PAUSE_S
            return cached
