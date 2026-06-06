"""Reflection — domain types, resolution, field resolvers, and templates."""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from agy.hindsight.models import TriggerMode
from agy.sync.scope import normalize_segments, to_ancestor_scope_tags, to_scope_tag
from agy.sync.snapshot import Snapshot

log = logging.getLogger(__name__)

# --- Constants ---

VALID_MODES = tuple(TriggerMode)
VALID_FACT_TYPES = {"world", "experience", "observation"}

DEFAULT_SOURCE_QUERY = """\
Synthesize a dense orientation brief — fuse related facts into coherent \
knowledge rather than summarizing each memory individually. State what is \
known: principal entities, their relationships, decisions made, current \
states, and hard constraints.

Prioritize what's settled and significant over what's transient or in flux. \
Omit procedural detail, redundancies, and anything inferrable from a single \
memory alone. Every sentence should earn its place by telling the reader \
something they'd otherwise need to recall individually."""


# --- Types ---


@dataclass(frozen=True, slots=True)
class ReflectionDefaults:
    source_query: str = DEFAULT_SOURCE_QUERY
    mode: str = TriggerMode.FULL
    fact_types: list[str] = field(default_factory=lambda: ["world", "experience", "observation"])
    depth: int = 1
    refresh_after_consolidation: bool = True


@dataclass(frozen=True, slots=True)
class Trigger:
    """Hindsight trigger payload — controls refresh behavior."""

    mode: str
    fact_types: list[str]
    tags_match: str = "any_strict"
    refresh_after_consolidation: bool = True
    tag_groups: list[dict] | None = None
    exclude_mental_models: bool = False


@dataclass(frozen=True, slots=True)
class ReflectionConfig:
    """Fully resolved reflection — ready for Hindsight."""

    name: str
    source_query: str
    tags: list[str]
    trigger: Trigger


# --- Public API ---


def read_toml(path: Path) -> dict | None:
    """Read and parse a TOML file. Returns None if missing or invalid."""
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return None
    except (OSError, tomllib.TOMLDecodeError) as e:
        log.warning("Cannot load %s, skipping: %s", path, e)
        return None


def load_reflection_defaults(raw: dict) -> ReflectionDefaults:
    """Resolve all reflection default fields from a raw TOML dict."""
    defaults = ReflectionDefaults()
    return ReflectionDefaults(
        mode=_resolve_mode(raw, defaults),
        fact_types=_resolve_fact_types(raw, defaults),
        depth=_resolve_depth(raw, defaults),
        source_query=_resolve_source_query(raw, defaults),
        refresh_after_consolidation=_resolve_refresh_after_consolidation(raw, defaults),
    )


def resolve_reflection(
    rel_path: str,
    vault_path: Path,
    doc_snapshot: Snapshot | None,
    defaults: ReflectionDefaults | None = None,
) -> ReflectionConfig | None:
    """Read .rr.toml, compute name/tags/trigger. Returns None if unreadable or invalid."""
    log.debug("resolve_reflection rel_path=%s", rel_path)
    defaults = defaults or ReflectionDefaults()
    raw = read_toml(vault_path / rel_path)
    if raw is None:
        return None

    mode = _resolve_mode(raw, defaults)
    fact_types = _resolve_fact_types(raw, defaults)
    depth = _resolve_depth(raw, defaults)

    tags = _depth_scope_tags(rel_path, depth, doc_snapshot)

    trigger = _build_trigger(
        mode=mode,
        fact_types=fact_types,
        exclude_mental_models=_resolve_exclude_mental_models(raw),
        refresh_after_consolidation=_resolve_refresh_after_consolidation(raw, defaults),
        scope_tags=tags,
        rel_path=rel_path,
    )

    config = ReflectionConfig(
        name=_name_from_path(rel_path),
        source_query=_resolve_source_query(raw, defaults),
        tags=tags,
        trigger=trigger,
    )
    log.debug("resolve_reflection resolved name=%s tags=%d", config.name, len(config.tags))
    return config


def reflection_fields_block() -> str:
    """Render the reflection defaults as a commented TOML block."""
    d = ReflectionDefaults()
    fact_types_str = ", ".join(f'"{ft}"' for ft in d.fact_types)
    source_lines = "\n".join(f"#   {line}" if line else "#" for line in d.source_query.splitlines())
    return f"""\
# source_query = "..."    # default prompt for reflections without one
# mode = "{d.mode}"       # "delta" (incremental) or "full" (regenerate each time)
# depth = {d.depth}       # 0 = same dir, 1 = up to one level deep, -1 = no depth limit
# fact_types = [{fact_types_str}]

# --- Default source_query (for reference) ---
{source_lines}"""


def render_reflection_template() -> str:
    """Generate a .rr.toml template with defaults filled in."""
    return f"""\
# Uncomment and edit to override defaults.
# See: docs/configuration.md for full reference.

{reflection_fields_block()}
"""


# --- Internal helpers ---


def _resolve_mode(raw: dict, defaults: ReflectionDefaults) -> str:
    mode = raw.get("mode")
    if mode is None:
        return defaults.mode
    if mode in VALID_MODES:
        return mode
    log.warning("Invalid mode '%s', ignoring", mode)
    return defaults.mode


def _resolve_fact_types(raw: dict, defaults: ReflectionDefaults) -> list[str]:
    value = raw.get("fact_types")
    if value is None:
        return defaults.fact_types
    if not isinstance(value, list):
        log.warning("fact_types must be a list, ignoring")
        return defaults.fact_types
    valid = [ft for ft in value if ft in VALID_FACT_TYPES]
    invalid = [ft for ft in value if ft not in VALID_FACT_TYPES]
    if not valid:
        log.warning("No valid fact_types remaining, using defaults: %s", defaults.fact_types)
        return defaults.fact_types
    elif invalid:
        log.warning("Ignoring invalid fact_types: %s", invalid)
    return valid


def _resolve_depth(raw: dict, defaults: ReflectionDefaults) -> int:
    value = raw.get("depth")
    if value is None:
        return defaults.depth
    if isinstance(value, bool) or not isinstance(value, int):
        log.warning("'depth' must be an integer, ignoring")
        return defaults.depth
    if value < -1:
        return -1
    return value


def _resolve_source_query(raw: dict, defaults: ReflectionDefaults) -> str:
    value = raw.get("source_query")
    if value is None:
        return defaults.source_query
    if not isinstance(value, str):
        log.warning("'source_query' must be a string, ignoring")
        return defaults.source_query
    if not value.strip():
        log.warning("Empty source_query, ignoring")
        return defaults.source_query
    return value


def _resolve_refresh_after_consolidation(raw: dict, defaults: ReflectionDefaults) -> bool:
    value = raw.get("refresh_after_consolidation")
    if value is None:
        return defaults.refresh_after_consolidation
    if not isinstance(value, bool):
        log.warning("'refresh_after_consolidation' must be a boolean, ignoring")
        return defaults.refresh_after_consolidation
    return value


def _resolve_exclude_mental_models(raw: dict) -> bool:
    value = raw.get("exclude_mental_models")
    if value is None:
        return False
    if not isinstance(value, bool):
        log.warning("'exclude_mental_models' must be a boolean, ignoring")
        return False
    return value


def _name_from_path(rel_path: str) -> str:
    """Derive reflection name from path.

    Uses last two parent dir segments + filename stem.
    Deduplicates if stem matches last segment.
    """
    p = PurePosixPath(rel_path)
    stem = p.stem
    if stem.endswith(".rr"):
        stem = stem[:-3]

    parent_parts = normalize_segments(str(p.parent))
    context = parent_parts[-2:] if len(parent_parts) >= 2 else parent_parts

    parts = [*context, stem]
    if context and stem == context[-1]:
        parts = context
    return "_".join(parts)


def _depth_scope_tags(rel_path: str, depth: int, doc_snapshot: Snapshot | None) -> list[str]:
    """Compute scope tags from snapshot directories up to depth levels."""
    parent = str(PurePosixPath(rel_path).parent)
    parent_scope = to_scope_tag(parent)

    if not doc_snapshot or depth == 0:
        return [parent_scope]

    parent_segments = normalize_segments(parent)
    scope_set: set[str] = {parent_scope}

    for file_path in doc_snapshot.files:
        file_dir = str(PurePosixPath(file_path).parent)
        file_segments = normalize_segments(file_dir)

        if not _is_descendant(file_segments, parent_segments):
            continue

        effective_depth = len(file_segments) - len(parent_segments)
        if depth == -1 or effective_depth <= depth:
            scope_set.add(to_scope_tag(file_dir))

    tags = sorted(scope_set)
    log.debug("_depth_scope_tags rel_path=%s depth=%d tags=%d", rel_path, depth, len(tags))
    return tags


def _is_descendant(child_segments: list[str], parent_segments: list[str]) -> bool:
    return (
        len(child_segments) > len(parent_segments)
        and child_segments[: len(parent_segments)] == parent_segments
    )


def _build_trigger(
    *,
    mode: str,
    fact_types: list[str],
    exclude_mental_models: bool,
    refresh_after_consolidation: bool,
    scope_tags: list[str],
    rel_path: str,
) -> Trigger:
    parent_dir = str(PurePosixPath(rel_path).parent)
    parent_tags = to_ancestor_scope_tags(parent_dir)

    tag_groups = []
    if scope_tags:
        tag_groups.append({"tags": scope_tags, "match": "any_strict"})
    if parent_tags:
        tag_groups.append({"not": {"tags": parent_tags, "match": "any_strict"}})

    return Trigger(
        mode=mode,
        refresh_after_consolidation=refresh_after_consolidation,
        tag_groups=tag_groups or None,
        fact_types=fact_types,
        exclude_mental_models=exclude_mental_models,
    )
