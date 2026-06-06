"""Response and request models for the Hindsight client."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class TriggerMode(StrEnum):
    DELTA = "delta"
    FULL = "full"


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Document:
    path: str
    tags: list[str]
    updated_at: str | None = None
    memory_unit_count: int | None = None


@dataclass(frozen=True, slots=True)
class MentalModel:
    path: str
    name: str
    tags: list[str]
    source_query: str | None = None
    is_generated: bool = False
    last_refreshed_at: str | None = None
    content: str | None = None
    trigger_mode: TriggerMode | None = None
    refresh_after_consolidation: bool = True
    exclude_mental_models: bool = False


@dataclass(frozen=True, slots=True)
class ListDocsResponse:
    items: list[Document]
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class ListMMResponse:
    items: list[MentalModel]
    next_offset: int | None


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RetainDocRequest:
    path: str
    content: str
    tags: list[str]
    context: str | None = None
    timestamp: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PatchDocTagsRequest:
    path: str
    tags: list[str]


@dataclass(frozen=True, slots=True)
class UpsertMMRequest:
    path: str
    name: str
    source_query: str
    tags: list[str]
    trigger: dict


@dataclass(frozen=True, slots=True)
class UpdateBankConfigRequest:
    """Bank config update payload.

    Non-nullable server fields (retain_extraction_mode, enable_observations) require
    explicit values — Hindsight stores null in JSONB which poisons the typed config.
    Nullable fields (str | None) are safe to omit; null means "no override."
    """

    # Retain (fact extraction from documents)
    retain_mission: str | None = None
    retain_extraction_mode: str = "concise"
    retain_custom_instructions: str | None = None

    # Observations (auto-consolidated knowledge)
    enable_observations: bool = True
    observations_mission: str | None = None

    # Reflect (mental model generation)
    reflect_mission: str | None = None

    # Recall — always include source chunks so reflections have original context.
    # Not exposed in vault.toml; server default is False.
    recall_include_chunks: bool = True


# ---------------------------------------------------------------------------
# Recall
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecallRequest:
    query: str
    types: list[str] | None = None
    tags: list[str] | None = None
    query_timestamp: str | None = None


@dataclass(frozen=True, slots=True)
class Memory:
    id: str
    text: str
    tags: list[str]
    type: str | None = None
    doc_id: str | None = None
    context: str | None = None
    occurred_start: str | None = None
    occurred_end: str | None = None


@dataclass(frozen=True, slots=True)
class RecallResponse:
    results: list[Memory]


# ---------------------------------------------------------------------------
# Document detail
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DocumentDetail:
    id: str
    original_text: str
