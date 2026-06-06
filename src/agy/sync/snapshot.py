"""Filesystem snapshot — walk, hash, diff, persist."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from agy.sync._state import STATE_DIR, load_json, save_json
from agy.sync._state import doc_snapshot as _doc_path
from agy.sync._state import reflect_snapshot as _reflect_path

log = logging.getLogger(__name__)
_HASH_CHUNK_SIZE = 65536
# Change this value to force full re-sync on all vaults.
# Examples: tag prefix/format change, scope normalization rules, reflection name derivation,
# reflection defaults (mode, fact_types, depth), walk exclusion rules.
_SYNC_VERSION = "1.0"


@dataclass(frozen=True, slots=True)
class FileEntry:
    rel_path: str
    content_hash: str  # content only — identity across renames + modified vs patched
    sync_hash: str  # content + version — the "needs processing" gate
    mtime: float
    size: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    taken_at: float
    files: dict[str, FileEntry]


@dataclass(frozen=True, slots=True)
class Diff:
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    patched: list[str] = field(default_factory=list)  # metadata-only change (version bump)
    renamed: list[tuple[str, str]] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.modified or self.patched or self.renamed or self.deleted)


# --- Public API ---


def walk(
    vault_path: Path,
    suffixes: list[str],
    previous: Snapshot | None = None,
) -> Snapshot:
    """Walk the vault directory and build a snapshot.

    Uses mtime+size from previous snapshot as a fast-path to skip re-hashing.
    """
    log.debug("walk vault_path=%s suffixes=%s", vault_path, suffixes)
    prev_files = previous.files if previous else {}
    files: dict[str, FileEntry] = {}

    matched = _collect_paths(vault_path, suffixes)

    for rel, path in sorted(matched.items()):
        entry = _build_entry(path, rel, prev_files.get(rel))
        if entry:
            files[rel] = entry

    log.debug("walk found %d files", len(files))
    return Snapshot(taken_at=time.time(), files=files)


def compute_diff(previous: Snapshot | None, current: Snapshot) -> Diff:
    """Compare two snapshots and classify changes.

    Rename detection: if a deleted file's content hash matches exactly one
    added file's hash, classify as renamed. Ambiguous matches (1:N or N:1)
    are left as separate add+delete.
    """
    prev_files = previous.files if previous else {}
    prev_keys = set(prev_files.keys())
    curr_keys = set(current.files.keys())

    only_prev = prev_keys - curr_keys
    only_curr = curr_keys - prev_keys
    common = prev_keys & curr_keys

    modified = []
    patched = []
    for p in sorted(common):
        if current.files[p].sync_hash == prev_files[p].sync_hash:
            continue
        if current.files[p].content_hash != prev_files[p].content_hash:
            modified.append(p)
        else:
            patched.append(p)

    deleted_hashes: dict[str, list[str]] = {}
    for p in only_prev:
        deleted_hashes.setdefault(prev_files[p].content_hash, []).append(p)

    added_hashes: dict[str, list[str]] = {}
    for p in only_curr:
        added_hashes.setdefault(current.files[p].content_hash, []).append(p)

    # Rename detection: 1:1 hash match between deleted and added
    renamed: list[tuple[str, str]] = []
    matched_deleted: set[str] = set()
    matched_added: set[str] = set()

    for h, del_paths in deleted_hashes.items():
        add_paths = added_hashes.get(h)
        if add_paths and len(del_paths) == 1 and len(add_paths) == 1:
            renamed.append((del_paths[0], add_paths[0]))
            matched_deleted.add(del_paths[0])
            matched_added.add(add_paths[0])

    added = sorted(p for p in only_curr if p not in matched_added)
    deleted = sorted(p for p in only_prev if p not in matched_deleted)
    renamed.sort()

    return Diff(added=added, modified=modified, patched=patched, renamed=renamed, deleted=deleted)


def load_snapshot(state_path: Path) -> Snapshot | None:
    """Load snapshot from disk. Returns None if missing or corrupt."""
    return load_json(state_path, Snapshot)


def save_snapshot(state_path: Path, snapshot: Snapshot) -> None:
    """Write snapshot to disk atomically."""
    save_json(state_path, snapshot)


def load_doc_snapshot(vault_path: Path) -> Snapshot | None:
    return load_snapshot(_doc_path(vault_path))


def save_doc_snapshot(vault_path: Path, snapshot: Snapshot) -> None:
    save_snapshot(_doc_path(vault_path), snapshot)


def load_reflect_snapshot(vault_path: Path) -> Snapshot | None:
    return load_snapshot(_reflect_path(vault_path))


def save_reflect_snapshot(vault_path: Path, snapshot: Snapshot) -> None:
    save_snapshot(_reflect_path(vault_path), snapshot)


# --- Internal helpers ---


def _collect_paths(vault_path: Path, suffixes: list[str]) -> dict[str, Path]:
    """Walk vault with directory pruning, match suffixes, return {rel_path: absolute_path}."""
    matched: dict[str, Path] = {}
    root = str(vault_path)
    for dirpath, dirnames, filenames in os.walk(vault_path):
        if dirpath == root:
            dirnames[:] = [d for d in dirnames if d != STATE_DIR]
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fname in filenames:
            if fname.startswith(("_", ".")) or fname.endswith(".rr.md"):
                continue
            if not any(fname.endswith(s) for s in suffixes):
                continue
            path = Path(dirpath) / fname
            if not path.is_file():
                continue
            rel = str(path.relative_to(vault_path))
            matched[rel] = path
    log.debug("_collect_paths matched=%d", len(matched))
    return matched


def _build_entry(path: Path, rel_path: str, prev: FileEntry | None) -> FileEntry | None:
    """Stat and hash a file. Returns None if inaccessible."""
    try:
        stat = path.stat()
    except OSError:
        log.warning("Cannot stat %s, skipping", path)
        return None

    mtime = stat.st_mtime
    size = stat.st_size
    hashes = _resolve_hashes(path, prev, mtime, size)
    if hashes is None:
        return None

    content_hash, sync_hash = hashes
    return FileEntry(
        rel_path=rel_path, content_hash=content_hash, sync_hash=sync_hash, mtime=mtime, size=size
    )


def _hash_file(path: Path) -> str | None:
    """SHA-256 of file content. Returns None if unreadable."""
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(_HASH_CHUNK_SIZE), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        log.warning("Cannot read %s, skipping", path)
        return None


def _resolve_hashes(
    path: Path, prev: FileEntry | None, mtime: float, size: int
) -> tuple[str, str] | None:
    """Return (content_hash, sync_hash). Reuses content_hash from prev if mtime+size match."""
    # Fast-path: skip re-hash if mtime+size unchanged.
    if prev and prev.mtime == mtime and prev.size == size:
        content_hash = prev.content_hash
    else:
        content_hash = _hash_file(path)
        if content_hash is None:
            return None
    sync_hash = hashlib.sha256(f"{content_hash}{_SYNC_VERSION}".encode()).hexdigest()
    return content_hash, sync_hash
