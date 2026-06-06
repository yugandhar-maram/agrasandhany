"""Tests for launchd install/uninstall behavior."""

from __future__ import annotations

import os
import plistlib
import subprocess

import pytest
from dotenv import dotenv_values

from agy.daemon import launchd
from agy.environment import Environment


@pytest.fixture()
def env(tmp_path):
    return Environment.resolve(root=str(tmp_path))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Prevent leakage of AGY_*/HINDSIGHT_* from the developer's shell."""
    for key in list(os.environ):
        if key.startswith(("AGY_", "HINDSIGHT_")):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def mock_launchctl(monkeypatch):
    """Prevent actual launchctl calls."""
    monkeypatch.setattr(
        "agy.daemon.launchd.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "", ""),
    )


@pytest.fixture(autouse=True)
def mock_uv(monkeypatch):
    monkeypatch.setattr("agy.daemon.launchd.shutil.which", lambda _: "/usr/local/bin/uv")


@pytest.fixture(autouse=True)
def mock_project_root(monkeypatch, tmp_path):
    monkeypatch.setattr("agy.daemon.launchd._resolve_project_root", lambda: tmp_path / "project")


@pytest.fixture(autouse=True)
def mock_plist_dir(monkeypatch, tmp_path):
    plist_dir = tmp_path / "LaunchAgents"
    monkeypatch.setattr("agy.daemon.launchd._plist_dir", lambda: plist_dir)


# --- Install ---


def test_install_creates_env_snapshot(tmp_path, monkeypatch):
    env_file = tmp_path / "config" / "agy.env"
    env_file.parent.mkdir()
    env_file.write_text("HINDSIGHT_API_PORT=7777\nHINDSIGHT_PROFILE=custom\n")
    monkeypatch.setenv("HINDSIGHT_API_PORT", "8888")
    env = Environment.resolve(root=str(tmp_path / "root"))
    launchd.install(env, env_file=env_file)

    installed = (env.root / "env").read_text()
    assert "HINDSIGHT_API_PORT='8888'" in installed
    assert "HINDSIGHT_PROFILE='custom'" in installed

    script = (env.bin_dir / "agrasandhany").read_text()
    assert f"export AGY_ENV_FILE={env.root / 'env'}" in script


@pytest.mark.parametrize(
    "value",
    [
        "simple",
        "/path/with spaces/here",
        "/path/with #hash",
        "/path/with spaces and #hash",
        "value=with=equals",
        "hello'world",
        "path\\nope",
        'say"hello"',
    ],
    ids=[
        "plain",
        "spaces",
        "hash",
        "space-hash",
        "equals",
        "single-quote",
        "backslash-n",
        "double-quote",
    ],
)
def test_env_snapshot_round_trips_special_values(tmp_path, monkeypatch, value):
    """Values survive write → read through the installed env snapshot."""
    monkeypatch.setenv("AGY_TEST_VAR", value)
    env = Environment.resolve(root=str(tmp_path / "root"))
    launchd.install(env)

    snapshot = env.root / "env"
    loaded = dotenv_values(snapshot)
    assert loaded["AGY_TEST_VAR"] == value


def test_install_plist_label_from_profile(env, tmp_path):
    launchd.install(env)
    plist_path = tmp_path / "LaunchAgents" / f"com.{env.hindsight_profile}.plist"
    plist = plistlib.loads(plist_path.read_bytes())
    assert plist["Label"] == f"com.{env.hindsight_profile}"


def test_install_is_idempotent(env):
    launchd.install(env)
    launchd.install(env)


def test_bootstrap_failure_rolls_back_plist(env, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "agy.daemon.launchd.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", "bootstrap failed"),
    )
    plist_path = tmp_path / "LaunchAgents" / f"com.{env.hindsight_profile}.plist"

    with pytest.raises(RuntimeError, match="bootstrap failed"):
        launchd.install(env)

    assert not plist_path.exists()


# --- Uninstall ---


def test_uninstall_removes_plist(env, tmp_path):
    launchd.install(env)
    plist_path = tmp_path / "LaunchAgents" / "com.agrasandhany.plist"
    assert plist_path.exists()

    assert launchd.uninstall(env) is True
    assert not plist_path.exists()


def test_uninstall_returns_false_if_not_installed(env):
    assert launchd.uninstall(env) is False
