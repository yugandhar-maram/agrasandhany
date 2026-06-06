"""Integration tests: graceful degradation and recovery.

Permissions errors, symlinks, binary files, and progressive recovery
from invalid state.

Run: uv run pytest -m integration tests/sync/test_resilience_integration.py
"""

from __future__ import annotations

import stat

import pytest

from .conftest import find_mm, list_doc_paths, write

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("managed_vault")]


class TestPermissionErrors:
    """Unwritable state directory fails gracefully without crashing daemon."""

    def test_unwritable_state_dir_fails_then_recovers(self, vault_path, cli, client):
        write(vault_path, "doc.md", "content")
        cli.sync_run()
        assert "doc.md" in list_doc_paths(client)

        state_dir = vault_path / "_agy"
        state_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)

        try:
            write(vault_path, "doc.md", "modified content")
            result = cli._invoke(["sync", "run", "--vault", cli._vault_name], expect_ok=False)
            assert result.exit_code != 0 or "error" in result.stdout.lower()
        finally:
            state_dir.chmod(stat.S_IRWXU)

        cli.sync_run()


class TestSymlinks:
    """Symlinks to files work transparently; broken symlinks are skipped."""

    def test_symlink_to_file_synced(self, vault_path, cli, client):
        real_file = vault_path / "_source" / "real.md"
        real_file.parent.mkdir(parents=True)
        real_file.write_text("content from real file")

        link = vault_path / "linked.md"
        link.symlink_to(real_file)

        cli.sync_run()

        assert "linked.md" in list_doc_paths(client)

    def test_broken_symlink_skipped(self, vault_path, cli, client):
        link = vault_path / "broken.md"
        link.symlink_to("/nonexistent/target.md")
        write(vault_path, "valid.md", "real content")

        cli.sync_run()

        paths = list_doc_paths(client)
        assert "valid.md" in paths
        assert "broken.md" not in paths


class TestRecoveryProgression:
    """Files that start invalid/unreadable recover correctly once fixed."""

    def test_binary_file_then_replaced_with_text(self, vault_path, cli, client):
        """Binary .md skipped initially, syncs once replaced with valid text."""
        (vault_path / "evolving.md").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50)
        write(vault_path, "stable.md", "always valid")
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "stable.md" in paths
        assert "evolving.md" not in paths

        write(vault_path, "evolving.md", "Now I am valid markdown")
        cli.sync_run()

        assert "evolving.md" in list_doc_paths(client)

    def test_invalid_toml_then_fixed(self, vault_path, cli, client):
        """Invalid TOML → no MM. After fix → MM created on next sync."""
        write(vault_path, "doc.md", "content")
        cli.sync_run()

        write(vault_path, "broken.rr.toml", "{{{{ not valid toml")
        cli.sync_run()
        assert find_mm(client, "broken.rr.toml") is None

        write(vault_path, "broken.rr.toml", 'source_query = "now valid"')
        cli.sync_run()
        assert find_mm(client, "broken.rr.toml") is not None

    def test_partial_write_then_complete(self, vault_path, cli, client):
        """Partial content syncs immediately; full content overwrites on next cycle."""
        write(vault_path, "draft.md", "# Draft\n\nFirst section only...")
        cli.sync_run()
        assert "draft.md" in list_doc_paths(client)

        write(vault_path, "draft.md", "# Draft\n\nFirst section.\n\n## Second section\n\nDone.")
        cli.sync_run()
        assert "draft.md" in list_doc_paths(client)
