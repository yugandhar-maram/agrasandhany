"""CLI test helper — wraps CliRunner to invoke agy commands with controlled environment."""

from __future__ import annotations

import os
from pathlib import Path

from typer.testing import CliRunner

from agy.cli import app


class CLIHelper:
    """Invokes agy CLI commands via CliRunner with a controlled AGY_ROOT."""

    def __init__(self, agy_root: Path, vault_name: str) -> None:
        self._runner = CliRunner()
        self._env = {**os.environ, "AGY_ROOT": str(agy_root)}
        self._vault_name = vault_name

    def _invoke(self, args: list[str], *, expect_ok: bool = True):
        result = self._runner.invoke(app, args, env=self._env)
        if expect_ok and result.exit_code != 0:
            raise AssertionError(
                f"CLI failed: agy {' '.join(args)}\n"
                f"exit_code={result.exit_code}\n"
                f"output={result.output}"
            )
        return result

    def vault_add(self, vault_path: Path) -> None:
        self._invoke(["vault", "add", str(vault_path), "--name", self._vault_name])

    def vault_remove(self) -> None:
        self._invoke(["vault", "remove", self._vault_name, "--yes"])

    def sync_run(self) -> None:
        self._invoke(["sync", "run", "--vault", self._vault_name])

    def sync_diff(self) -> str:
        result = self._invoke(["sync", "diff", "--vault", self._vault_name])
        return result.stdout

    def sync_stats(self) -> str:
        result = self._invoke(["sync", "stats", "--vault", self._vault_name])
        return result.stdout

    def sync_pause(self) -> None:
        self._invoke(["sync", "pause", "--vault", self._vault_name])

    def sync_resume(self) -> None:
        self._invoke(["sync", "resume", "--vault", self._vault_name])

    def sync_reconcile(self) -> None:
        self._invoke(["sync", "reconcile", "--vault", self._vault_name])
