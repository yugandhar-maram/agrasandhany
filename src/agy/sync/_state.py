"""On-disk state layout, persistence, and locking for per-vault sync state."""

from __future__ import annotations

import fcntl
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import TypeVar

import dacite

T = TypeVar("T")

log = logging.getLogger(__name__)

# --- Layout ---

STATE_DIR = "_agy"


def state_dir(vault_path: Path) -> Path:
    return vault_path / STATE_DIR


def lock_file(vault_path: Path) -> Path:
    return state_dir(vault_path) / "sync.lock"


def doc_snapshot(vault_path: Path) -> Path:
    return state_dir(vault_path) / "doc_state.json"


def reflect_snapshot(vault_path: Path) -> Path:
    return state_dir(vault_path) / "reflect_state.json"


def bank_config_hash(vault_path: Path) -> Path:
    return state_dir(vault_path) / "bank_config_hash"


def scope_hash(vault_path: Path) -> Path:
    return state_dir(vault_path) / "scope_hash"


# --- JSON persistence ---

_DACITE_CONFIG = dacite.Config(type_hooks={Path: Path})


def load_json(path: Path, cls: type[T], *, strict: bool = False) -> T | None:
    """Load a dataclass from a JSON file.

    Returns None if file is missing.
    strict=False (default): returns None on corruption, logs warning.
    strict=True: raises ValueError on corruption.
    """
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return dacite.from_dict(cls, raw, config=_DACITE_CONFIG)
    except (json.JSONDecodeError, dacite.DaciteError, KeyError, TypeError) as e:
        if strict:
            raise ValueError(f"Corrupt file: {path}") from e
        log.warning("Corrupt file %s, returning None: %s", path, e)
        return None


def _json_default(obj: object) -> str:
    if isinstance(obj, Path):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def save_json(path: Path, obj: object) -> None:
    """Save a dataclass to JSON atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(obj), default=_json_default), encoding="utf-8")
    tmp.replace(path)


# --- Locking ---


@contextmanager
def sync_lock(vault_path: Path, *, blocking: bool = False) -> Iterator[bool]:
    """Acquire an exclusive flock on _agy/sync.lock.

    blocking=False (daemon): non-blocking, yields False if held by another process.
    blocking=True (CLI): blocks until lock acquired, always yields True.
    Yields False if lock file cannot be opened (permissions, missing dir).
    """
    lock_path = lock_file(vault_path)
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = lock_path.open("w")
    except OSError as e:
        log.warning("Cannot establish lock %s: %s", lock_path, e)
        yield False
        return

    acquired = False
    try:
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        if blocking:
            log.info("Acquiring sync lock...")
        fcntl.flock(fd, flags)
        acquired = True
    except OSError:
        log.debug("Sync lock held by another process: %s", lock_path)

    try:
        yield acquired
    finally:
        if acquired:
            fcntl.flock(fd, fcntl.LOCK_UN)
        fd.close()
