"""Shared scope helpers for MCP tools."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass

from agy.hindsight.client import HindsightClient
from agy.sync.scope import (
    ROOT_SCOPE,
    _normalize_scope,
    _segments_to_scope,
    scope_from_tag,
    to_scope_tag,
)

log = logging.getLogger(__name__)

_DEFAULT_DEPTH = 2
_MAX_TOP_SCOPES = 10
_SCOPES_SECTION_TITLE = "Top-level scopes"


def _parts(scope: str) -> list[str]:
    """Split scope into non-empty segments."""
    return [p for p in scope.split("/") if p]


@dataclass(frozen=True, slots=True)
class ScopeEntry:
    scope: str
    direct: int  # memories tagged at this exact scope (0 = none)
    descendants: int  # memories in all strictly-deeper scopes
    has_unlisted_children: bool  # true when child scopes fall past the depth cutoff

    @property
    def total(self) -> int:
        """Memories under this scope, including its descendants."""
        return self.direct + self.descendants


def list_rolledup_scopes(
    client: HindsightClient, prefix: str | None = None, max_depth: int = 2
) -> list[ScopeEntry]:
    """List scopes with memory counts, rolled up to max_depth."""
    resolved_prefix, entries = list_scopes(client, prefix)
    resolved_depth = max_depth if max_depth >= 0 else _DEFAULT_DEPTH
    return rollup_scopes(resolved_prefix, entries, resolved_depth)


def list_scopes(
    client: HindsightClient, prefix: str | None = None
) -> tuple[str, list[tuple[str, int]]]:
    """Resolve prefix and fetch all matching scope entries with counts."""
    resolved_prefix = _normalize_scope(prefix or ROOT_SCOPE).rstrip("*").rstrip("/")
    items = client.list_tags(q=to_scope_tag(resolved_prefix + "*"))
    entries = [
        (scope, item["count"])
        for item in items
        if _is_boundary_match(resolved_prefix, scope := scope_from_tag(item["tag"]))
    ]
    return resolved_prefix, entries


def _is_boundary_match(base: str, scope: str) -> bool:
    """True if scope is the base itself or a descendant under base/."""
    return scope == base or scope.startswith(base + "/")


def rollup_scopes(base: str, scopes: list[tuple[str, int]], max_depth: int) -> list[ScopeEntry]:
    """Aggregate scope counts into one entry per scope within max_depth.

    Each count rolls up to all of a scope's ancestors; scopes deeper than max_depth fold
    into their nearest ancestor within max_depth, which is flagged `has_unlisted_children`.
    """
    base_depth = len(_parts(base))
    direct: dict[str, int] = defaultdict(int)
    descendants: dict[str, int] = defaultdict(int)
    has_unlisted_children: dict[str, bool] = defaultdict(bool)

    for scope, count in scopes:
        parts = _parts(scope)
        rel_depth = len(parts) - base_depth
        visible = min(rel_depth, max_depth)
        # Roll this count up into each ancestor within max_depth.
        for depth in range(base_depth, base_depth + visible):
            descendants[_segments_to_scope(parts[:depth])] += count
        if rel_depth <= max_depth:
            direct[scope] += count
        else:
            # Deeper than max_depth: fold into the nearest ancestor within max_depth and
            # flag that it has unlisted children.
            key = _segments_to_scope(parts[: base_depth + max_depth])
            descendants[key] += count
            has_unlisted_children[key] = True

    all_keys = sorted(set(direct) | set(descendants))
    return [ScopeEntry(k, direct[k], descendants[k], has_unlisted_children[k]) for k in all_keys]


def top_scopes_section(client: HindsightClient) -> str:
    """Build a summary of top-level scopes for embedding in tool descriptions."""
    entries = []
    try:
        entries = list_rolledup_scopes(client, ROOT_SCOPE, 1)
    except Exception as e:
        log.warning("Failed to resolve top scopes for tool description: %s", e)
    lines = [
        f"- {e.scope} (~{e.total} memories)"
        for e in entries[:_MAX_TOP_SCOPES]
        if e.scope != ROOT_SCOPE
    ]
    header = f"\n{_SCOPES_SECTION_TITLE}:"
    if not lines:
        return f"{header} (none yet)\n"
    body = "\n".join(lines)
    return f"{header}\n{body}\n"
