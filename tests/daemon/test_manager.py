"""Tests for daemon manager orchestration contracts."""

import os
from unittest.mock import patch

import pytest

from agy.daemon import manager
from agy.daemon.services import HindsightService, ServiceStatus
from agy.environment import Environment


class MockService:
    def __init__(self, name, *, critical=False, fail_start=False):
        self.name = name
        self.critical = critical
        self.fail_start = fail_start
        self.started = False
        self.stopped = False

    def start(self, env):
        if self.fail_start:
            raise RuntimeError(f"{self.name} failed")
        self.started = True

    def stop(self, env):
        self.stopped = True

    def status(self, env):
        running = self.started and not self.stopped
        return ServiceStatus(is_running=running, logs="/tmp/test.log")


@pytest.fixture
def env(tmp_path):
    return Environment.resolve(root=str(tmp_path))


def test_service_chain_order(env):
    order = []
    svc_a = MockService("A")
    svc_b = MockService("B")
    svc_c = MockService("C")
    svc_a.start = lambda e: order.append("start:A")
    svc_b.start = lambda e: order.append("start:B")
    svc_c.start = lambda e: order.append("start:C")
    svc_a.stop = lambda e: order.append("stop:A")
    svc_b.stop = lambda e: order.append("stop:B")
    svc_c.stop = lambda e: order.append("stop:C")

    with patch("agy.daemon.manager.SERVICE_CHAIN", [svc_a, svc_b, svc_c]):
        manager.start(env)
        manager.stop(env)

    assert order == ["start:A", "start:B", "start:C", "stop:C", "stop:B", "stop:A"]


def test_critical_failure_aborts(env):
    svc_critical = MockService("critical", critical=True, fail_start=True)
    svc_after = MockService("after")

    with patch("agy.daemon.manager.SERVICE_CHAIN", [svc_critical, svc_after]):
        with pytest.raises(RuntimeError):
            manager.start(env)

    assert not svc_after.started


def test_non_critical_failure_continues(env):
    svc_flaky = MockService("flaky", critical=False, fail_start=True)
    svc_after = MockService("after")

    with patch("agy.daemon.manager.SERVICE_CHAIN", [svc_flaky, svc_after]):
        manager.start(env)

    assert svc_after.started


def test_port_scrubbed_from_env(monkeypatch):
    """HINDSIGHT_API_PORT must not reach hindsight child via os.environ."""
    monkeypatch.setenv("HINDSIGHT_API_PORT", "9555")
    svc = HindsightService()

    svc._remove_api_port_from_env()
    assert "HINDSIGHT_API_PORT" not in os.environ
