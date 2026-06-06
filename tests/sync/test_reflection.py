"""Tests for reflection_config — name derivation and scope tag computation."""

from __future__ import annotations

import pytest

from agy.sync.reflection_config import _depth_scope_tags, _name_from_path
from agy.sync.snapshot import FileEntry, Snapshot

# --- _name_from_path ---


@pytest.mark.parametrize(
    "rel_path,expected",
    [
        ("overview.rr.toml", "overview"),
        ("projects/overview.rr.toml", "projects_overview"),
        ("projects/backend/backend.rr.toml", "projects_backend"),
        ("a/b/c/deep.rr.toml", "b_c_deep"),
        ("My Projects/Task A/task_a.rr.toml", "my_projects_task_a"),
        ("_drafts/projects/summary.rr.toml", "projects_summary"),
    ],
)
def test_name_from_path(rel_path: str, expected: str) -> None:
    assert _name_from_path(rel_path) == expected


# --- _depth_scope_tags ---


def _make_snapshot(paths: list[str]) -> Snapshot:
    """Build a snapshot from a list of file paths."""
    return Snapshot(
        taken_at=0.0,
        files={
            p: FileEntry(rel_path=p, content_hash="h", sync_hash="h", mtime=0.0, size=0)
            for p in paths
        },
    )


def test_depth_zero_returns_leaf_only() -> None:
    snap = _make_snapshot(["projects/a.md", "projects/sub/b.md"])
    tags = _depth_scope_tags("projects/reflect.rr.toml", 0, snap)
    assert len(tags) == 1
    assert tags[0] == "agy:scope::/projects"


def test_depth_none_snapshot_returns_leaf_only() -> None:
    tags = _depth_scope_tags("projects/reflect.rr.toml", 2, None)
    assert len(tags) == 1
    assert tags[0] == "agy:scope::/projects"


def test_depth_one_includes_immediate_children() -> None:
    snap = _make_snapshot(
        [
            "projects/a.md",
            "projects/backend/b.md",
            "projects/backend/deep/c.md",
        ]
    )
    tags = _depth_scope_tags("projects/reflect.rr.toml", 1, snap)
    assert "agy:scope::/projects" in tags
    assert "agy:scope::/projects/backend" in tags
    assert "agy:scope::/projects/backend/deep" not in tags


def test_depth_unlimited_includes_all() -> None:
    snap = _make_snapshot(
        [
            "projects/a.md",
            "projects/sub/b.md",
            "projects/sub/deep/c.md",
        ]
    )
    tags = _depth_scope_tags("projects/reflect.rr.toml", -1, snap)
    assert "agy:scope::/projects" in tags
    assert "agy:scope::/projects/sub" in tags
    assert "agy:scope::/projects/sub/deep" in tags


def test_depth_root_level_reflection() -> None:
    """Root-level reflection (parent='.') includes all dirs."""
    snap = _make_snapshot(
        [
            "notes.md",
            "projects/a.md",
            "projects/sub/b.md",
        ]
    )
    tags = _depth_scope_tags("overview.rr.toml", -1, snap)
    assert "agy:scope::/" in tags
    assert "agy:scope::/projects" in tags
    assert "agy:scope::/projects/sub" in tags


def test_depth_excludes_sibling_dirs() -> None:
    snap = _make_snapshot(
        [
            "projects/a.md",
            "other/b.md",
        ]
    )
    tags = _depth_scope_tags("projects/reflect.rr.toml", -1, snap)
    assert "agy:scope::/other" not in tags


def test_depth_underscore_dir_transparent_for_depth_counting() -> None:
    """Underscore dirs don't count toward depth — content behind them is scope-closer."""
    snap = _make_snapshot(
        [
            "projects/a.md",
            "projects/_scratch/deep/b.md",
        ]
    )
    # depth=1: _scratch is invisible, so deep is 1 level from projects
    tags = _depth_scope_tags("projects/reflect.rr.toml", 1, snap)
    assert "agy:scope::/projects" in tags
    assert "agy:scope::/projects/deep" in tags


def test_depth_reflection_inside_underscore_dir_sees_siblings() -> None:
    """A reflection inside an underscore dir sees sibling dirs at the same effective scope."""
    snap = _make_snapshot(
        [
            "projects/backend/api.md",
            "projects/frontend/ui.md",
            "projects/_scratch/draft.md",
        ]
    )
    # Reflection lives in _scratch, but its effective scope is projects/
    tags = _depth_scope_tags("projects/_scratch/reflect.rr.toml", 1, snap)
    assert "agy:scope::/projects" in tags
    assert "agy:scope::/projects/backend" in tags
    assert "agy:scope::/projects/frontend" in tags
