"""CLI commands for sync operations."""

from __future__ import annotations

from datetime import UTC, datetime

import typer

from agy.cli._vault_resolve import resolve_vault, resolve_vaults
from agy.cli.style import dim, error, reference, success
from agy.logging import setup_logging
from agy.sync.snapshot import Diff, load_doc_snapshot, load_reflect_snapshot
from agy.sync.vault_registry import VaultRegistry
from agy.sync.vault_sync import (
    reconcile,
    sync,
    sync_diff,
    sync_docs,
    sync_reflections,
)

sync_app = typer.Typer(help="Vault sync — docs and reflections")


@sync_app.callback(invoke_without_command=True)
def _sync_callback(ctx: typer.Context) -> None:
    setup_logging(ctx.obj, "sync", console=True)


@sync_app.command()
def run(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Name of the vault to sync"),
    docs_only: bool = typer.Option(False, "--docs", help="Sync documents only"),
    reflections_only: bool = typer.Option(False, "--reflections", help="Sync reflections only"),
) -> None:
    """Sync a vault once (docs + reflections), blocking until complete."""
    env = ctx.obj
    v = resolve_vault(vault_name, VaultRegistry.from_env(env))
    typer.echo(f"Syncing {reference(v.name)}...")
    try:
        if docs_only:
            sync_docs(v, env=env, blocking=True)
        elif reflections_only:
            sync_reflections(v, env=env, blocking=True)
        else:
            sync(v, env=env, blocking=True)
    except Exception as e:
        typer.echo(error(f"Sync failed: {e}"))
        raise typer.Exit(1)
    typer.echo(f"  {success('done')}")


@sync_app.command()
def stats(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Show stats for this vault"),
) -> None:
    """Show last sync time and counts for registered vaults."""
    for v in resolve_vaults(ctx.obj, vault_name):
        doc_snap = load_doc_snapshot(v.path)
        reflect_snap = load_reflect_snapshot(v.path)
        doc_count = len(doc_snap.files) if doc_snap else 0
        reflect_count = len(reflect_snap.files) if reflect_snap else 0
        doc_time = dim(_fmt_time(doc_snap.taken_at if doc_snap else 0.0))
        reflect_time = dim(_fmt_time(reflect_snap.taken_at if reflect_snap else 0.0))
        typer.echo(f"  {reference(v.name)}")
        typer.echo(f"    docs: {doc_count} synced, last: {doc_time}")
        typer.echo(f"    reflections: {reflect_count} synced, last: {reflect_time}")


@sync_app.command("diff")
def show_diff(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Show diff for this vault"),
) -> None:
    """Preview what would sync without executing."""
    for v in resolve_vaults(ctx.obj, vault_name):
        result = sync_diff(v)
        if result is None:
            typer.echo(error(f"  {v.name}: path missing"))
            continue

        doc_diff, reflect_diff = result
        typer.echo(f"  {reference(v.name)}:")
        if doc_diff.is_empty and reflect_diff.is_empty:
            typer.echo(dim("    no changes"))
        else:
            _print_diff(doc_diff)
            _print_diff(reflect_diff)


@sync_app.command("reconcile")
def reconcile_cmd(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Name of the vault to reconcile"),
) -> None:
    """Rebuild local state from bank — fixes snapshot drift."""
    env = ctx.obj
    v = resolve_vault(vault_name, VaultRegistry.from_env(env))
    typer.echo(f"  Reconciling {reference(v.name)}...")
    try:
        reconcile(v, env=env)
    except Exception:
        typer.echo(error("Reconcile failed. Check daemon status and logs."))
        raise typer.Exit(1)
    typer.echo(f"  {success('done')}")


@sync_app.command()
def pause(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Name of the vault to pause"),
) -> None:
    """Stop automatic sync for a vault until resumed."""
    registry = VaultRegistry.from_env(ctx.obj)
    v = resolve_vault(vault_name, registry)
    try:
        registry.pause(v.name)
    except ValueError as e:
        typer.echo(error(str(e)))
        raise typer.Exit(1)
    typer.echo(f"  Paused {reference(v.name)}")


@sync_app.command()
def resume(
    ctx: typer.Context,
    vault_name: str | None = typer.Option(None, "--vault", help="Name of the vault to resume"),
) -> None:
    """Resume automatic sync for a paused vault."""
    registry = VaultRegistry.from_env(ctx.obj)
    v = resolve_vault(vault_name, registry)
    try:
        registry.resume(v.name)
    except ValueError as e:
        typer.echo(error(str(e)))
        raise typer.Exit(1)
    typer.echo(f"  Resumed {reference(v.name)}")


# --- Internal helpers ---


def _print_diff(diff: Diff) -> None:
    for p in diff.added:
        typer.echo(f"    + {p}")
    for p in diff.modified:
        typer.echo(f"    ~ {p}")
    for p in diff.patched:
        typer.echo(f"    p {p}")
    for old, new in diff.renamed:
        typer.echo(f"    ↔ {old} → {new}")
    for p in diff.deleted:
        typer.echo(f"    - {p}")


def _fmt_time(epoch: float) -> str:
    if not epoch:
        return "never"
    return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
