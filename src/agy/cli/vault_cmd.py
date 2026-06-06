"""CLI commands for vault lifecycle management."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import typer

from agy.cli._vault_resolve import resolve_vault
from agy.cli.style import dim, error, reference, success, warning
from agy.logging import setup_logging
from agy.sync.reflection_config import render_reflection_template
from agy.sync.vault_registry import VaultConfig, VaultRegistry
from agy.sync.vault_settings import render_vault_config_template, vault_config_path
from agy.sync.vault_sync import reconcile, reset_state

log = logging.getLogger(__name__)

vault_app = typer.Typer(help="Manage vault registrations")

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _slugify(raw: str) -> str:
    """Convert a directory name to kebab-case vault name."""
    return _NON_ALNUM.sub("-", raw.lower()).strip("-")


@vault_app.callback(invoke_without_command=True)
def _vault_callback(ctx: typer.Context) -> None:
    setup_logging(ctx.obj, "vault", console=True)


@vault_app.command()
def add(
    ctx: typer.Context,
    path: str = typer.Argument(help="Path to vault directory"),
    name: str = typer.Option("", "--name", "-n", help="Vault name (default: directory basename)"),
) -> None:
    """Register a new vault for syncing."""
    env = ctx.obj
    vault_path = Path(path).expanduser().resolve()
    if not vault_path.is_dir():
        typer.echo(error(f"Not a directory: {vault_path}"))
        raise typer.Exit(1)

    vault_name = name or _slugify(vault_path.name)
    registry = VaultRegistry.from_env(env)

    try:
        registry.validate(vault_name, vault_path)
    except ValueError as e:
        typer.echo(error(str(e)))
        raise typer.Exit(1)

    vault = VaultConfig(name=vault_name, path=vault_path)
    typer.echo(dim("  Reconciling with bank..."))
    try:
        reconcile(vault, env=ctx.obj)
    except Exception as e:
        typer.echo(error(f"Reconcile failed: {e}"))
        raise typer.Exit(1)

    # register() re-validates; can race with concurrent add (single-user, acceptable).
    registry.register(vault_name, vault_path)
    typer.echo(f"Registered vault {reference(vault.name)} at {dim(str(vault_path))}")


@vault_app.command("list")
def list_vaults(ctx: typer.Context) -> None:
    """Show all registered vaults."""
    registry = VaultRegistry.from_env(ctx.obj)
    vaults = registry.load()
    if not vaults:
        typer.echo(dim("No vaults registered. Use 'agy vault add <path>' to add one."))
        return

    name_width = max(len(v.name) for v in vaults)
    for v in vaults:
        if not v.path.is_dir():
            status = error("missing")
        elif v.paused:
            status = dim("paused")
        else:
            status = success("active")
        padded_name = v.name.ljust(name_width)
        typer.echo(f"  {reference(padded_name)}  {dim(str(v.path))}  [{status}]")


@vault_app.command()
def remove(
    ctx: typer.Context,
    name: str = typer.Argument(help="Vault name to remove"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
    clean: bool = typer.Option(False, "--clean", help="Remove imported reflection files (.rr.md)"),
) -> None:
    """Remove a vault — deletes bank, clears state, and unregisters."""
    env = ctx.obj
    registry = VaultRegistry.from_env(env)
    vault = resolve_vault(name, registry)

    if not yes:
        typer.echo(warning("This will permanently delete all synced data."))
        hint = f"  Hint: use {reference('agy sync pause')} to stop without deleting."
        typer.echo(dim(hint))
        if not typer.confirm(warning("Continue?")):
            raise typer.Exit(0)

    try:
        reset_state(vault, env=ctx.obj)
    except Exception:
        typer.echo(error("Failed to delete bank. Is the daemon running?"))
        raise typer.Exit(1)

    if clean:
        _delete_reflection_imports(vault.path)

    registry.unregister(name)
    typer.echo(f"Removed vault {reference(name)}")


@vault_app.command("create-config")
def create_config(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Name of the vault"),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing file"),
) -> None:
    """Create a vault.toml from the default template."""
    v = resolve_vault(vault_name, VaultRegistry.from_env(ctx.obj))

    config_path = vault_config_path(v.path)
    if config_path.exists() and not force:
        typer.echo(error(f"{config_path.name} already exists. Use --force to replace it."))
        raise typer.Exit(1)

    _write_template(config_path, render_vault_config_template())
    typer.echo(f"  Created {dim(str(config_path))}")


@vault_app.command("create-reflection")
def create_reflection(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Name of the vault"),
    dir: str = typer.Option(".", "--dir", "-d", help="Directory relative to vault root"),
    name: str = typer.Option(
        "overview", "--name", "-n", help="Reflection name (becomes <name>.rr.toml)"
    ),
) -> None:
    """Scaffold a .rr.toml file for a new reflection."""
    v = resolve_vault(vault_name, VaultRegistry.from_env(ctx.obj))

    target_dir = v.path / dir
    if not target_dir.is_dir():
        typer.echo(error(f"Directory not found: {dir}"))
        raise typer.Exit(1)

    target = target_dir / f"{name}.rr.toml"
    if target.exists():
        rel = target.relative_to(v.path)
        typer.echo(error(f"Already exists: {rel}. Specify a different --name or --dir."))
        raise typer.Exit(1)

    _write_template(target, render_reflection_template())
    rel = target.relative_to(v.path)
    typer.echo(f"  Created {dim(str(rel))}")


def _write_template(path: Path, content: str) -> None:
    try:
        path.write_text(content)
    except OSError as e:
        typer.echo(error(f"Cannot write {path.name}: {e}"))
        raise typer.Exit(1) from e


def _delete_reflection_imports(vault_path: Path) -> None:
    """Delete all .rr.md files from the vault directory."""
    files = list(vault_path.rglob("*.rr.md"))
    failed = 0
    for f in files:
        try:
            f.unlink()
        except OSError as e:
            log.warning("Failed to delete %s: %s", f, e)
            failed += 1
    deleted = len(files) - failed
    typer.echo(dim(f"  Cleaned {deleted}/{len(files)} reflection import(s)"))
