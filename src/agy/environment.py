"""Environment resolution for runtime configuration."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class _Defaults:
    AGY_ROOT: str = "~/.agy"
    AGY_LOG_LEVEL: str = "INFO"
    HINDSIGHT_PROFILE: str = "agrasandhany"
    HINDSIGHT_API_HOST: str = "127.0.0.1"
    HINDSIGHT_API_PORT: str = "9443"
    HINDSIGHT_DASHBOARD_PORT: str = "9090"


_ENV_DEFAULTS = _Defaults()

ENV_FILE_VAR = "AGY_ENV_FILE"


@dataclass(frozen=True, slots=True)
class Environment:
    """Immutable runtime environment. Created once at entry point, passed explicitly."""

    root: Path
    log_level: int
    hindsight_profile: str
    api_host: str
    api_port: int
    dashboard_port: int

    @staticmethod
    def resolve(*, root: str | None = None, log_level: str | None = None) -> Environment:
        """Resolve environment configuration."""
        return _resolve(root=root, log_level=log_level)

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def pids_dir(self) -> Path:
        return self.root / "pid"

    @property
    def bin_dir(self) -> Path:
        return self.root / "bin"

    @property
    def vaults_dir(self) -> Path:
        return self.root / "vaults"

    @property
    def api_url(self) -> str:
        return f"http://{self.api_host}:{self.api_port}"


def load_env_file() -> None:
    """Load AGY_ENV_FILE into the process environment if set."""
    env_file = os.getenv(ENV_FILE_VAR)
    if not env_file:
        return
    path = Path(env_file).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"{ENV_FILE_VAR}={env_file} — unable to read file")
    load_dotenv(path)


# --- Internal helpers ---


def _resolve(*, root: str | None, log_level: str | None) -> Environment:
    root_str = root or os.getenv("AGY_ROOT", _ENV_DEFAULTS.AGY_ROOT)
    resolved_root = Path(root_str).expanduser().resolve()

    raw_level = (log_level or os.getenv("AGY_LOG_LEVEL", _ENV_DEFAULTS.AGY_LOG_LEVEL)).upper()
    resolved_log_level = logging.getLevelNamesMapping().get(raw_level, logging.INFO)

    profile = os.getenv("HINDSIGHT_PROFILE", _ENV_DEFAULTS.HINDSIGHT_PROFILE)
    api_host = os.getenv("HINDSIGHT_API_HOST", _ENV_DEFAULTS.HINDSIGHT_API_HOST)
    api_port = int(os.getenv("HINDSIGHT_API_PORT", _ENV_DEFAULTS.HINDSIGHT_API_PORT))
    dashboard_port = int(
        os.getenv("HINDSIGHT_DASHBOARD_PORT", _ENV_DEFAULTS.HINDSIGHT_DASHBOARD_PORT)
    )
    return Environment(
        root=resolved_root,
        log_level=resolved_log_level,
        hindsight_profile=profile,
        api_host=api_host,
        api_port=api_port,
        dashboard_port=dashboard_port,
    )
