"""Tests for PidManager — real process lifecycle contracts."""

import os
import signal
import subprocess
import sys
import time

from agy.daemon.pid_manager import PidManager


def test_write_read_roundtrip(tmp_path):
    mgr = PidManager(tmp_path / "test.pid")
    mgr.write(os.getpid())
    assert mgr.read() == os.getpid()


def test_read_returns_none_for_dead_process(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pid_path = tmp_path / "test.pid"
    mgr = PidManager(pid_path)
    mgr.write(proc.pid)

    proc.terminate()
    proc.wait()

    assert mgr.read() is None


def test_stop_terminates_process(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

    mgr = PidManager(tmp_path / "test.pid")
    mgr.write(proc.pid)
    mgr.stop()

    proc.wait(timeout=5)
    assert not mgr.pid_path.exists()


def test_read_returns_none_when_parent_dies_but_child_lives(tmp_path):
    """Simulates npx scenario: parent spawns child then exits. PID file tracks parent."""
    parent = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess, sys; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "sys.exit(0)",
        ],
    )
    mgr = PidManager(tmp_path / "test.pid")
    mgr.write(parent.pid)

    parent.wait(timeout=5)
    time.sleep(0.1)

    assert mgr.read() is None

    # Clean up orphaned child (best-effort)
    try:
        os.killpg(os.getpgid(parent.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
