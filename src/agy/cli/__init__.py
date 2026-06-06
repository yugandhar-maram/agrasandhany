"""CLI entry point."""

from __future__ import annotations

import sys
from importlib.metadata import version as pkg_version

import typer

from agy.cli.daemon_cmd import daemon_app
from agy.cli.job_cmd import job_app
from agy.cli.launchd_cmd import launchd_app
from agy.cli.style import error
from agy.cli.sync_cmd import sync_app
from agy.cli.vault_cmd import vault_app
from agy.environment import Environment, load_env_file

app = typer.Typer(help="agy — local memory for AI agents")
app.add_typer(daemon_app, name="daemon")
app.add_typer(job_app, name="job")
if sys.platform == "darwin":
    app.add_typer(launchd_app, name="launchd")
app.add_typer(vault_app, name="vault")
app.add_typer(sync_app, name="sync")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", "-v", help="Show version"),
    verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging"),
) -> None:
    if version:
        typer.echo(f"agy {pkg_version('agrasandhany')}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        raise typer.Exit()
    try:
        load_env_file()
    except FileNotFoundError as e:
        typer.echo(error(str(e)))
        raise typer.Exit(1)
    ctx.obj = Environment.resolve(log_level="DEBUG" if verbose else None)
