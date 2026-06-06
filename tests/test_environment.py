"""Tests for Environment resolution — priority, defaults, overrides."""

from dataclasses import fields
from pathlib import Path

import pytest

from agy.environment import _ENV_DEFAULTS, Environment


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Clear all env vars that Environment.resolve() reads."""
    for f in fields(_ENV_DEFAULTS):
        monkeypatch.delenv(f.name, raising=False)


# --- Defaults ---


def test_defaults():
    env = Environment.resolve()
    assert env.root == Path(_ENV_DEFAULTS.AGY_ROOT).expanduser().resolve()
    assert env.api_host == _ENV_DEFAULTS.HINDSIGHT_API_HOST
    assert env.api_port == int(_ENV_DEFAULTS.HINDSIGHT_API_PORT)
    assert (
        env.api_url
        == f"http://{_ENV_DEFAULTS.HINDSIGHT_API_HOST}:{_ENV_DEFAULTS.HINDSIGHT_API_PORT}"
    )


# --- Priority ---


def test_kwarg_overrides_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGY_ROOT", "/should/be/ignored")
    env = Environment.resolve(root=str(tmp_path))
    assert env.root == tmp_path


def test_env_var_overrides_default(monkeypatch, tmp_path):
    monkeypatch.setenv("AGY_ROOT", str(tmp_path))
    env = Environment.resolve()
    assert env.root == tmp_path
