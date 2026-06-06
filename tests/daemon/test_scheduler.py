"""Tests for Scheduler — scheduling contracts and error isolation."""

import signal
import threading
import time

import pytest

from agy.daemon.scheduler import Job, Scheduler


def test_job_fires_when_interval_elapsed():
    calls = []
    job = Job(name="test", fn=lambda: calls.append(1), interval=0)
    scheduler = Scheduler([job], tick=1)

    scheduler._dispatch(job)
    assert len(calls) == 1


def test_job_skipped_before_interval():
    calls = []
    job = Job(name="test", fn=lambda: calls.append(1), interval=60, last_run=time.time())
    assert job.due is False


def test_failed_job_still_gets_rescheduled():
    job = Job(name="fail", fn=lambda: 1 / 0, interval=0)
    scheduler = Scheduler([job], tick=1)

    scheduler._dispatch(job)
    assert job.last_run > 0


def test_failed_job_does_not_block_next():
    calls = []
    failing = Job(name="fail", fn=lambda: 1 / 0, interval=0)
    passing = Job(name="pass", fn=lambda: calls.append(1), interval=0)
    scheduler = Scheduler([failing, passing], tick=1)

    scheduler._dispatch(failing)
    scheduler._dispatch(passing)
    assert len(calls) == 1


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_causes_clean_exit(sig):
    job = Job(name="noop", fn=lambda: None, interval=9999)
    scheduler = Scheduler([job], tick=1)

    def send_signal():
        time.sleep(0.1)
        signal.raise_signal(sig)

    threading.Thread(target=send_signal, daemon=True).start()
    scheduler.run()
