"""CLI commands for daemon lifecycle."""

from __future__ import annotations

import os
import time
from pathlib import Path

import typer

from agy.cli.style import dim, error, reference, success, warning
from agy.daemon import manager
from agy.environment import ENV_FILE_VAR, Environment
from agy.logging import setup_logging

daemon_app = typer.Typer(help="Manage the agy daemon")


@daemon_app.callback()
def _daemon_callback(ctx: typer.Context) -> None:
    setup_logging(ctx.obj, "daemon", console=True)


@daemon_app.command()
def start(ctx: typer.Context) -> None:
    """Start all daemon services."""
    env = ctx.obj
    if not os.getenv(ENV_FILE_VAR):
        typer.echo(warning("No env file being used — using defaults only."))
    _start_or_exit(env)
    typer.echo("\nDaemon started.")


@daemon_app.command()
def stop(ctx: typer.Context) -> None:
    """Stop all daemon services."""
    manager.stop(ctx.obj)
    typer.echo("Daemon stopped.")


@daemon_app.command()
def restart(ctx: typer.Context) -> None:
    """Restart all daemon services."""
    manager.stop(ctx.obj)
    time.sleep(3)
    _start_or_exit(ctx.obj)
    typer.echo("Daemon restarted.")


@daemon_app.command()
def status(ctx: typer.Context) -> None:
    """Show status of daemon services."""
    results = manager.status(ctx.obj)
    max_name = max(len(n) for n in results) if results else 0
    for name, svc_status in results.items():
        if svc_status.is_running:
            state = success("running")
            url = reference(svc_status.url) if svc_status.url else ""
            url_str = f"  {url}" if url else ""
        else:
            state = dim("stopped")
            url_str = ""
        typer.echo(f"{name:<{max_name}}  {state}{url_str}")
        for key, value in svc_status.details.items():
            typer.echo(dim(f"- {key}: {value}"))
        logs = svc_status.logs.replace(str(Path.home()), "~")
        typer.echo(dim(f"- logs: {logs}"))
        typer.echo()


# --- Internal helpers ---


def _start_or_exit(env: Environment) -> None:
    try:
        manager.start(env)
    except Exception as e:
        typer.echo(error(f"Failed to start daemon: {e}"))
        raise typer.Exit(1)
