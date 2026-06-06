"""Handler for list_memory_scopes tool."""

from __future__ import annotations

import logging

from agy.hindsight.client import HindsightClient
from agy.mcp.tools._scopes import list_rolledup_scopes
from agy.mcp.tools.tool_def import ToolDef
from agy.sync.vault_registry import VaultConfig

log = logging.getLogger(__name__)

_BROWSE_DEPTH = 2

_DESCRIPTION = """\
List the hierarchical scopes that organize the user's memories in '{vault_name}'.

Scopes are nested, path-like labels (e.g. "/projects", "/projects/atlas") that group related
memories. They reflect how the user organized their own memories — so the hierarchy is
meaningful, not an inferred grouping.

Use this to find a narrower scope for a targeted search with `search_user_memories`.

Args:
    scope: (Optional) Scope to expand (e.g. "/projects/atlas"). Defaults to "/" (root).

Returns:
    results: a list of scopes (the requested scope and its descendants), up to {depth} levels
        beneath it. Each entry:
        - scope: pass this to `search_user_memories` to search within it.
        - memories: total memories under this scope, including its descendants.
        - expandable: present and true when this scope has direct child scopes not listed
            in this response; omitted otherwise. Pass the entry's `scope` to
            `list_memory_scopes` to expand them.
"""


def make_tool(client: HindsightClient, vault: VaultConfig) -> ToolDef:
    """Build the list_memory_scopes tool definition."""

    def list_memory_scopes(
        scope: str | None = None,
    ) -> dict:
        log.info("list_memory_scopes: scope=%s", scope)
        entries = list_rolledup_scopes(client, scope, _BROWSE_DEPTH)
        log.info("list_memory_scopes: returning %d scopes", len(entries))
        return _to_response(entries)

    return ToolDef(
        handler=list_memory_scopes,
        name="list_memory_scopes",
        description=_DESCRIPTION.format(vault_name=vault.name, depth=_BROWSE_DEPTH),
    )


# --- Internal helpers ---


def _to_response(entries) -> dict:
    scopes = []
    for entry in entries:
        item: dict = {"scope": entry.scope, "memories": entry.total}
        if entry.has_unlisted_children:
            item["expandable"] = True
        scopes.append(item)
    return {"results": scopes}
