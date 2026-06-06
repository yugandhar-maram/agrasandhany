"""Shared fixtures for sync integration tests.

Tests use actual CLI commands (via CLIHelper) for user actions,
and internal APIs only for inspecting/validating results.

Run: uv run pytest -m integration tests/sync/
Requires: Hindsight daemon running (agy-dev environment).
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from agy.environment import Environment
from agy.hindsight.client import HindsightClient

from .cli_helper import CLIHelper

_VAULT_NAME = f"e2e-sync-{uuid4().hex[:6]}"


@pytest.fixture(scope="session")
def agy_root(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("agy-e2e")


@pytest.fixture(scope="session")
def env(agy_root) -> Environment:
    return Environment.resolve(root=str(agy_root))


@pytest.fixture(scope="session")
def client(env) -> HindsightClient:
    # Integration tests assume a real Hindsight daemon is already running and
    # target it at its configured address (env.api_url). Isolation is by *bank*:
    # each run uses a unique _VAULT_NAME bank, so test content never collides with
    # real banks in the shared daemon. (agy_root isolates local state separately.)
    return HindsightClient(env.api_url, _VAULT_NAME)


@pytest.fixture(scope="session")
def cli(agy_root) -> CLIHelper:
    return CLIHelper(agy_root, _VAULT_NAME)


@pytest.fixture()
def vault_path(tmp_path: Path) -> Path:
    v = tmp_path / "vault"
    v.mkdir()
    return v


@pytest.fixture()
def managed_vault(vault_path, cli, client):
    """Register vault before test, remove after. Ensures real lifecycle."""
    cli.vault_add(vault_path)
    yield
    cli.vault_remove()
    client.delete_bank()


# --- Inspection helpers (internal APIs for validation only) ---


def write(vault_path: Path, rel: str, content: str) -> None:
    f = vault_path / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)


def list_doc_paths(client: HindsightClient) -> set[str]:
    paths: set[str] = set()
    offset = 0
    while True:
        resp = client.list_docs(limit=100, offset=offset)
        for item in resp.items:
            paths.add(item.path)
        if resp.next_offset is None:
            break
        offset = resp.next_offset
    return paths


def find_doc(client: HindsightClient, path: str):
    resp = client.list_docs(tags=[f"agy:path::/{path}"])
    return resp.items[0] if resp.items else None


def find_mm(client: HindsightClient, path: str):
    resp = client.list_mental_models(tags=[f"agy:path::/{path}"], detail="full")
    return resp.items[0] if resp.items else None
