"""A private web server on 127.0.0.1 that connects the interface to the service.

Protection: it listens only on this computer, every data request needs a random
token created at start-up, and the Host header is checked.
"""
import json
import logging
import mimetypes
import os
import secrets
import shutil
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..errors import RotaError

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_JSON = 20 * 1024 * 1024
MAX_UPLOAD = 3 * 1024 ** 3
TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html",
         ".svg": "image/svg+xml"}       # fixed: the Windows registry may be wrong
FILE_KINDS = {"graphml": ("GraphML (*.graphml)",), "rota": ("AfetRota paketi (*.rota)",),
              "csv": ("CSV (*.csv;*.txt)",), "geojson": ("GeoJSON (*.geojson;*.json)",)}
# Only our own script files may load ('unsafe-eval' is left for pywebview's own helpers)
CSP = ("script-src 'self' 'unsafe-eval'; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'")


class AppServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, service, tiles, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.service, self.tiles = service, tiles
        self.token = secrets.token_urlsafe(24)
        self.dialogs = None             # set by the desktop window
        self.files = {}                 # id -> path chosen by the user or uploaded
        self.downloads = {}             # id -> (path, file name), browser mode
        self.temp = Path(tempfile.mkdtemp(prefix="afetrota-"))

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/?token={self.token}"

    def start(self) -> None:
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.service.tasks.cancel()
        self.shutdown()
        self.server_close()
        shutil.rmtree(self.temp, ignore_errors=True)

    def remember(self, path) -> str:
        key = secrets.token_hex(12)
        self.files[key] = str(path)
        return key

    def file_path(self, key) -> str:
        if key not in self.files:
            raise RotaError("Dosya bulunamadı; tekrar seçin.")
        return self.files[key]

    # ---- actions ------------------------------------------------------------
    def action(self, name: str, data: dict):
        service = self.service
        if name == "open":
            return service.open(data["slug"])
        if name == "compute":
            return service.compute(data["slug"], data["roles"], data.get("scenario"))
        if name == "alternatives":
            return service.alternatives(**data)
        if name == "scenario":
            return service.save_scenario(data["slug"], data["scenario"])
        if name == "risk-download":
            return service.risk_download(data["slug"], data.get("refresh", False))
        if name == "risk-import":
            path = self.file_path(data.pop("file"))
            return service.risk_import(path=path, **data)
        if name == "risk-clear-imports":
            return service.risk_clear_imports(data["slug"])
        if name == "plan":
            return service.plan(data["points"], data.get("coverage", "wide"))
        if name == "build":
            return service.build(**data)
        if name == "import-graphml":
            path = self.file_path(data.pop("file"))
            return service.import_graphml(path=path, **data)
        if name == "import-package":
            return service.import_package(self.file_path(data["file"]))
        if name == "parse-csv":
            if "file" in data:
                try:
                    text = Path(self.file_path(data["file"])).read_text(encoding="utf-8-sig")
                except (OSError, UnicodeError) as exc:
                    raise RotaError(f"CSV okunamadı (UTF-8 olmalı): {exc}") from exc
                return service.parse_csv(text)
            return service.parse_csv(data["text"])
        if name == "cancel":
            service.tasks.cancel()
            return {}
        if name == "delete-project":
            return service.delete_project(data["slug"])
        if name == "save-route":
            return service.save_route(data["slug"], data["name"])
        if name == "load-route":
            return service.load_route(data["slug"], data["stem"])
        if name == "delete-route":
            return service.delete_route(data["slug"], data["stem"])
        if name == "settings":
            return service.set_settings(data)
        if name == "pick-file":
            return self.pick_file(data["kind"])
        if name == "export":
            return self.export(**data)
        raise RotaError(f"Bilinmeyen işlem: {name}")

    def pick_file(self, kind):
        """Native dialog when there is a window; otherwise the page uploads the file."""
        if kind not in FILE_KINDS:
            raise RotaError("Geçersiz dosya türü.")
        if not self.dialogs:
            return {"upload": True}
        path = self.dialogs.open_file(FILE_KINDS[kind])
        if not path:
            return {"cancelled": True}
        return {"file": self.remember(path), "name": os.path.basename(path)}

    def export(self, kind, slug="", points=None):
        name, description, write = self.service.export(kind, slug, points)
        if self.dialogs:
            path = self.dialogs.save_file(name, (description,))
            if not path:
                return {"cancelled": True}
        else:
            path = self.temp / f"{secrets.token_hex(8)}-{name}"
        try:
            write(path)
        except OSError as exc:
            raise RotaError(f"Dosya kaydedilemedi: {exc}") from exc
        if self.dialogs:
            return {"saved": os.path.basename(path)}
        key = secrets.token_hex(12)
        self.downloads[key] = (path, name)
        return {"download": key, "name": name}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AfetRota"

    def log_message(self, *args):       # a windowed EXE has no console
        pass

    def reply(self, status, body: bytes, content_type, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        headers = dict(extra)
        headers.setdefault("Cache-Control", "no-store")
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, status=200):
        self.reply(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def refuse(self, status, message="Reddedildi"):
        self.close_connection = True    # any unread body must not be parsed as a request
        self.json({"error": message}, status)

    def host_ok(self) -> bool:
        port = self.server.server_port
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def token_ok(self, value) -> bool:
        return secrets.compare_digest(str(value or "").encode(), self.server.token.encode())

    def guarded(self, work):
        try:
            work()
        except RotaError as exc:
            self.refuse(400, str(exc))
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("bad request %s: %r", self.path, exc)
            self.refuse(400, "Geçersiz istek.")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as exc:
            log.exception("request failed: %s", self.path)
            self.refuse(500, f"Beklenmeyen hata: {exc!r}")

    def do_GET(self):
        self.guarded(self._get)

    def do_POST(self):
        self.guarded(self._post)

    def _get(self):
        if not self.host_ok():
            return self.refuse(403)
        url = urllib.parse.urlparse(self.path)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        path = url.path
        if path.startswith("/tiles/"):
            if not self.token_ok(query.get("t")):
                return self.refuse(403)
            z, x, y = path[len("/tiles/"):].removesuffix(".png").split("/")
            data = self.server.tiles.get(int(z), int(x), int(y))
            if data is None:
                return self.reply(404, b"", "image/png")
            return self.reply(200, data, "image/png",
                              [("Cache-Control", "private, max-age=86400")])
        if path.startswith("/download/"):
            if not self.token_ok(query.get("t")):
                return self.refuse(403)
            file, name = self.server.downloads[path.rsplit("/", 1)[1]]
            quoted = urllib.parse.quote(name)
            return self.reply(200, Path(file).read_bytes(), "application/octet-stream", [
                ("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")])
        if path.startswith("/api/"):
            if not self.token_ok(self.headers.get("X-Token")):
                return self.refuse(403)
            service = self.server.service
            if path == "/api/state":
                return self.json(service.state())
            if path == "/api/task":
                return self.json(service.tasks.status())
            if path == "/api/project":
                return self.json(service.project(query["slug"]))
            if path == "/api/roads":
                return self.reply(200, service.roads(query["slug"]),
                                  "application/octet-stream")
            if path == "/api/risk":
                return self.reply(200, service.layer(query["slug"], query["layer"]),
                                  "application/octet-stream")
            if path == "/api/sample":
                return self.json(service.sample())
            return self.refuse(404, "Bulunamadı")
        return self._static(path)

    def _static(self, path):
        target = (WEB_DIR / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        if WEB_DIR not in target.parents or not target.is_file():
            return self.refuse(404, "Bulunamadı")
        kind = TYPES.get(target.suffix) or mimetypes.guess_type(target.name)[0] \
            or "application/octet-stream"
        extra = [("Content-Security-Policy", CSP)] if target.suffix == ".html" else []
        self.reply(200, target.read_bytes(), f"{kind}; charset=utf-8", extra)

    def _post(self):
        url = urllib.parse.urlparse(self.path)
        if not self.host_ok() or not self.token_ok(self.headers.get("X-Token")):
            return self.refuse(403)
        length = int(self.headers.get("Content-Length") or 0)
        if url.path == "/api/upload":
            kind = urllib.parse.parse_qs(url.query).get("kind", [""])[0]
            if kind not in FILE_KINDS or not 0 < length <= MAX_UPLOAD:
                return self.refuse(400, "Dosya kabul edilmedi.")
            target = self.server.temp / f"{secrets.token_hex(12)}.{kind}"
            with open(target, "wb") as handle:
                left = length
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        return self.refuse(400, "Dosya yarım kaldı.")
                    handle.write(chunk)
                    left -= len(chunk)
            return self.json({"file": self.server.remember(target)})
        if not url.path.startswith("/api/") or not 0 <= length <= MAX_JSON:
            return self.refuse(400, "Geçersiz istek.")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            return self.refuse(400, "Geçersiz istek.")
        return self.json(self.server.action(url.path[len("/api/"):], data))
