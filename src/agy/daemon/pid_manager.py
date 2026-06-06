"""PID file management for background processes.

Stores PID + process create_time in a JSON file. On read, validates that the
stored PID still refers to the same process (not a recycled PID) by comparing
create_time. This prevents stale PID files from pointing at unrelated processes
after a crash.

Stop logic targets the process group when the PID is a group leader, so child
processes spawned by the daemon are also terminated.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import dacite
import psutil

log = logging.getLogger(__name__)


@dataclass
class PidInfo:
    pid: int
    create_time: float


class PidManager:
    """Manages a PID file with create_time verification."""

    def __init__(self, pid_path: Path) -> None:
        self.pid_path = pid_path

    def read(self) -> int | None:
        if not self.pid_path.exists():
            log.debug("No PID file: %s", self.pid_path)
            return None
        try:
            saved = dacite.from_dict(PidInfo, json.loads(self.pid_path.read_text()))
            proc = psutil.Process(saved.pid)
            # PIDs get recycled by the OS — create_time proves it's the same process
            if proc.create_time() == saved.create_time:
                log.debug("Read PID %d from %s", saved.pid, self.pid_path)
                return saved.pid
            log.debug("PID %d exists but create_time mismatch (recycled)", saved.pid)
        except (dacite.DaciteError, ValueError, psutil.NoSuchProcess, psutil.AccessDenied):
            log.debug("Stale or corrupt PID file: %s", self.pid_path, exc_info=True)
        self.pid_path.unlink(missing_ok=True)
        return None

    def write(self, pid: int) -> None:
        self.pid_path.parent.mkdir(parents=True, exist_ok=True)
        info = PidInfo(pid=pid, create_time=psutil.Process(pid).create_time())
        self.pid_path.write_text(json.dumps(asdict(info)) + "\n")
        self.pid_path.chmod(0o600)
        log.debug("Wrote PID %d to %s", pid, self.pid_path)

    def clear(self) -> None:
        if self.pid_path.exists():
            self.pid_path.unlink()
            log.debug("Cleared PID file: %s", self.pid_path)

    def is_running(self) -> bool:
        return self.read() is not None

    def _force_kill(self, target: int, pid: int) -> None:
        """SIGKILL with fallback — group kill can fail on macOS."""
        try:
            os.kill(target, signal.SIGKILL)
            log.debug("SIGKILL sent to %d", target)
        except PermissionError:
            log.debug("Group SIGKILL failed, falling back to PID %d", pid, exc_info=True)
            try:
                os.kill(pid, signal.SIGKILL)
                log.debug("SIGKILL sent to PID %d", pid)
            except ProcessLookupError:
                log.debug("Process %d already gone", pid, exc_info=True)
            except PermissionError:
                log.exception("Cannot kill process %d — permission denied", pid)
        except ProcessLookupError:
            log.debug("Process %d already gone before SIGKILL", pid, exc_info=True)

    def stop(self, *, sigkill_after: float = 5.0) -> None:
        """Send SIGTERM, wait, escalate to SIGKILL if needed."""
        pid = self.read()
        if pid is None:
            return

        try:
            pgid = os.getpgid(pid)
            # Negative PID signals the entire process group (kills children too).
            # Only do this if our process IS the group leader to avoid killing unrelated groups.
            target = -pgid if pgid == pid else pid
        except ProcessLookupError:
            self.clear()
            return

        log.debug("Sending SIGTERM to %d", target)
        try:
            os.kill(target, signal.SIGTERM)
        except ProcessLookupError:
            log.debug("Process %d exited before SIGTERM", pid)
            self.clear()
            return

        deadline = time.time() + sigkill_after
        while time.time() < deadline:
            try:
                os.kill(pid, 0)  # probe — raises if process is gone
                time.sleep(0.5)
            except ProcessLookupError:
                log.debug("Process %d exited after SIGTERM", pid)
                break
        else:
            log.warning("Process %d did not exit, sending SIGKILL", pid)
            self._force_kill(target, pid)

        self.clear()
