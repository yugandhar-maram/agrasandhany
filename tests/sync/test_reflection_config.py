"""Tests for reflection_config — field resolution and resolve_reflection."""

from __future__ import annotations

import pytest

from agy.sync.reflection_config import (
    ReflectionDefaults,
    load_reflection_defaults,
    resolve_reflection,
)
from agy.sync.snapshot import FileEntry, Snapshot

# --- load_reflection_defaults ---


def test_empty_dict_returns_all_defaults() -> None:
    result = load_reflection_defaults({})
    expected = ReflectionDefaults()
    assert result == expected


@pytest.mark.parametrize(
    "raw,field,expected",
    [
        ({"mode": "delta"}, "mode", "delta"),
        ({"mode": "full"}, "mode", "full"),
        ({"mode": "bogus"}, "mode", ReflectionDefaults().mode),
        ({"mode": 123}, "mode", ReflectionDefaults().mode),
        ({"depth": 3}, "depth", 3),
        ({"depth": 0}, "depth", 0),
        ({"depth": -1}, "depth", -1),
        ({"depth": -5}, "depth", -1),
        ({"depth": True}, "depth", ReflectionDefaults().depth),
        ({"depth": "2"}, "depth", ReflectionDefaults().depth),
        ({"source_query": "custom prompt"}, "source_query", "custom prompt"),
        ({"source_query": ""}, "source_query", ReflectionDefaults().source_query),
        ({"source_query": "   "}, "source_query", ReflectionDefaults().source_query),
        ({"source_query": 123}, "source_query", ReflectionDefaults().source_query),
        ({"refresh_after_consolidation": False}, "refresh_after_consolidation", False),
        ({"refresh_after_consolidation": 0}, "refresh_after_consolidation", True),
        ({"refresh_after_consolidation": "no"}, "refresh_after_consolidation", True),
    ],
)
def test_load_reflection_defaults_field(raw: dict, field: str, expected: object) -> None:
    result = load_reflection_defaults(raw)
    assert getattr(result, field) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ({"fact_types": ["world"]}, ["world"]),
        ({"fact_types": ["world", "experience"]}, ["world", "experience"]),
        ({"fact_types": ["world", "bogus"]}, ["world"]),
        ({"fact_types": ["bogus"]}, ReflectionDefaults().fact_types),
        ({"fact_types": "world"}, ReflectionDefaults().fact_types),
        ({"fact_types": 123}, ReflectionDefaults().fact_types),
    ],
)
def test_load_reflection_defaults_fact_types(raw: dict, expected: list[str]) -> None:
    result = load_reflection_defaults(raw)
    assert result.fact_types == expected


# --- resolve_reflection ---


def _write_toml(path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _make_snapshot(paths: list[str]) -> Snapshot:
    return Snapshot(
        taken_at=0.0,
        files={
            p: FileEntry(rel_path=p, content_hash="h", sync_hash="h", mtime=0.0, size=0)
            for p in paths
        },
    )


def test_resolve_reflection_missing_file_returns_none(tmp_path) -> None:
    result = resolve_reflection("notes/reflect.rr.toml", tmp_path, None)
    assert result is None


def test_resolve_reflection_valid_toml(tmp_path) -> None:
    _write_toml(tmp_path / "notes/reflect.rr.toml", 'source_query = "summarize"\n')
    snap = _make_snapshot(["notes/a.md"])

    result = resolve_reflection("notes/reflect.rr.toml", tmp_path, snap)

    assert result is not None
    assert result.name == "notes_reflect"
    assert result.source_query == "summarize"
    assert "agy:scope::/notes" in result.tags


def test_resolve_reflection_invalid_mode_falls_back_to_default(tmp_path) -> None:
    _write_toml(tmp_path / "r.rr.toml", 'source_query = "q"\nmode = "invalid"\n')
    snap = _make_snapshot(["doc.md"])

    result = resolve_reflection("r.rr.toml", tmp_path, snap)

    assert result is not None
    assert result.trigger.mode == ReflectionDefaults().mode


def test_resolve_reflection_overrides_propagate_to_trigger(tmp_path) -> None:
    _write_toml(
        tmp_path / "projects/reflect.rr.toml",
        'mode = "delta"\nexclude_mental_models = true\n',
    )
    snap = _make_snapshot(["projects/readme.md"])

    result = resolve_reflection("projects/reflect.rr.toml", tmp_path, snap)

    assert result is not None
    assert result.trigger.mode == "delta"
    assert result.trigger.exclude_mental_models is True


def test_resolve_reflection_trigger_tag_groups(tmp_path) -> None:
    _write_toml(tmp_path / "projects/reflect.rr.toml", "depth = 1\n")
    snap = _make_snapshot(["projects/readme.md", "projects/api/routes.md"])

    result = resolve_reflection("projects/reflect.rr.toml", tmp_path, snap)

    assert result is not None
    # Inclusion group: scope tags the reflection covers
    assert result.trigger.tag_groups is not None
    include_group = result.trigger.tag_groups[0]
    assert include_group["match"] == "any_strict"
    assert "agy:scope::/projects" in include_group["tags"]
    assert "agy:scope::/projects/api" in include_group["tags"]

    # Exclusion group: ancestor scopes (prevents pulling parent-level facts)
    exclude_group = result.trigger.tag_groups[1]
    assert "not" in exclude_group
    assert "agy:scope::/" in exclude_group["not"]["tags"]
    assert "agy:scope::/projects" not in exclude_group["not"]["tags"]


# --- Name derivation ---


@pytest.mark.parametrize(
    "rel_path,expected_name",
    [
        ("overview.rr.toml", "overview"),
        ("projects/overview.rr.toml", "projects_overview"),
        ("projects/backend/backend.rr.toml", "projects_backend"),
        ("projects/backend/api.rr.toml", "projects_backend_api"),
        ("a/b/c/deep.rr.toml", "b_c_deep"),
    ],
)
def test_resolve_reflection_name_derivation(tmp_path, rel_path: str, expected_name: str) -> None:
    _write_toml(tmp_path / rel_path, 'source_query = "q"\n')
    snap = _make_snapshot(["doc.md"])

    result = resolve_reflection(rel_path, tmp_path, snap)

    assert result is not None
    assert result.name == expected_name


# --- Depth scoping ---


def test_resolve_reflection_depth_zero_only_own_scope(tmp_path) -> None:
    _write_toml(tmp_path / "projects/reflect.rr.toml", "depth = 0\n")
    snap = _make_snapshot(["projects/readme.md", "projects/api/routes.md"])

    result = resolve_reflection("projects/reflect.rr.toml", tmp_path, snap)

    assert result is not None
    assert result.tags == ["agy:scope::/projects"]


def test_resolve_reflection_depth_two_includes_nested(tmp_path) -> None:
    _write_toml(tmp_path / "projects/reflect.rr.toml", "depth = 2\n")
    snap = _make_snapshot(
        [
            "projects/readme.md",
            "projects/api/routes.md",
            "projects/api/internal/helpers.md",
            "projects/api/internal/deep/too-far.md",
        ]
    )

    result = resolve_reflection("projects/reflect.rr.toml", tmp_path, snap)

    assert result is not None
    assert "agy:scope::/projects" in result.tags
    assert "agy:scope::/projects/api" in result.tags
    assert "agy:scope::/projects/api/internal" in result.tags
    assert "agy:scope::/projects/api/internal/deep" not in result.tags


def test_resolve_reflection_underscore_dirs_transparent(tmp_path) -> None:
    _write_toml(tmp_path / "projects/reflect.rr.toml", "depth = 1\n")
    snap = _make_snapshot(["projects/readme.md", "projects/_drafts/deep/idea.md"])

    result = resolve_reflection("projects/reflect.rr.toml", tmp_path, snap)

    assert result is not None
    assert "agy:scope::/projects/deep" in result.tags
    assert all("_drafts" not in t for t in result.tags)


def test_resolve_reflection_inside_underscore_dir(tmp_path) -> None:
    _write_toml(tmp_path / "projects/_meta/meta.rr.toml", 'source_query = "q"\ndepth = 1\n')
    snap = _make_snapshot(
        [
            "projects/backend/api.md",
            "projects/frontend/ui.md",
        ]
    )

    result = resolve_reflection("projects/_meta/meta.rr.toml", tmp_path, snap)

    assert result is not None
    assert "agy:scope::/projects" in result.tags
    assert "agy:scope::/projects/backend" in result.tags
    assert "agy:scope::/projects/frontend" in result.tags
