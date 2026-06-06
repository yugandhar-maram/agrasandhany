"""Vault registry — directory-based at $AGY_ROOT/vaults/."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from agy.environment import Environment
from agy.sync._state import load_json, save_json

log = logging.getLogger(__name__)

_NAME_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
_MAX_NAME_LEN = 16


@dataclass(frozen=True, slots=True)
class VaultConfig:
    name: str
    path: Path
    paused: bool = False


class VaultRegistry:
    """Manages vault registrations at $AGY_ROOT/vaults/<name>.json."""

    def __init__(self, vaults_dir: Path) -> None:
        self._dir = vaults_dir

    @classmethod
    def from_env(cls, env: Environment) -> VaultRegistry:
        return cls(env.vaults_dir)

    def load(self) -> list[VaultConfig]:
        """Load all registered vaults."""
        if not self._dir.exists():
            return []
        files = sorted(self._dir.glob("*.json"))
        vaults = []
        for f in files:
            v = load_json(f, VaultConfig)
            if v:
                vaults.append(v)
        log.debug("load found %d vault files, %d valid", len(files), len(vaults))
        return vaults

    def load_active(self) -> list[VaultConfig]:
        """Load registered vaults that are not paused."""
        return [v for v in self.load() if not v.paused]

    def find(self, name: str) -> VaultConfig | None:
        """Look up a vault by name."""
        return load_json(self._vault_path(name), VaultConfig)

    def validate(self, name: str, path: Path) -> None:
        """Validate name and path. Raises ValueError if invalid or already registered."""
        self._validate_name(name)
        if not path.is_dir():
            raise ValueError(f"Path '{path}' does not exist or is not a directory")
        if self.find(name):
            raise ValueError(f"Vault name '{name}' already registered")
        abs_path = path.resolve()
        for v in self.load():
            if v.path == abs_path:
                raise ValueError(f"Path '{abs_path}' already registered as vault '{v.name}'")

    def register(self, name: str, path: Path) -> VaultConfig:
        """Register a new vault. Raises ValueError on invalid name, duplicate, or path."""
        self.validate(name, path)
        vault = VaultConfig(name=name, path=path.resolve())
        save_json(self._vault_path(name), vault)
        log.info("Registered vault '%s' at %s", name, vault.path)
        return vault

    def unregister(self, name: str) -> None:
        """Remove a vault from the registry. Raises ValueError if not found."""
        path = self._vault_path(name)
        if not path.exists():
            raise ValueError(f"Vault '{name}' not found")
        path.unlink()
        log.info("Unregistered vault '%s'", name)

    def pause(self, name: str) -> None:
        """Pause sync for a vault."""
        self._set_paused(name, True)

    def resume(self, name: str) -> None:
        """Resume sync for a vault."""
        self._set_paused(name, False)

    def _set_paused(self, name: str, paused: bool) -> None:
        vault = self.find(name)
        if not vault:
            raise ValueError(f"Vault '{name}' not found")
        updated = VaultConfig(name=vault.name, path=vault.path, paused=paused)
        save_json(self._vault_path(name), updated)
        log.info("%s vault '%s'", "Paused" if paused else "Resumed", name)

    def _vault_path(self, name: str) -> Path:
        return self._dir / f"{name}.json"

    @staticmethod
    def _validate_name(name: str) -> None:
        if not name:
            raise ValueError("Vault name cannot be empty")
        if len(name) > _MAX_NAME_LEN:
            raise ValueError(f"Vault name too long (max {_MAX_NAME_LEN} chars)")
        if not _NAME_PATTERN.match(name):
            raise ValueError(
                f"Invalid vault name '{name}': must be lowercase alphanumeric with hyphens"
            )
