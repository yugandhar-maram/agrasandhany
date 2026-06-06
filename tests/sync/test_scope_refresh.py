"""Tests for scope refresh — re-evaluates reflections when directory structure changes."""

from __future__ import annotations

from pathlib import Path

from agy.sync.actions import DeleteReflectAction, UpsertReflectAction, plan_reflect_actions
from agy.sync.snapshot import Diff, FileEntry, Snapshot
from agy.sync.vault_settings import VaultSettings
from agy.sync.vault_sync import _compute_scope_hash, _detect_scope_refresh

# --- _compute_scope_hash ---


def test_compute_scope_hash_none() -> None:
    assert _compute_scope_hash(None) == ""


def test_compute_scope_hash_deterministic() -> None:
    snap = Snapshot(
        taken_at=0,
        files={
            "projects/a.md": FileEntry("projects/a.md", "h1", "s1", 0, 10),
            "projects/b.md": FileEntry("projects/b.md", "h2", "s2", 0, 10),
            "notes/c.md": FileEntry("notes/c.md", "h3", "s3", 0, 10),
        },
    )
    h1 = _compute_scope_hash(snap)
    h2 = _compute_scope_hash(snap)
    assert h1 == h2
    assert len(h1) == 64  # sha256 hex


def test_compute_scope_hash_changes_with_new_dir() -> None:
    snap1 = Snapshot(
        taken_at=0,
        files={
            "projects/a.md": FileEntry("projects/a.md", "h1", "s1", 0, 10),
        },
    )
    snap2 = Snapshot(
        taken_at=0,
        files={
            "projects/a.md": FileEntry("projects/a.md", "h1", "s1", 0, 10),
            "projects/new-team/b.md": FileEntry("projects/new-team/b.md", "h2", "s2", 0, 10),
        },
    )
    assert _compute_scope_hash(snap1) != _compute_scope_hash(snap2)


def test_compute_scope_hash_stable_when_effective_scope_unchanged() -> None:
    """Hash stable when new files don't introduce a new effective scope."""
    snap1 = Snapshot(
        taken_at=0,
        files={
            "projects/a.md": FileEntry("projects/a.md", "h1", "s1", 0, 10),
        },
    )
    # Same dir — no new scope
    snap2 = Snapshot(
        taken_at=0,
        files={
            "projects/a.md": FileEntry("projects/a.md", "h1", "s1", 0, 10),
            "projects/b.md": FileEntry("projects/b.md", "h2", "s2", 0, 10),
        },
    )
    assert _compute_scope_hash(snap1) == _compute_scope_hash(snap2)

    # Underscore dir — scope-transparent, no new effective scope
    snap3 = Snapshot(
        taken_at=0,
        files={
            "projects/a.md": FileEntry("projects/a.md", "h1", "s1", 0, 10),
            "projects/_scratch/b.md": FileEntry("projects/_scratch/b.md", "h2", "s2", 0, 10),
        },
    )
    assert _compute_scope_hash(snap1) == _compute_scope_hash(snap3)


# --- _detect_scope_refresh ---


def test_detect_no_change(tmp_path: Path) -> None:
    state_dir = tmp_path / "_agy"
    state_dir.mkdir()

    doc_snap = Snapshot(
        taken_at=0,
        files={
            "a/x.md": FileEntry("a/x.md", "h", "s", 0, 5),
        },
    )
    reflect_snap = Snapshot(
        taken_at=0,
        files={
            "a/a.rr.toml": FileEntry("a/a.rr.toml", "h", "s", 0, 5),
        },
    )

    # Write current hash so nothing changed
    (state_dir / "scope_hash").write_text(_compute_scope_hash(doc_snap))

    result = _detect_scope_refresh(tmp_path, doc_snap, reflect_snap)
    assert result is None


def test_detect_scope_change_returns_reflection_paths(tmp_path: Path) -> None:
    state_dir = tmp_path / "_agy"
    state_dir.mkdir()

    old_doc_snap = Snapshot(
        taken_at=0,
        files={
            "a/x.md": FileEntry("a/x.md", "h", "s", 0, 5),
        },
    )
    new_doc_snap = Snapshot(
        taken_at=0,
        files={
            "a/x.md": FileEntry("a/x.md", "h", "s", 0, 5),
            "a/sub/y.md": FileEntry("a/sub/y.md", "h2", "s2", 0, 5),
        },
    )
    reflect_snap = Snapshot(
        taken_at=0,
        files={
            "a/a.rr.toml": FileEntry("a/a.rr.toml", "h", "s", 0, 5),
            "overview.rr.toml": FileEntry("overview.rr.toml", "h", "s", 0, 5),
        },
    )

    # Persist old hash
    (state_dir / "scope_hash").write_text(_compute_scope_hash(old_doc_snap))

    result = _detect_scope_refresh(tmp_path, new_doc_snap, reflect_snap)
    assert result is not None
    assert set(result) == {"a/a.rr.toml", "overview.rr.toml"}


def test_detect_scope_change_no_reflections(tmp_path: Path) -> None:
    state_dir = tmp_path / "_agy"
    state_dir.mkdir()

    doc_snap = Snapshot(
        taken_at=0,
        files={
            "a/sub/y.md": FileEntry("a/sub/y.md", "h", "s", 0, 5),
        },
    )
    # No previous scope hash + no reflect snapshot
    result = _detect_scope_refresh(tmp_path, doc_snap, None)
    assert result is None


# --- plan_reflect_actions with scope_refresh_paths ---


def test_scope_refresh_paths_deduplicated(tmp_path: Path) -> None:
    """Paths already in diff are not duplicated by scope_refresh_paths."""
    (tmp_path / "a.rr.toml").write_text('source_query = "q"')
    (tmp_path / "b.rr.toml").write_text('source_query = "q"')

    diff = Diff(modified=["a.rr.toml"])
    doc_snap = Snapshot(
        taken_at=0,
        files={
            "x.md": FileEntry("x.md", "h", "s", 0, 5),
        },
    )

    actions, _ = plan_reflect_actions(
        diff,
        tmp_path,
        doc_snap,
        VaultSettings(),
        scope_refresh_paths=["a.rr.toml", "b.rr.toml"],
    )

    upsert_paths = [a.rel_path for a in actions if isinstance(a, UpsertReflectAction)]
    assert upsert_paths.count("a.rr.toml") == 1
    assert "b.rr.toml" in upsert_paths


def test_scope_refresh_paths_none_is_noop(tmp_path: Path) -> None:
    """None scope_refresh_paths adds no actions."""
    diff = Diff()
    actions, unresolved = plan_reflect_actions(
        diff, tmp_path, None, VaultSettings(), scope_refresh_paths=None
    )
    assert actions == []
    assert unresolved == []


def test_scope_refresh_skips_deleted_paths(tmp_path: Path) -> None:
    """Deleted reflections in scope_refresh_paths don't cause spurious upsert attempts."""
    (tmp_path / "alive.rr.toml").write_text('source_query = "q"')
    # deleted.rr.toml does NOT exist on disk

    diff = Diff(deleted=["deleted.rr.toml"])
    doc_snap = Snapshot(
        taken_at=0,
        files={"x.md": FileEntry("x.md", "h", "s", 0, 5)},
    )

    actions, unresolved = plan_reflect_actions(
        diff,
        tmp_path,
        doc_snap,
        VaultSettings(),
        scope_refresh_paths=["deleted.rr.toml", "alive.rr.toml"],
    )

    action_paths_by_type = {
        "delete": [a.rel_path for a in actions if isinstance(a, DeleteReflectAction)],
        "upsert": [a.rel_path for a in actions if isinstance(a, UpsertReflectAction)],
    }
    assert "deleted.rr.toml" in action_paths_by_type["delete"]
    assert "deleted.rr.toml" not in action_paths_by_type["upsert"]
    assert "deleted.rr.toml" not in unresolved
    assert "alive.rr.toml" in action_paths_by_type["upsert"]
