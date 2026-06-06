"""Tests for sync/lock.py — flock-based sync lock."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from agy.sync._state import sync_lock


def test_lock_released_after_context(tmp_path: Path) -> None:
    with sync_lock(tmp_path):
        pass
    with sync_lock(tmp_path) as acquired:
        assert acquired is True


def test_cross_process_exclusion(tmp_path: Path) -> None:
    """A second process cannot acquire the lock while the first holds it."""
    (tmp_path / "_agy").mkdir()
    script = f"""
import fcntl
from pathlib import Path
lock_path = Path("{tmp_path}") / "_agy" / "sync.lock"
fd = lock_path.open("w")
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    print("acquired")
except OSError:
    print("blocked")
fd.close()
"""
    with sync_lock(tmp_path) as acquired:
        assert acquired
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
        )
        assert result.stdout.strip() == "blocked"


def test_nonblocking_yields_false_cross_process(tmp_path: Path) -> None:
    """Non-blocking sync_lock yields False when another process holds the lock."""
    src_dir = str(Path(__file__).parents[2] / "src")
    script = f"""
import sys
sys.path.insert(0, "{src_dir}")
from pathlib import Path
from agy.sync._state import sync_lock
with sync_lock(Path("{tmp_path}"), blocking=False) as acquired:
    print(acquired)
"""
    with sync_lock(tmp_path):
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
        )
        assert result.stdout.strip() == "False"


def test_lock_released_on_exception(tmp_path: Path) -> None:
    """Lock releases even if caller raises inside the context."""
    with pytest.raises(RuntimeError):
        with sync_lock(tmp_path):
            raise RuntimeError("boom")
    with sync_lock(tmp_path) as acquired:
        assert acquired is True


def test_yields_false_when_lock_dir_unwritable(tmp_path: Path) -> None:
    """Yields False (no raise) if lock file cannot be opened."""
    agy_dir = tmp_path / "_agy"
    agy_dir.mkdir()
    agy_dir.chmod(0o444)
    try:
        with sync_lock(tmp_path, blocking=False) as acquired:
            assert acquired is False
    finally:
        agy_dir.chmod(0o755)


def test_creates_agy_dir_on_acquire(tmp_path: Path) -> None:
    lock_dir = tmp_path / "_agy"
    assert not lock_dir.exists()
    with sync_lock(tmp_path):
        pass
    assert lock_dir.exists()
