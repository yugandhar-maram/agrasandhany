"""Service lifecycle: hindsight, dashboard, app daemon."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from hindsight_embed import DaemonEmbedManager
from hindsight_embed.profile_manager import ProfileManager

from agy.daemon.pid_manager import PidManager
from agy.environment import Environment

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    is_running: bool
    logs: str
    url: str | None = None
    details: dict[str, str] = field(default_factory=dict)


class Service(Protocol):
    name: str
    critical: bool

    def start(self, env: Environment) -> None: ...
    def stop(self, env: Environment) -> None: ...
    def status(self, env: Environment) -> ServiceStatus: ...


class SubprocessService(ABC):
    """Base for services that manage a background subprocess via PID file."""

    name: str
    critical: bool
    pid_file: str
    log_prefix: str

    @abstractmethod
    def command(self, env: Environment) -> list[str]: ...

    def _pid_mgr(self, env: Environment) -> PidManager:
        return PidManager(env.pids_dir / self.pid_file)

    def _log_pattern(self, env: Environment) -> str:
        return str(env.logs_dir / f"{self.log_prefix}.*")

    def start(self, env: Environment) -> None:
        mgr = self._pid_mgr(env)
        if mgr.is_running():
            return

        env.logs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        cmd = self.command(env)
        log.debug("Spawning %s: %s, logs=%s", self.name, cmd, self._log_pattern(env))

        with (
            open(env.logs_dir / f"{self.log_prefix}.{ts}.stdout", "a") as stdout,
            open(env.logs_dir / f"{self.log_prefix}.{ts}.stderr", "a") as stderr,
        ):
            proc = subprocess.Popen(cmd, start_new_session=True, stdout=stdout, stderr=stderr)

        mgr.write(proc.pid)

    def stop(self, env: Environment) -> None:
        mgr = self._pid_mgr(env)
        if not mgr.read():
            return
        mgr.stop()

    def status(self, env: Environment) -> ServiceStatus:
        return ServiceStatus(
            is_running=self._pid_mgr(env).is_running(),
            logs=self._log_pattern(env),
        )


class HindsightService:
    name = "Hindsight"
    critical = True

    def _remove_api_port_from_env(self) -> str | None:
        """Remove HINDSIGHT_API_PORT from os.environ before spawn.

        Port is delivered via --port CLI arg; co-presence in env triggers
        a fallback to port 8888.
        See https://github.com/vectorize-io/hindsight/issues/1786
        """
        return os.environ.pop("HINDSIGHT_API_PORT", None)

    def start(self, env: Environment) -> None:
        port_env = self._remove_api_port_from_env()
        profile = env.hindsight_profile
        pm = ProfileManager()
        log.debug("Pinning profile %s to port %d", profile, env.api_port)
        pm.create_profile(profile, env.api_port, {})
        mgr = DaemonEmbedManager()
        log.debug("Calling ensure_running for profile %s", profile)
        if not mgr.ensure_running({}, profile):
            raise RuntimeError("Failed to start hindsight daemon")
        if port_env is not None:
            os.environ["HINDSIGHT_API_PORT"] = port_env

    def stop(self, env: Environment) -> None:
        mgr = DaemonEmbedManager()
        if mgr.is_running(env.hindsight_profile):
            mgr.stop(env.hindsight_profile)

    def status(self, env: Environment) -> ServiceStatus:
        return ServiceStatus(
            is_running=DaemonEmbedManager().is_running(env.hindsight_profile),
            url=env.api_url,
            logs=str(Path.home() / ".hindsight/profiles" / f"{env.hindsight_profile}.log"),
            details={
                "profile": env.hindsight_profile,
            },
        )


class HindsightDashboardService(SubprocessService):
    name = "Hindsight Dashboard"
    critical = False
    pid_file = "hindsight-dashboard.pid"
    log_prefix = "hindsight-dashboard"

    # Known limitation: we track npx's PID, but npx may spawn a child (Node server)
    # and exit. If that happens, is_running() returns false while the child runs orphaned.
    # Works in practice because npx stays alive as parent for this package.
    # Proper fix: check process group membership via os.killpg(pgid, 0).

    def start(self, env: Environment) -> None:
        if not shutil.which("npx"):
            log.warning("npx not found, skipping dashboard")
            return
        super().start(env)

    def command(self, env: Environment) -> list[str]:
        return [
            "npx",
            "--yes",
            "@vectorize-io/hindsight-control-plane@0.6.2",
            "--api-url",
            env.api_url,
            "--hostname",
            env.api_host,
            "--port",
            str(env.dashboard_port),
        ]

    def status(self, env: Environment) -> ServiceStatus:
        return ServiceStatus(
            is_running=self._pid_mgr(env).is_running(),
            logs=self._log_pattern(env),
            url=f"http://127.0.0.1:{env.dashboard_port}",
        )


class AppDaemonService(SubprocessService):
    name = "App Daemon"
    critical = True
    pid_file = "app-daemon.pid"
    log_prefix = "app-daemon"

    def command(self, env: Environment) -> list[str]:
        return [sys.executable, "-m", "agy.daemon"]


SERVICE_CHAIN: tuple[Service, ...] = (
    HindsightService(),
    HindsightDashboardService(),
    AppDaemonService(),
)
