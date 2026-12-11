"""Crash-safe file writing: a file is either complete or absent."""
import gzip
import json
import os
import tempfile
from pathlib import Path


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def write_json(path: Path, obj) -> None:
    atomic_write_bytes(path, json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8"))


def write_json_gz(path: Path, obj) -> None:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    atomic_write_bytes(path, gzip.compress(raw, compresslevel=5))


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_json_gz(path: Path):
    """Raises OSError / EOFError / ValueError / zlib.error when the file is damaged."""
    return json.loads(gzip.decompress(Path(path).read_bytes()).decode("utf-8"))
