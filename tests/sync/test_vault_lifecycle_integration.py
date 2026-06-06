"""Integration tests: vault lifecycle, bank config, reconciliation, and CLI ops.

Run: uv run pytest -m integration tests/sync/test_vault_lifecycle_integration.py
"""

from __future__ import annotations

import pytest

from .conftest import find_doc, find_mm, list_doc_paths, write

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("managed_vault")]


class TestBankConfig:
    """vault.toml is a complete bank config declaration: hash-gated, absent fields reset."""

    def test_bank_config_lifecycle(self, vault_path, cli, client):
        write(vault_path, "doc.md", "content")
        cli.sync_run()

        # Add vault.toml — config applied, hash stored
        write(vault_path, "vault.toml", '[documents]\nmission = "Extract decisions"\n')
        cli.sync_run()

        hash_file = vault_path / "_agy" / "bank_config_hash"
        assert hash_file.exists()
        first_hash = hash_file.read_text()

        # Modify vault.toml — config re-applied
        write(vault_path, "vault.toml", '[documents]\nmission = "Updated mission"\n')
        cli.sync_run()
        assert hash_file.read_text() != first_hash

        # No change — not re-applied (idempotent)
        mtime_before = hash_file.stat().st_mtime
        cli.sync_run()
        assert hash_file.stat().st_mtime == mtime_before

    def test_vault_toml_deletion_resets_config(self, vault_path, cli, client):
        """Deleting vault.toml sends all-null patch (resets to Hindsight defaults)."""
        write(vault_path, "doc.md", "content")
        cli.sync_run()

        write(vault_path, "vault.toml", '[documents]\nmission = "Custom"\n')
        cli.sync_run()

        hash_file = vault_path / "_agy" / "bank_config_hash"
        assert hash_file.exists()

        (vault_path / "vault.toml").unlink()
        cli.sync_run()

        assert not hash_file.exists()

    def test_removed_field_resets_to_default(self, vault_path, cli, client):
        """Removing a field from vault.toml sends null (resets to Hindsight default)."""
        write(vault_path, "doc.md", "content")
        cli.sync_run()

        write(
            vault_path,
            "vault.toml",
            '[documents]\nmission = "Custom"\nextraction_mode = "detailed"\n',
        )
        cli.sync_run()

        config = client._get("/config")["config"]
        assert config["retain_mission"] == "Custom"
        assert config["retain_extraction_mode"] == "detailed"

        write(vault_path, "vault.toml", '[documents]\nextraction_mode = "detailed"\n')
        cli.sync_run()

        config = client._get("/config")["config"]
        assert config["retain_mission"] is None
        assert config["retain_extraction_mode"] == "detailed"

    def test_unknown_vault_toml_fields_ignored(self, vault_path, cli, client):
        """Unknown fields are silently ignored — forward compatible."""
        write(vault_path, "doc.md", "content")
        write(
            vault_path,
            "vault.toml",
            '[documents]\nmission = "test"\nunknown_future_field = "ignored"\n'
            '\n[some_new_section]\nkey = "also ignored"\n',
        )
        cli.sync_run()

        assert (vault_path / "_agy" / "bank_config_hash").exists()
        assert "doc.md" in list_doc_paths(client)


class TestReconciliation:
    """Reconcile rebuilds state from bank, deletes remote orphans, persists scope hash."""

    def test_reconcile_after_state_loss(self, vault_path, cli, client):
        """Lost snapshot → reconcile leaves files pending → next sync re-pushes them."""
        write(vault_path, "design.md", "design notes")
        write(vault_path, "roadmap.md", "roadmap items")
        cli.sync_run()
        assert len(list_doc_paths(client)) == 2

        state_dir = vault_path / "_agy"
        for f in state_dir.iterdir():
            if f.suffix == ".json":
                f.unlink()

        cli.sync_reconcile()

        # Without prior snapshot, reconcile can't confirm content was pushed —
        # files appear pending until normal sync re-pushes them.
        diff_output = cli.sync_diff()
        assert "design.md" in diff_output
        assert "roadmap.md" in diff_output

        # Normal sync picks them up and converges
        cli.sync_run()
        diff_output = cli.sync_diff()
        assert "no changes" in diff_output

    def test_reconcile_deletes_orphans(self, vault_path, cli, client):
        """Remote docs not present locally are deleted during reconcile."""
        write(vault_path, "keep.md", "keeper")
        write(vault_path, "orphan.md", "will be orphaned")
        cli.sync_run()

        (vault_path / "orphan.md").unlink()
        state_dir = vault_path / "_agy"
        for f in state_dir.iterdir():
            if f.suffix == ".json":
                f.unlink()

        cli.sync_reconcile()

        paths = list_doc_paths(client)
        assert "keep.md" in paths
        assert "orphan.md" not in paths

    def test_reconcile_persists_scope_hash(self, vault_path, cli, client):
        """After reconcile, scope hash is persisted — next sync doesn't spuriously refresh."""
        write(vault_path, "projects/api/routes.md", "api")
        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 1')
        cli.sync_run()

        mm_before = find_mm(client, "projects/projects.rr.toml")
        assert mm_before is not None

        cli.sync_reconcile()

        diff_output = cli.sync_diff()
        assert "no changes" in diff_output or "projects.rr.toml" not in diff_output

    def test_reconcile_does_not_suppress_modified_file(self, vault_path, cli, client):
        """File modified after last push → reconcile keeps it pending → sync re-pushes."""
        write(vault_path, "notes.md", "version 1")
        cli.sync_run()
        assert "notes.md" in list_doc_paths(client)

        # Modify file — simulate failed retain by deleting snapshot so sync hasn't
        # recorded the new hash as pushed.
        write(vault_path, "notes.md", "version 2 — updated")
        state_dir = vault_path / "_agy"
        for f in state_dir.iterdir():
            if f.suffix == ".json":
                f.unlink()

        cli.sync_reconcile()

        # File should be pending (reconcile can't confirm v2 was pushed)
        diff_output = cli.sync_diff()
        assert "notes.md" in diff_output

        # Sync pushes the update
        cli.sync_run()
        diff_output = cli.sync_diff()
        assert "no changes" in diff_output


class TestPostReconcileProgression:
    """After reconcile, subsequent syncs correctly detect adds, modifies, and scope changes."""

    def test_clean_noop_after_reconcile(self, vault_path, cli, client):
        """Next sync after reconcile is a no-op when nothing changed."""
        write(vault_path, "docs/readme.md", "readme")
        write(vault_path, "docs/docs.rr.toml", 'source_query = "summarize"')
        cli.sync_run()

        cli.sync_reconcile()

        diff_output = cli.sync_diff()
        assert "no changes" in diff_output

    def test_new_file_detected_after_reconcile(self, vault_path, cli, client):
        """New files added after reconcile are correctly synced."""
        write(vault_path, "existing.md", "already here")
        cli.sync_run()
        cli.sync_reconcile()

        write(vault_path, "new.md", "fresh content")
        cli.sync_run()

        paths = list_doc_paths(client)
        assert "new.md" in paths

    def test_modified_file_detected_after_reconcile(self, vault_path, cli, client):
        """Modified files after reconcile are re-synced."""
        write(vault_path, "evolving.md", "version 1")
        cli.sync_run()
        cli.sync_reconcile()

        write(vault_path, "evolving.md", "version 2 with more detail")
        cli.sync_run()

        doc = find_doc(client, "evolving.md")
        assert doc is not None

    def test_new_reflection_after_reconcile(self, vault_path, cli, client):
        """New .rr.toml added after reconcile creates MM."""
        write(vault_path, "area/notes.md", "notes")
        cli.sync_run()
        cli.sync_reconcile()

        write(vault_path, "area/area.rr.toml", 'source_query = "summarize area"')
        cli.sync_run()

        mm = find_mm(client, "area/area.rr.toml")
        assert mm is not None
        assert mm.source_query == "summarize area"

    def test_new_directory_triggers_scope_refresh_after_reconcile(self, vault_path, cli, client):
        """New directory after reconcile triggers scope refresh on existing reflections."""
        write(vault_path, "projects/api/spec.md", "api spec")
        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 1')
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/web" not in mm.tags

        cli.sync_reconcile()

        write(vault_path, "projects/web/app.md", "web app")
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/web" in mm.tags


class TestVaultReRegistration:
    """Remove + re-add: full sync progression works (docs, reflections, scope refresh)."""

    def test_remove_and_readd_docs(self, vault_path, cli, client):
        """After remove + re-add, existing docs are re-synced and new ones detected."""
        write(vault_path, "kept.md", "survives removal")
        write(vault_path, "also-kept.md", "also survives")
        cli.sync_run()
        assert "kept.md" in list_doc_paths(client)

        cli.vault_remove()
        cli.vault_add(vault_path)

        cli.sync_run()
        paths = list_doc_paths(client)
        assert "kept.md" in paths
        assert "also-kept.md" in paths

        write(vault_path, "fresh.md", "added after re-register")
        cli.sync_run()
        assert "fresh.md" in list_doc_paths(client)

    def test_remove_and_readd_reflections(self, vault_path, cli, client):
        """After remove + re-add, reflections are recreated and scope works."""
        write(vault_path, "area/notes.md", "content")
        write(vault_path, "area/area.rr.toml", 'source_query = "summarize"\ndepth = 1')
        cli.sync_run()
        assert find_mm(client, "area/area.rr.toml") is not None

        cli.vault_remove()
        cli.vault_add(vault_path)
        cli.sync_run()

        mm = find_mm(client, "area/area.rr.toml")
        assert mm is not None
        assert "agy:scope::/area" in mm.tags

    def test_remove_readd_then_new_directory_expands_scope(self, vault_path, cli, client):
        """After remove + re-add, scope refresh still works for new directories."""
        write(vault_path, "projects/api/routes.md", "api")
        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 1')
        cli.sync_run()

        cli.vault_remove()
        cli.vault_add(vault_path)
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/web" not in mm.tags

        write(vault_path, "projects/web/index.md", "web app")
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/web" in mm.tags


class TestPauseResume:
    """Pausing suspends daemon sync; resuming picks up accumulated changes."""

    def test_pause_resume_workflow(self, vault_path, cli, client):
        write(vault_path, "initial.md", "already synced")
        cli.sync_run()
        assert "initial.md" in list_doc_paths(client)

        cli.sync_pause()
        cli.sync_resume()

        write(vault_path, "after-resume.md", "added after resume")
        cli.sync_run()
        assert "after-resume.md" in list_doc_paths(client)


class TestCLIOps:
    """CLI inspection commands: diff is read-only, status shows counts."""

    def test_diff_shows_pending_without_modifying_state(self, vault_path, cli, client):
        write(vault_path, "pending.md", "not yet synced")

        diff_output = cli.sync_diff()
        assert "pending.md" in diff_output

        # Calling diff again produces same result (state unchanged)
        diff_output2 = cli.sync_diff()
        assert "pending.md" in diff_output2

    def test_status_shows_synced_count(self, vault_path, cli, client):
        write(vault_path, "notes.md", "notes")
        write(vault_path, "todo.md", "tasks")
        cli.sync_run()

        status_output = cli.sync_stats()
        assert "2 synced" in status_output
