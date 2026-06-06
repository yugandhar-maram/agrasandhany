"""Tests for vault_sync — snapshot advancement and deferred path expansion."""

from __future__ import annotations

from agy.sync.actions import (
    DeleteDocAction,
    ExecuteResult,
    RenameDocAction,
    RetainDocAction,
)
from agy.sync.snapshot import FileEntry, Snapshot, compute_diff
from agy.sync.vault_sync import _collect_deferred_paths, _resolve_snapshot


def _entry(path: str, content_hash: str = "h1", sync_hash: str = "s") -> FileEntry:
    return FileEntry(
        rel_path=path, content_hash=content_hash, sync_hash=sync_hash, mtime=0.0, size=0
    )


def _snap(files: dict[str, FileEntry]) -> Snapshot:
    return Snapshot(taken_at=1.0, files=files)


# --- _resolve_snapshot ---


def test_all_succeeded_advances_to_current() -> None:
    current = _snap({"a.md": _entry("a.md", "new"), "b.md": _entry("b.md", "new")})
    result = ExecuteResult(succeeded=["a.md", "b.md"])

    out = _resolve_snapshot(None, current, result)

    assert out.files == current.files


def test_failed_path_rolled_back_to_previous() -> None:
    prev = _snap({"a.md": _entry("a.md", "old")})
    current = _snap({"a.md": _entry("a.md", "new")})
    result = ExecuteResult(failed=["a.md"])

    out = _resolve_snapshot(prev, current, result)

    assert out.files["a.md"].content_hash == "old"


def test_failed_path_not_in_previous_is_dropped() -> None:
    current = _snap({"a.md": _entry("a.md", "new")})
    result = ExecuteResult(failed=["a.md"])

    out = _resolve_snapshot(None, current, result)

    assert "a.md" not in out.files


def test_deferred_path_rolled_back() -> None:
    prev = _snap({"a.md": _entry("a.md", "old")})
    current = _snap({"a.md": _entry("a.md", "new")})
    result = ExecuteResult(deferred=["a.md"])

    out = _resolve_snapshot(prev, current, result)

    assert out.files["a.md"].content_hash == "old"


def test_deleted_file_that_failed_is_reinjected() -> None:
    prev = _snap({"deleted.md": _entry("deleted.md", "old")})
    current = _snap({})
    result = ExecuteResult(failed=["deleted.md"])

    out = _resolve_snapshot(prev, current, result)

    assert "deleted.md" in out.files
    assert out.files["deleted.md"].content_hash == "old"


def test_deferred_deleted_file_reinjected() -> None:
    prev = _snap({"x.md": _entry("x.md", "prev")})
    current = _snap({})
    result = ExecuteResult(deferred=["x.md"])

    out = _resolve_snapshot(prev, current, result)

    assert "x.md" in out.files


def test_no_previous_snapshot() -> None:
    current = _snap({"a.md": _entry("a.md"), "b.md": _entry("b.md")})
    result = ExecuteResult(succeeded=["a.md"], failed=["b.md"])

    out = _resolve_snapshot(None, current, result)

    assert "a.md" in out.files
    assert "b.md" not in out.files


def test_mixed_succeeded_and_unchanged() -> None:
    prev = _snap({"a.md": _entry("a.md", "old"), "b.md": _entry("b.md", "old")})
    current = _snap({"a.md": _entry("a.md", "new"), "b.md": _entry("b.md", "old")})
    result = ExecuteResult(succeeded=["a.md"])

    out = _resolve_snapshot(prev, current, result)

    assert out.files["a.md"].content_hash == "new"
    assert out.files["b.md"].content_hash == "old"
    assert out.taken_at == current.taken_at


def test_mixed_succeeded_failed_deferred() -> None:
    prev = _snap(
        {
            "ok.md": _entry("ok.md", "old"),
            "fail.md": _entry("fail.md", "old"),
            "defer.md": _entry("defer.md", "old"),
        }
    )
    current = _snap(
        {
            "ok.md": _entry("ok.md", "new"),
            "fail.md": _entry("fail.md", "new"),
            "defer.md": _entry("defer.md", "new"),
        }
    )
    result = ExecuteResult(succeeded=["ok.md"], failed=["fail.md"], deferred=["defer.md"])

    out = _resolve_snapshot(prev, current, result)

    assert out.files["ok.md"].content_hash == "new"
    assert out.files["fail.md"].content_hash == "old"
    assert out.files["defer.md"].content_hash == "old"


# --- Failed action retries next cycle ---


def test_failed_path_appears_in_next_diff() -> None:
    """A failed action rolls back snapshot → next compute_diff sees it as modified → retry."""

    prev = _snap({"r.rr.toml": _entry("r.rr.toml", "old", sync_hash="s_old")})
    current = _snap({"r.rr.toml": _entry("r.rr.toml", "new", sync_hash="s_new")})
    result = ExecuteResult(failed=["r.rr.toml"])

    rolled_back = _resolve_snapshot(prev, current, result)
    assert rolled_back.files["r.rr.toml"].sync_hash == "s_old"

    next_diff = compute_diff(rolled_back, current)
    assert "r.rr.toml" in next_diff.modified


def test_batch_limit_with_failure_converges() -> None:
    """Limited batch + failure: both deferred and failed paths rediscovered next cycle."""

    prev = _snap(
        {
            "a.md": _entry("a.md", "old_a", sync_hash="s1"),
            "b.md": _entry("b.md", "old_b", sync_hash="s2"),
            "c.md": _entry("c.md", "old_c", sync_hash="s3"),
        }
    )
    current = _snap(
        {
            "a.md": _entry("a.md", "new_a", sync_hash="s4"),
            "b.md": _entry("b.md", "new_b", sync_hash="s5"),
            "c.md": _entry("c.md", "new_c", sync_hash="s6"),
        }
    )
    # a.md succeeded, b.md failed, c.md deferred (batch limit)
    result = ExecuteResult(succeeded=["a.md"], failed=["b.md"], deferred=["c.md"])

    snapshot_after = _resolve_snapshot(prev, current, result)

    assert snapshot_after.files["a.md"].sync_hash == "s4"
    assert snapshot_after.files["b.md"].sync_hash == "s2"
    assert snapshot_after.files["c.md"].sync_hash == "s3"

    # Next cycle rediscovers both b.md and c.md
    next_diff = compute_diff(snapshot_after, current)
    assert "b.md" in next_diff.modified
    assert "c.md" in next_diff.modified
    assert "a.md" not in next_diff.modified


# --- _collect_deferred_paths ---


def test_collect_deferred_non_rename() -> None:
    result = ExecuteResult()
    _collect_deferred_paths(result, [DeleteDocAction(rel_path="a.md")])
    assert result.deferred == ["a.md"]


def test_collect_deferred_rename_expands_both_paths() -> None:
    result = ExecuteResult()
    _collect_deferred_paths(
        result, [RenameDocAction(old_path="old.md", rel_path="new.md", tags=["t"])]
    )
    assert result.deferred == ["new.md", "old.md"]


def test_collect_deferred_mixed_batch() -> None:
    result = ExecuteResult()
    actions = [
        DeleteDocAction(rel_path="del.md"),
        RenameDocAction(old_path="a.md", rel_path="b.md", tags=["t"]),
        RetainDocAction(rel_path="add.md", content="x", tags=["t"]),
    ]
    _collect_deferred_paths(result, actions)
    assert len(result.deferred) == 4
    assert "del.md" in result.deferred
    assert "a.md" in result.deferred
    assert "b.md" in result.deferred
    assert "add.md" in result.deferred
