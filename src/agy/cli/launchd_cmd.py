"""CLI commands for macOS launchd agent management."""

from __future__ import annotations

import os
from pathlib import Path

import typer

from agy.cli.style import dim, error, reference, warning
from agy.daemon import launchd, manager
from agy.environment import ENV_FILE_VAR, Environment
from agy.logging import setup_logging

launchd_app = typer.Typer(help="Manage macOS launchd agent")


@launchd_app.callback(invoke_without_command=True)
def _launchd_callback(ctx: typer.Context) -> None:
    setup_logging(ctx.obj, "launchd", console=True)


@launchd_app.command()
def install(ctx: typer.Context) -> None:
    """Install the launchd agent to start the daemon on login."""
    env = ctx.obj
    env_file = _resolve_env_file()

    _echo_summary(launchd.install_summary(env, env_file=env_file))

    if launchd.is_installed(env):
        typer.confirm(warning("Already installed. Reinstall?"), abort=True)
        _uninstall(env)
    else:
        typer.confirm(warning("Proceed?"), abort=True)

    try:
        launchd.install(env, env_file=env_file)
    except RuntimeError as e:
        typer.echo(error(f"Install failed: {e}"), err=True)
        raise typer.Exit(1)

    typer.echo("Installed — daemon is starting.")
    typer.echo("Run " + reference("agy daemon status") + " to verify.")


@launchd_app.command()
def uninstall(ctx: typer.Context) -> None:
    """Uninstall the launchd agent and stop the daemon."""
    _uninstall(ctx.obj)


def _uninstall(env: Environment) -> None:
    typer.echo("Uninstalling...")
    try:
        removed = launchd.uninstall(env)
    except OSError as e:
        typer.echo(error(f"Uninstall failed: {e}"), err=True)
        raise typer.Exit(1)

    if removed:
        manager.stop(env)
        typer.echo("Uninstalled launchd agent and stopped daemon.")
    else:
        typer.echo("Not installed — nothing to do.")


# --- Internal helpers ---


def _resolve_env_file() -> Path | None:
    inp_env_file = os.getenv(ENV_FILE_VAR)
    return Path(inp_env_file).expanduser().resolve() if inp_env_file else None


def _echo_summary(summary: dict[str, str]) -> None:
    max_key = max(len(k) for k in summary)
    for key, value in summary.items():
        typer.echo(dim(f"{key}:{' ' * (max_key - len(key))}  {value}"))
    typer.echo()
