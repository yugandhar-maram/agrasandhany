"""Tests for cleanup_job — log rotation by file age."""

import os
import time
from pathlib import Path

from agy.daemon.cleanup_job import cleanup_logs
from agy.environment import Environment


def test_removes_old_logs(tmp_path):
    env = Environment.resolve(root=str(tmp_path))
    env.logs_dir.mkdir(parents=True)

    old_file = env.logs_dir / "scheduler.2025-05-01.log"
    old_file.write_text("old")
    # Backdate mtime to 10 days ago
    old_mtime = time.time() - (10 * 86400)
    os.utime(old_file, (old_mtime, old_mtime))

    recent_file = env.logs_dir / "scheduler.2025-05-25.log"
    recent_file.write_text("recent")

    cleanup_logs(env)

    assert not old_file.exists()
    assert recent_file.exists()


def test_no_op_when_logs_dir_missing(tmp_path):
    env = Environment.resolve(root=str(tmp_path))
    # logs_dir doesn't exist — should not raise
    cleanup_logs(env)


def test_skips_directories(tmp_path):
    env = Environment.resolve(root=str(tmp_path))
    env.logs_dir.mkdir(parents=True)

    subdir = env.logs_dir / "subdir"
    subdir.mkdir()

    cleanup_logs(env)

    assert subdir.exists()


def test_unremovable_file_does_not_block_others(tmp_path, monkeypatch):
    """One file with bad permissions doesn't prevent cleaning the rest."""
    env = Environment.resolve(root=str(tmp_path))
    env.logs_dir.mkdir(parents=True)

    old_mtime = time.time() - (10 * 86400)

    bad = env.logs_dir / "bad.log"
    bad.write_text("protected")
    os.utime(bad, (old_mtime, old_mtime))

    good = env.logs_dir / "good.log"
    good.write_text("removable")
    os.utime(good, (old_mtime, old_mtime))

    original_unlink = Path.unlink

    def unlink_raises(self, *args, **kwargs):
        if self == bad:
            raise PermissionError("simulated")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink_raises)

    cleanup_logs(env)
    assert not good.exists()
    assert bad.exists()
