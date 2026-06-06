"""Generic periodic job scheduler — tick loop with signal handling."""

from __future__ import annotations

import logging
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

TICK_INTERVAL = 30


@dataclass
class Job:
    name: str
    fn: Callable[[], None]
    interval: int
    last_run: float = field(default=0, repr=False)

    @property
    def due(self) -> bool:
        return (time.time() - self.last_run) >= self.interval

    def run(self) -> None:
        self.fn()


class Scheduler:
    """Runs registered jobs at their configured intervals."""

    def __init__(self, jobs: list[Job], *, tick: int = TICK_INTERVAL) -> None:
        self.jobs = jobs
        self.tick = tick

    def _dispatch(self, job: Job) -> None:
        log.debug("Dispatching job '%s'", job.name)
        job.last_run = time.time()
        try:
            job.run()
        except Exception:
            log.exception("Job '%s' failed", job.name)

    def run(self) -> None:
        """Block forever, dispatching jobs. Exits on SIGTERM/SIGINT."""

        def _handle_term(*_: object) -> None:
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, _handle_term)
        signal.signal(signal.SIGINT, _handle_term)

        log.info("Scheduler started (%d jobs, tick=%ds)", len(self.jobs), self.tick)
        for job in self.jobs:
            log.info("  %s (every %ds)", job.name, max(self.tick, job.interval))

        # Sequential dispatch — a stuck job starves the rest.
        # Fine for current lightweight jobs; revisit with isolation when jobs do I/O.
        try:
            while True:
                for job in self.jobs:
                    if job.due:
                        self._dispatch(job)
                time.sleep(self.tick)
        except SystemExit:
            log.info("Scheduler stopped")
