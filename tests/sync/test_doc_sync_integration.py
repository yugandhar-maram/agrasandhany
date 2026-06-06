"""Integration tests: document sync user journeys via CLI.

Run: uv run pytest -m integration tests/sync/test_doc_sync_integration.py
"""

from __future__ import annotations

import pytest

import agy.sync.snapshot as snap_mod
from agy.sync.vault_settings import vault_config_path

from .conftest import find_doc, list_doc_paths, write

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("managed_vault")]


class TestDocumentLifecycle:
    """Full CRUD lifecycle: first sync, incremental add, edit, rename, move, delete."""

    def test_full_document_lifecycle(self, vault_path, cli, client):
        # First sync — fresh vault with files
        write(vault_path, "readme.md", "# Welcome to my vault")
        write(vault_path, "projects/backend/design.md", "Backend architecture")
        write(vault_path, "projects/backend/api.md", "API spec")

        cli.sync_run()

        paths = list_doc_paths(client)
        assert paths == {"readme.md", "projects/backend/design.md", "projects/backend/api.md"}

        doc = find_doc(client, "projects/backend/design.md")
        assert "agy:scope::/projects/backend" in doc.tags

        root_doc = find_doc(client, "readme.md")
        assert "agy:scope::/" in root_doc.tags

        # Incremental — add new file, existing untouched
        write(vault_path, "projects/frontend/app.md", "Frontend notes")
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "projects/frontend/app.md" in paths
        assert len(paths) == 4

        # Modify — content changes, UUID preserved
        write(vault_path, "projects/backend/design.md", "Backend architecture v2 — revised")
        cli.sync_run()

        doc = find_doc(client, "projects/backend/design.md")
        assert doc is not None

        # Rename in same directory — UUID preserved, path tag updated
        (vault_path / "projects/backend/design.md").rename(
            vault_path / "projects/backend/architecture.md"
        )
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "projects/backend/design.md" not in paths
        assert "projects/backend/architecture.md" in paths

        # Move to different directory — scope tag updates
        (vault_path / "projects/backend/api.md").rename(vault_path / "projects/frontend/api.md")
        cli.sync_run()

        doc = find_doc(client, "projects/frontend/api.md")
        assert doc is not None
        assert "agy:scope::/projects/frontend" in doc.tags

        # Delete — removed from bank
        (vault_path / "readme.md").unlink()
        cli.sync_run()

        assert "readme.md" not in list_doc_paths(client)

        # Idempotency check
        diff_output = cli.sync_diff()
        assert "no changes" in diff_output

    def test_directory_rename(self, vault_path, cli, client):
        """Renaming a directory propagates as file-level renames with updated scope tags."""
        write(vault_path, "old-dir/alpha.md", "unique content alpha")
        write(vault_path, "old-dir/beta.md", "unique content beta")
        cli.sync_run()

        assert "old-dir/alpha.md" in list_doc_paths(client)

        (vault_path / "old-dir").rename(vault_path / "new-dir")
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "old-dir/alpha.md" not in paths
        assert "old-dir/beta.md" not in paths
        assert "new-dir/alpha.md" in paths
        assert "new-dir/beta.md" in paths

        doc = find_doc(client, "new-dir/alpha.md")
        assert "agy:scope::/new-dir" in doc.tags

    def test_move_plus_modify_loses_identity(self, vault_path, cli, client):
        """Moving AND editing simultaneously = delete + add (no hash match for rename)."""
        write(vault_path, "notes.md", "original content here")
        cli.sync_run()
        assert "notes.md" in list_doc_paths(client)

        (vault_path / "notes.md").unlink()
        write(vault_path, "journal/notes.md", "completely rewritten content")
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "notes.md" not in paths
        assert "journal/notes.md" in paths


class TestDuplicateContent:
    """Rename detection is conservative: only unambiguous 1:1 hash matches trigger renames."""

    def test_one_deleted_one_added_same_hash_is_rename(self, vault_path, cli, client):
        """1:1 hash match between deleted and added → treated as rename."""
        write(vault_path, "original.md", "identical content")
        write(vault_path, "unrelated.md", "identical content")
        cli.sync_run()

        assert len(list_doc_paths(client)) == 2

        (vault_path / "original.md").unlink()
        write(vault_path, "renamed.md", "identical content")
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "original.md" not in paths
        assert "unrelated.md" in paths
        assert "renamed.md" in paths

    def test_multiple_deleted_same_hash_no_rename(self, vault_path, cli, client):
        """2 deleted + 1 added with same hash → ambiguous → all treated as delete+add."""
        write(vault_path, "copy-a.md", "same same")
        write(vault_path, "copy-b.md", "same same")
        cli.sync_run()

        (vault_path / "copy-a.md").unlink()
        (vault_path / "copy-b.md").unlink()
        write(vault_path, "survivor.md", "same same")
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "copy-a.md" not in paths
        assert "copy-b.md" not in paths
        assert "survivor.md" in paths


class TestDocEdgeCases:
    """Edge cases: corrupt state, self-healing."""

    def test_corrupt_snapshot_triggers_full_resync(self, vault_path, cli, client):
        """Corrupt state JSON → load returns None → full re-sync (self-heals)."""
        write(vault_path, "a.md", "aaa")
        write(vault_path, "b.md", "bbb")
        cli.sync_run()

        state_file = vault_path / "_agy" / "doc_state.json"
        state_file.write_text("{{{{invalid json garbage")

        cli.sync_run()

        assert list_doc_paths(client) == {"a.md", "b.md"}


class TestDeleteIdempotency:
    """Delete is idempotent — safe even if remote document was already removed."""

    def test_delete_already_gone_remotely(self, vault_path, cli, client):
        write(vault_path, "ghost.md", "will vanish")
        cli.sync_run()

        client.delete_doc("ghost.md")
        (vault_path / "ghost.md").unlink()
        cli.sync_run()

        assert "ghost.md" not in list_doc_paths(client)


class TestSyncVersionBump:
    """Bumping _SYNC_VERSION forces all files to be classified as 'patched' (tags re-applied)."""

    def test_version_bump_triggers_patched(self, vault_path, cli, client, monkeypatch):
        write(vault_path, "stable.md", "unchanged content")
        write(vault_path, "projects/deep.md", "nested")
        cli.sync_run()

        diff_output = cli.sync_diff()
        assert "no changes" in diff_output

        monkeypatch.setattr(snap_mod, "_SYNC_VERSION", "99.0")

        diff_output = cli.sync_diff()
        assert "stable.md" in diff_output
        assert "projects/deep.md" in diff_output

        cli.sync_run()

        doc = find_doc(client, "projects/deep.md")
        assert "agy:scope::/projects" in doc.tags


class TestBatchCapConvergence:
    """Batch cap defers excess work; subsequent cycles complete it."""

    _CAP = 5

    @pytest.fixture(autouse=True)
    def _small_batch(self, vault_path):
        vault_config_path(vault_path).write_text(f"doc_sync_batch_limit = {self._CAP}\n")

    def _sync_until_converged(self, cli, max_cycles: int = 10):
        for _ in range(max_cycles):
            if "no changes" in cli.sync_diff():
                return
            cli.sync_run()
        pytest.fail(f"Did not converge within {max_cycles} cycles")

    def test_batch_limit_with_mixed_operations(self, vault_path, cli, client):
        """Deletes + adds + modifies all respect batch cap and converge."""
        for i in range(8):
            write(vault_path, f"file_{i:02d}.md", f"original {i}")
        self._sync_until_converged(cli)
        assert len(list_doc_paths(client)) == 8

        for i in range(3):
            (vault_path / f"file_{i:02d}.md").unlink()
        for i in range(3, 8):
            write(vault_path, f"file_{i:02d}.md", f"modified {i}")
        for i in range(8, 15):
            write(vault_path, f"new_{i:02d}.md", f"new content {i}")

        # 3 deletes + 5 modifies + 7 adds = 15 actions, cap=5
        self._sync_until_converged(cli)

        paths = list_doc_paths(client)
        for i in range(3):
            assert f"file_{i:02d}.md" not in paths
        for i in range(3, 8):
            assert f"file_{i:02d}.md" in paths
        for i in range(8, 15):
            assert f"new_{i:02d}.md" in paths

    def test_batch_limit_preserves_rename_detection(self, vault_path, cli, client):
        """Renames work correctly even when batched across cycles."""
        for i in range(12):
            write(vault_path, f"orig_{i:02d}.md", f"unique content {i}")
        self._sync_until_converged(cli)
        assert len(list_doc_paths(client)) == 12

        for i in range(12):
            (vault_path / f"orig_{i:02d}.md").rename(vault_path / f"moved_{i:02d}.md")

        self._sync_until_converged(cli)

        paths = list_doc_paths(client)
        for i in range(12):
            assert f"orig_{i:02d}.md" not in paths
            assert f"moved_{i:02d}.md" in paths
