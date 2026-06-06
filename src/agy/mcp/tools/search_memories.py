"""Handler for search_user_memories tool."""

from __future__ import annotations

import logging

from agy.hindsight.client import HindsightClient
from agy.hindsight.models import RecallRequest
from agy.mcp.tools._scopes import _SCOPES_SECTION_TITLE, list_scopes, top_scopes_section
from agy.mcp.tools.tool_def import ToolDef
from agy.sync.scope import ROOT_SCOPE, extract_scope_tags, scope_from_tag, to_scope_tag
from agy.sync.vault_registry import VaultConfig

log = logging.getLogger(__name__)

_DEFAULT_LIMIT = 10
_OPTIONAL_FIELDS = ("context", "doc_id", "occurred_start", "occurred_end")

_DESCRIPTION = """\
Search the user's long-term memory collection: '{vault_name}'.

When to use:
- Use proactively whenever stored context would personalize your response
- Use when the user references past activity, decisions, or context not in this conversation
  (e.g. "look up my X", "search my notes on the API redesign", "what did we discuss last stand-up")

Do NOT use for recalling information already in the current conversation.

Query guidance:
- Describe what to recall, not ask a question
  Good: "user's Python testing preferences"
  Bad: "what testing tools does user like?"
- Be specific enough to target relevant memories
  Good: "user's experience with React hooks"
  Bad: "React"

Args:
    query: Natural language description of what to recall (see query guidance).
    scope: (Optional) Narrows search to a scope and its descendants. Omit to search everything.
        Select from the "{scopes_section_title}" section below, or use
        `list_memory_scopes` to discover narrower scopes.
    limit: (Optional) Maximum results to return. Default {default_limit}.
        Use a higher limit for broad queries, the default for specific recalls.

Returns:
    results: a ranked list of memories, each with:
        text, scope, type, context, doc_id, occurred_start/occurred_end

        Additional details:
        - type: memory category
            "world" = facts about people, places, things etc. (e.g. "Atlas uses DynamoDB")
            "experience" = facts about events (e.g. "User debugged auth flow on 2026-03-15")
            "observation" = learnings from multiple memories (e.g. "User prefers TypeScript")
        - context: user-provided context from the source document (omitted when absent)
        - doc_id: reference to the source document the memory was extracted from (omitted for
            observation memories); fetch it with `read_memory_source` for verbatim wording and
            surrounding detail.
        - occurred_start/occurred_end: when this happened or was observed (omitted when absent)
    matched: number of matched memories, before applying limit

{top_scopes_line}
"""


def make_tool(client: HindsightClient, vault: VaultConfig) -> ToolDef:
    """Build the search_user_memories tool definition."""

    def search_memories(
        query: str,
        scope: str | None = None,
        limit: int = _DEFAULT_LIMIT,
    ) -> dict:
        log.info("search_memories: query=%r scope=%s limit=%d", query, scope, limit)
        tags = None
        if scope and scope != ROOT_SCOPE:
            _, entries = list_scopes(client, scope)
            tags = [to_scope_tag(s) for s, _ in entries]
            if not tags:
                log.info("search_memories: unknown scope %r", scope)
                return _unknown_scope_response(scope)
        req = RecallRequest(query=query, tags=tags)
        resp = client.recall(req)
        log.info("search_memories: recalled %d memories", len(resp.results))
        return _format_response(resp, limit)

    return ToolDef(
        handler=search_memories,
        name="search_user_memories",
        description=_DESCRIPTION.format(
            vault_name=vault.name,
            default_limit=_DEFAULT_LIMIT,
            scopes_section_title=_SCOPES_SECTION_TITLE,
            top_scopes_line=top_scopes_section(client),
        ),
    )


# --- Internal helpers ---


def _unknown_scope_response(scope: str) -> dict:
    return {
        "results": [],
        "matched": 0,
        "warning": (
            f"Scope '{scope}' does not exist. Use `list_memory_scopes` to find valid scopes."
        ),
    }


def _format_response(resp, limit: int) -> dict:
    resolved_limit = limit if limit > 0 else _DEFAULT_LIMIT
    memories = []
    for m in resp.results[:resolved_limit]:
        out: dict = {"text": m.text, "type": m.type}
        scope_tags = extract_scope_tags(m.tags)
        if scope_tags:
            out["scope"] = scope_from_tag(scope_tags[0])
        for field in _OPTIONAL_FIELDS:
            if val := getattr(m, field):
                out[field] = val
        memories.append(out)
    return {"results": memories, "matched": len(resp.results)}
