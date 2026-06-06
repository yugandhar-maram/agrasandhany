"""Scope tag derivation."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

_SEP = "/"
_TAG_PREFIX = "agy:scope::"
_WHITESPACE = re.compile(r"\s+")

ROOT_SCOPE = _SEP


def to_scope_tag(path: str) -> str:
    """Build scope tag from a path string (e.g. "projects/backend").

    Underscore-prefix directories are excluded.
    Segments are normalized (lowercase, spaces→underscores).
    Empty or "/" produces the root scope tag 'agy:scope::/'.
    """
    return f"{_TAG_PREFIX}{_normalize_scope(path)}"


def to_ancestor_scope_tags(path: str) -> list[str]:
    """Build ancestor scope tags (all levels above the leaf)."""
    segments = normalize_segments(path)
    if not segments:
        return []
    tags = [f"{_TAG_PREFIX}{_SEP}"]
    for i in range(1, len(segments)):
        tags.append(f"{_TAG_PREFIX}{_segments_to_scope(segments[:i])}")
    return tags


def scope_from_tag(tag: str) -> str:
    """Extract scope from tag."""
    scope = tag.removeprefix(_TAG_PREFIX)
    if scope == tag or not scope:
        raise ValueError(f"not a valid scope tag: {tag!r}")
    return scope


def extract_scope_tags(tags: list[str]) -> list[str]:
    """Return all scope tags from a tag list."""
    return [t for t in tags if t.startswith(_TAG_PREFIX)]


def _normalize_scope(path: str) -> str:
    """Normalize a user-provided path to a canonical scope string."""
    return _segments_to_scope(normalize_segments(path))


def _segments_to_scope(segments: list[str]) -> str:
    """Join segments into an absolute scope string."""
    return f"{_SEP}{_SEP.join(segments)}"


def normalize_segments(path: str) -> list[str]:
    """Split path into segments, filtering underscore-prefix dirs, normalizing to lowercase."""
    parts = PurePosixPath(_canonical_path(path)).parts
    filtered = [p for p in parts if p != _SEP and not p.startswith("_")]
    return [_WHITESPACE.sub("_", p.lower()) for p in filtered]


def _canonical_path(path: str) -> str:
    """Ensure path is absolute-style for consistent processing."""
    if path == ".":
        return _SEP
    if not path.startswith(_SEP):
        return _SEP + path
    return path
