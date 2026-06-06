"""Shared vault resolution helpers for CLI commands."""

from __future__ import annotations

import typer

from agy.cli.style import dim, error
from agy.environment import Environment
from agy.sync.vault_registry import VaultConfig, VaultRegistry


def resolve_vault(name: str | None, registry: VaultRegistry) -> VaultConfig:
    """Resolve a single vault by name, or auto-select if only one exists."""
    if not name:
        return _auto_select_vault(registry)
    vault = registry.find(name)
    if not vault:
        typer.echo(error(f"Vault '{name}' not found"))
        raise typer.Exit(1)
    return vault


def resolve_vaults(env: Environment, name: str | None) -> list[VaultConfig]:
    """Resolve vault(s) — single if named, all if empty."""
    registry = VaultRegistry.from_env(env)
    if name:
        return [resolve_vault(name, registry)]

    vaults = registry.load()
    if not vaults:
        typer.echo(dim("No vaults registered. Use 'agy vault add <path>' first."))
        raise typer.Exit(1)
    return vaults


def _auto_select_vault(registry: VaultRegistry) -> VaultConfig:
    """Auto-select the vault when only one is registered, or exit."""
    vaults = registry.load()
    if len(vaults) == 1:
        return vaults[0]
    if not vaults:
        typer.echo(dim("No vaults registered. Use 'agy vault add <path>' first."))
    else:
        typer.echo(error("Multiple vaults registered. Use --vault to specify one."))
    raise typer.Exit(1)
