"""Tests for sync/snapshot.py — walk filtering, hash behavior, and diff logic."""

from __future__ import annotations

from pathlib import Path

import pytest

from agy.sync.snapshot import FileEntry, Snapshot, compute_diff, walk

# --- Walk ---


@pytest.mark.parametrize(
    "excluded_path",
    [
        ".hidden/secret.md",
        "project/.hidden/secret.md",
        "a/b/.obsidian/plugins/note.md",
        ".secret.md",
        "projects/.draft.md",
        "_private.md",
        "_agy/state.json",
        "projects/overview.rr.md",
    ],
)
def test_walk_excludes(tmp_path: Path, excluded_path: str) -> None:
    excluded = tmp_path / excluded_path
    excluded.parent.mkdir(parents=True, exist_ok=True)
    excluded.write_text("x")
    (tmp_path / "visible.md").write_text("y")

    snap = walk(tmp_path, [".md", ".json"])
    assert excluded_path not in snap.files
    assert "visible.md" in snap.files


@pytest.mark.parametrize(
    "included_path",
    [
        "projects/_agy/notes.md",
        "deep/nested/_agy/file.md",
    ],
)
def test_walk_includes_nested_agy(tmp_path: Path, included_path: str) -> None:
    (tmp_path / included_path).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / included_path).write_text("x")

    snap = walk(tmp_path, [".md"])
    assert included_path in snap.files


def test_walk_mtime_fast_path(tmp_path: Path) -> None:
    (tmp_path / "file.md").write_text("content")
    first = walk(tmp_path, [".md"])

    second = walk(tmp_path, [".md"], previous=first)
    assert second.files["file.md"].content_hash == first.files["file.md"].content_hash


def test_walk_detects_modification(tmp_path: Path) -> None:
    f = tmp_path / "file.md"
    f.write_text("original")
    first = walk(tmp_path, [".md"])

    f.write_text("modified")
    second = walk(tmp_path, [".md"], previous=first)
    assert second.files["file.md"].content_hash != first.files["file.md"].content_hash


# --- Diff ---


def _snap(files: dict[str, str]) -> Snapshot:
    """Build snapshot from {path: hash}. Uses same value for content_hash and sync_hash."""
    return Snapshot(
        taken_at=0.0,
        files={
            p: FileEntry(rel_path=p, content_hash=h, sync_hash=h, mtime=0.0, size=0)
            for p, h in files.items()
        },
    )


def test_diff_first_run_all_added() -> None:
    diff = compute_diff(None, _snap({"a.md": "h1", "b.md": "h2"}))
    assert sorted(diff.added) == ["a.md", "b.md"]
    assert diff.is_empty is False


def test_diff_no_changes() -> None:
    snap = _snap({"a.md": "h1"})
    assert compute_diff(snap, snap).is_empty


def test_diff_modified() -> None:
    diff = compute_diff(_snap({"a.md": "h1"}), _snap({"a.md": "h2"}))
    assert diff.modified == ["a.md"]


def test_diff_deleted() -> None:
    diff = compute_diff(_snap({"a.md": "h1"}), _snap({}))
    assert diff.deleted == ["a.md"]


def test_diff_rename_detected() -> None:
    diff = compute_diff(_snap({"old.md": "same"}), _snap({"new.md": "same"}))
    assert diff.renamed == [("old.md", "new.md")]
    assert diff.added == []
    assert diff.deleted == []


def test_diff_ambiguous_rename_skipped() -> None:
    diff = compute_diff(
        _snap({"a.md": "same", "b.md": "same"}),
        _snap({"c.md": "same"}),
    )
    assert diff.renamed == []
    assert diff.deleted == ["a.md", "b.md"]
    assert diff.added == ["c.md"]


def test_diff_rename_plus_modify_is_delete_add() -> None:
    diff = compute_diff(
        _snap({"old.md": "h1"}),
        _snap({"new.md": "h2"}),
    )
    assert diff.renamed == []
    assert diff.deleted == ["old.md"]
    assert diff.added == ["new.md"]


def test_diff_ambiguous_rename_one_deleted_many_added() -> None:
    """1 deleted + N added with same hash: no rename, treated as delete + adds."""
    diff = compute_diff(
        _snap({"a.md": "same"}),
        _snap({"b.md": "same", "c.md": "same"}),
    )
    assert diff.renamed == []
    assert diff.deleted == ["a.md"]
    assert sorted(diff.added) == ["b.md", "c.md"]


def test_diff_patched_on_version_bump() -> None:
    """When content_hash is same but sync_hash differs, classified as patched."""
    entry = FileEntry(rel_path="a.md", content_hash="ch1", sync_hash="sh_old", mtime=0.0, size=0)
    prev = Snapshot(taken_at=0.0, files={"a.md": entry})
    entry_new = FileEntry(
        rel_path="a.md", content_hash="ch1", sync_hash="sh_new", mtime=0.0, size=0
    )
    curr = Snapshot(taken_at=0.0, files={"a.md": entry_new})
    diff = compute_diff(prev, curr)
    assert diff.patched == ["a.md"]
    assert diff.modified == []


def test_walk_skips_file_when_stat_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Files that become inaccessible between glob and stat are silently skipped."""
    (tmp_path / "good.md").write_text("ok")
    bad = tmp_path / "bad.md"
    bad.write_text("will vanish")

    original_stat = Path.stat
    call_count: dict[str, int] = {}

    def stat_raises(self: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if self == bad:
            call_count["bad"] = call_count.get("bad", 0) + 1
            if call_count["bad"] > 1:
                raise OSError("gone")
        return original_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat_raises)
    snap = walk(tmp_path, [".md"])
    assert "good.md" in snap.files
    assert "bad.md" not in snap.files
