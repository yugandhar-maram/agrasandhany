"""MCP server — agent-facing tools over Hindsight memories.

Run (stdio):  uv run python -m agy.mcp
"""

from __future__ import annotations

import functools
import logging
import os
import sys
from datetime import UTC, datetime

from mcp.server.fastmcp import FastMCP

from agy.environment import Environment, load_env_file
from agy.hindsight.client import HindsightClient
from agy.logging import setup_logging
from agy.mcp.tools.get_document import make_tool as make_get_document_tool
from agy.mcp.tools.list_scopes import make_tool as make_list_scopes_tool
from agy.mcp.tools.search_memories import make_tool as make_search_tool
from agy.sync.vault_registry import VaultConfig, VaultRegistry

log = logging.getLogger(__name__)


def _log_on_error(fn):
    """Decorator that logs tracebacks for tool failures."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            log.exception("tool %s failed", fn.__name__)
            raise

    return wrapper


def main() -> None:
    vault, client = _init()

    mcp = FastMCP("agrasandhany")
    for tool in [
        make_search_tool(client, vault),
        make_get_document_tool(client),
        make_list_scopes_tool(client, vault),
    ]:
        mcp.add_tool(_log_on_error(tool.handler), name=tool.name, description=tool.description)

    log.info("Starting MCP server — vault='%s'", vault.name)
    mcp.run(transport="stdio")


def _init() -> tuple[VaultConfig, HindsightClient]:
    """Resolve environment, select vault, and verify Hindsight is healthy."""
    # NOTE: errors before setup_logging are lost
    load_env_file()
    env = Environment.resolve()
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    setup_logging(env, f"mcp-{ts}")
    vault = _select_vault(env)
    client = HindsightClient(env.api_url, bank_id=vault.name)

    if not client.health():
        log.error("Hindsight is not reachable at %s — exiting", env.api_url)
        sys.exit(1)

    log.info("MCP server initialized — vault='%s' backend=%s", vault.name, env.api_url)
    return vault, client


def _select_vault(env: Environment) -> VaultConfig:
    """Select vault from AGY_VAULT env var, or auto-select if only one registered."""
    registry = VaultRegistry.from_env(env)
    name = os.getenv("AGY_VAULT")
    if name:
        vault = registry.find(name)
        if vault:
            return vault
        raise RuntimeError(f"Vault '{name}' not found")

    vaults = registry.load()
    if not vaults:
        raise RuntimeError("No vaults registered. Use 'agy vault add <path>' first.")
    if len(vaults) == 1:
        log.info("auto-selected vault '%s'", vaults[0].name)
        return vaults[0]
    raise RuntimeError(f"Multiple vaults ({len(vaults)}) registered. Set AGY_VAULT to select one.")
