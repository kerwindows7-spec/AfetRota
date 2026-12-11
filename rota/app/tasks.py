"""One background task at a time; the interface polls its status."""
import logging
import threading

from ..errors import Cancelled, RotaError

log = logging.getLogger(__name__)


class TaskManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._status = {"id": 0, "state": "idle"}
        self._tiles = {}

    @property
    def busy(self) -> bool:
        return self._status["state"] == "running"

    def start(self, kind: str, work) -> int:
        """work(progress, cancel, on_tile) returns a JSON-serialisable result."""
        with self._lock:
            if self.busy:
                raise RotaError("Önce devam eden işlemin bitmesini bekleyin.")
            task_id = self._status["id"] + 1
            self._cancel = cancel = threading.Event()
            self._tiles = {}
            self._status = {"id": task_id, "kind": kind, "state": "running",
                            "done": 0, "total": 0, "text": "Başlatılıyor..."}

        def progress(done, total, text):
            with self._lock:
                self._status.update(done=done, total=total, text=text)

        def on_tile(tile, state):
            with self._lock:
                self._tiles[tile.key] = {"bbox": tile.bbox, "state": state}

        def body():
            try:
                update = {"state": "done", "result": work(progress, cancel, on_tile)}
            except Cancelled as exc:
                update = {"state": "cancelled", "error": str(exc)}
            except RotaError as exc:
                log.warning("%s failed: %s", kind, exc)
                update = {"state": "error", "error": str(exc)}
            except Exception as exc:          # shown to the user, details in the log
                log.exception("%s failed", kind)
                update = {"state": "error", "error": f"Beklenmeyen hata: {exc!r}"}
            with self._lock:
                self._status.update(update)

        self._thread = threading.Thread(target=body, daemon=True)
        self._thread.start()
        return task_id

    def status(self) -> dict:
        with self._lock:
            return {**self._status, "tiles": list(self._tiles.values())}

    def cancel(self) -> None:
        self._cancel.set()
        with self._lock:
            if self.busy:
                self._status["text"] = "İptal ediliyor (sunucu yanıtı beklenebilir)..."

    def wait(self, timeout=None) -> None:
        if self._thread:
            self._thread.join(timeout)
