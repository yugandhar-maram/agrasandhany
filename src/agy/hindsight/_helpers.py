"""Internal helpers for tag construction, sanitization, and response parsing."""

from __future__ import annotations

import logging

from agy.hindsight.models import (
    Document,
    Memory,
    MentalModel,
    RecallRequest,
    RetainDocRequest,
    TriggerMode,
)

log = logging.getLogger(__name__)

_PATH_PREFIX = "agy:path::/"


def _path_tag(rel_path: str) -> str:
    return f"{_PATH_PREFIX}{rel_path}"


def _extract_path(tags: list[str]) -> str | None:
    """Extract path from path tag. Returns None for non-agy entities."""
    found: list[str] = [t[len(_PATH_PREFIX) :] for t in tags if t.startswith(_PATH_PREFIX)]
    if not found:
        return None
    if len(found) > 1:
        raise RuntimeError(f"Multiple path tags in response: {found}")
    return found[0]


def _sanitize_tags(tags: list[str]) -> list[str]:
    """Drop any caller-provided path tags and warn."""
    sanitized = []
    for t in tags:
        if t.startswith(_PATH_PREFIX):
            log.warning("Dropping caller-provided path tag: %s", t)
        else:
            sanitized.append(t)
    return sanitized


def _build_wire_tags(rel_path: str, domain_tags: list[str]) -> list[str]:
    """Inject path tag, deduplicate, preserve order."""
    sanitized = _sanitize_tags(domain_tags)
    return list(dict.fromkeys([_path_tag(rel_path)] + sanitized))


def _strip_path_tags(tags: list[str]) -> list[str]:
    return [t for t in tags if not t.startswith(_PATH_PREFIX)]


# --- Payload builders ---


def _build_retain_payload(req: RetainDocRequest, uuid: str) -> dict:
    wire_tags = _build_wire_tags(req.path, req.tags)
    item: dict = {
        "content": req.content,
        "document_id": uuid,
        "tags": wire_tags,
        # list[list[str]] per API contract — each inner list is one scope group
        "observation_scopes": [_sanitize_tags(req.tags)],
    }
    if req.context:
        item["context"] = req.context
    if req.timestamp:
        item["timestamp"] = req.timestamp
    if req.metadata:
        item["metadata"] = req.metadata
    return {"items": [item]}


def _build_recall_payload(req: RecallRequest) -> dict:
    payload: dict = {"query": req.query}
    if req.tags:
        payload["tags"] = req.tags
        payload["tags_match"] = "any_strict"
    if req.types:
        payload["types"] = req.types
    if req.query_timestamp:
        payload["query_timestamp"] = req.query_timestamp
    return payload


def _parse_document(raw: dict) -> Document | None:
    all_tags = raw.get("tags", [])
    path = _extract_path(all_tags)
    if not path:
        return None
    return Document(
        path=path,
        tags=_strip_path_tags(all_tags),
        updated_at=raw.get("updated_at"),
        memory_unit_count=raw.get("memory_unit_count"),
    )


def _parse_memories(raw_list: list[dict]) -> list[Memory]:
    return [
        Memory(
            id=r["id"],
            text=r["text"],
            tags=r["tags"],
            type=r.get("type"),
            doc_id=r.get("document_id"),
            context=r.get("context"),
            occurred_start=r.get("occurred_start"),
            occurred_end=r.get("occurred_end"),
        )
        for r in raw_list
    ]


def _parse_mental_model(raw: dict) -> MentalModel | None:
    all_tags = raw.get("tags", [])
    path = _extract_path(all_tags)
    if not path:
        return None
    trigger = raw.get("trigger") or {}
    return MentalModel(
        path=path,
        name=raw.get("name", ""),
        tags=_strip_path_tags(all_tags),
        source_query=raw.get("source_query"),
        is_generated=raw.get("reflect_response") is not None,
        last_refreshed_at=raw.get("last_refreshed_at"),
        content=raw.get("content"),
        trigger_mode=TriggerMode(trigger["mode"]) if trigger.get("mode") else None,
        refresh_after_consolidation=trigger.get("refresh_after_consolidation", True),
        exclude_mental_models=trigger.get("exclude_mental_models", False),
    )
