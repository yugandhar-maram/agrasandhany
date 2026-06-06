"""Handler for read_memory_source tool."""

from __future__ import annotations

import logging

from agy.hindsight.client import HindsightClient
from agy.mcp.tools.tool_def import ToolDef

log = logging.getLogger(__name__)

_DESCRIPTION = """\
Fetch the source document that a memory was extracted from.

A source document is the user's raw note in full, from which an LLM extracts individual memories.

Use this after finding a relevant memory with `search_user_memories`, to get the verbatim
wording or surrounding detail.

Args:
    doc_id: the `doc_id` (UUID) field from a prior `search_user_memories` result.

Returns:
    content: the document's full original text, verbatim.
"""


def make_tool(client: HindsightClient) -> ToolDef:
    """Build the read_memory_source tool definition."""

    def get_document(doc_id: str) -> dict[str, str]:
        log.info("get_document: doc_id=%s", doc_id)
        doc = client.get_document(doc_id)
        return {"content": doc.original_text}

    return ToolDef(
        handler=get_document,
        name="read_memory_source",
        description=_DESCRIPTION,
    )
