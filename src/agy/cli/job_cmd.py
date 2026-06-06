"""CLI commands for running daemon jobs on demand."""

from __future__ import annotations

import logging
from datetime import timedelta

import typer

from agy.cli.style import error
from agy.daemon.jobs import build_jobs
from agy.daemon.scheduler import TICK_INTERVAL
from agy.logging import setup_logging

log = logging.getLogger(__name__)

job_app = typer.Typer(help="Run daemon jobs on demand")


@job_app.callback()
def _job_callback(ctx: typer.Context) -> None:
    setup_logging(ctx.obj, "job", console=True)


@job_app.command()
def run(ctx: typer.Context, name: str = typer.Argument(help="Job name to invoke")) -> None:
    """Run a job immediately by name."""
    jobs = build_jobs(ctx.obj)
    job = next((j for j in jobs if j.name == name), None)
    if not job:
        available = ", ".join(j.name for j in jobs)
        typer.echo(error(f"Unknown job '{name}'. Available: {available}"), err=True)
        raise typer.Exit(1)
    log.debug("Running job '%s'", name)
    job.run()
    typer.echo(f"Job '{name}' completed.")


@job_app.command("list")
def list_jobs(ctx: typer.Context) -> None:
    """Show registered jobs."""
    jobs = build_jobs(ctx.obj)
    intervals = [str(timedelta(seconds=max(TICK_INTERVAL, j.interval))) for j in jobs]
    max_name = max(len(j.name) for j in jobs)
    for job, interval in zip(jobs, intervals):
        typer.echo(f"{job.name:<{max_name}}  - interval: {interval}")
