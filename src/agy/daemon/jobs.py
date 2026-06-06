"""Background jobs — wires jobs to the scheduler."""

from __future__ import annotations

from agy.daemon.cleanup_job import build_job as build_cleanup_job
from agy.daemon.scheduler import Job
from agy.environment import Environment
from agy.hindsight.metrics import scrape_and_log
from agy.sync.doc_reprocess import build_reprocess_docs_job
from agy.sync.jobs import build_sync_jobs
from agy.sync.reflection_import import build_import_reflections_job
from agy.sync.reflection_refresh import build_refresh_reflection_jobs


def build_jobs(env: Environment) -> list[Job]:
    return [
        *build_sync_jobs(env),
        build_reprocess_docs_job(env),
        build_import_reflections_job(env),
        *build_refresh_reflection_jobs(env),
        _build_metrics_job(env),
        build_cleanup_job(env),
    ]


def _build_metrics_job(env: Environment) -> Job:
    return Job(name="collect_metrics", fn=lambda: scrape_and_log(env), interval=3600)
