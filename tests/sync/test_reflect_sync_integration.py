"""Integration tests: reflection sync user journeys via CLI.

Run: uv run pytest -m integration tests/sync/test_reflect_sync_integration.py
"""

from __future__ import annotations

import pytest

from .conftest import find_mm, write

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("managed_vault")]


class TestReflectionLifecycle:
    """Full CRUD lifecycle: create, edit, move (delete+create), and delete reflections."""

    def test_full_reflection_lifecycle(self, vault_path, cli, client):
        write(vault_path, "projects/readme.md", "Project overview")
        write(vault_path, "projects/api/spec.md", "API specification")
        cli.sync_run()

        # Create reflection
        write(
            vault_path,
            "projects/projects.rr.toml",
            'source_query = "What are the key project decisions?"',
        )
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert mm is not None
        assert mm.name == "projects"
        assert mm.source_query == "What are the key project decisions?"
        assert "agy:scope::/projects" in mm.tags

        # Modify reflection
        write(
            vault_path,
            "projects/projects.rr.toml",
            'source_query = "Summarize architecture and API design"',
        )
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert mm.source_query == "Summarize architecture and API design"

        # Delete reflection
        (vault_path / "projects/projects.rr.toml").unlink()
        cli.sync_run()

        assert find_mm(client, "projects/projects.rr.toml") is None

    def test_reflection_rename_is_delete_plus_create(self, vault_path, cli, client):
        """Moving a reflection to another dir = delete old MM + create new (name/scope change)."""
        write(vault_path, "area-a/doc.md", "content")
        write(vault_path, "area-b/doc.md", "content b")
        cli.sync_run()

        write(vault_path, "area-a/area-a.rr.toml", 'source_query = "summarize area A"')
        cli.sync_run()
        assert find_mm(client, "area-a/area-a.rr.toml") is not None

        (vault_path / "area-a/area-a.rr.toml").rename(vault_path / "area-b/area-a.rr.toml")
        cli.sync_run()

        assert find_mm(client, "area-a/area-a.rr.toml") is None
        mm = find_mm(client, "area-b/area-a.rr.toml")
        assert mm is not None
        assert "agy:scope::/area-b" in mm.tags


class TestReflectionDepthScoping:
    """Trigger payload serialization boundary: depth → tag_groups → API.

    A serialization bug (wrong match mode, missing exclusion groups) would produce MMs
    that never refresh or refresh on wrong scopes — not catchable by unit tests alone.
    """

    def test_depth_controls_scope_tags(self, vault_path, cli, client):
        write(vault_path, "projects/api/routes.md", "api routes")
        write(vault_path, "projects/api/internal/helpers.md", "helper functions")
        write(vault_path, "projects/web/index.md", "web app")
        cli.sync_run()

        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 1')
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects" in mm.tags
        assert "agy:scope::/projects/api" in mm.tags
        assert "agy:scope::/projects/web" in mm.tags
        assert "agy:scope::/projects/api/internal" not in mm.tags

        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 2')
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/api/internal" in mm.tags

        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 0')
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert mm.tags == ["agy:scope::/projects"]


class TestReflectionValidation:
    """Invalid .rr.toml files are skipped (not destructive). Valid ones in same batch still sync."""

    def test_invalid_reflections_skipped(self, vault_path, cli, client):
        write(vault_path, "doc.md", "content")
        cli.sync_run()

        write(vault_path, "bad.rr.toml", "this is [[[ not valid toml")
        write(vault_path, "no_source_query.rr.toml", 'mode = "delta"')
        write(vault_path, "good.rr.toml", 'source_query = "valid query"')
        cli.sync_run()

        assert find_mm(client, "bad.rr.toml") is None
        assert find_mm(client, "no_source_query.rr.toml") is not None  # vault default applies
        assert find_mm(client, "good.rr.toml") is not None

    def test_fixed_reflection_syncs_on_next_cycle(self, vault_path, cli, client):
        """After fixing an invalid .rr.toml, next sync creates the MM."""
        write(vault_path, "doc.md", "x")
        cli.sync_run()

        write(vault_path, "broken.rr.toml", "not valid toml [[[")
        cli.sync_run()
        assert find_mm(client, "broken.rr.toml") is None

        write(vault_path, "broken.rr.toml", 'source_query = "now valid"')
        cli.sync_run()
        assert find_mm(client, "broken.rr.toml") is not None


class TestScopeRefresh:
    """Scope tags auto-expand/contract when directory structure changes (without .rr.toml edits)."""

    def test_new_directory_expands_scope(self, vault_path, cli, client):
        """Adding a doc in a new subdir expands the reflection's scope tags."""
        write(vault_path, "projects/api/routes.md", "api routes")
        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 1')
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects" in mm.tags
        assert "agy:scope::/projects/api" in mm.tags
        assert "agy:scope::/projects/web" not in mm.tags

        # Add a doc in a new directory — .rr.toml unchanged
        write(vault_path, "projects/web/index.md", "web app")
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/web" in mm.tags

    def test_removed_directory_contracts_scope(self, vault_path, cli, client):
        """Removing last doc in a subdir contracts the reflection's scope tags."""
        write(vault_path, "projects/api/routes.md", "api routes")
        write(vault_path, "projects/web/index.md", "web app")
        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 1')
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/web" in mm.tags

        # Remove last file in web/ — directory disappears
        (vault_path / "projects/web/index.md").unlink()
        cli.sync_run()

        mm = find_mm(client, "projects/projects.rr.toml")
        assert "agy:scope::/projects/web" not in mm.tags

    def test_underscore_dir_does_not_trigger_scope_refresh(self, vault_path, cli, client):
        """Adding files in underscore dirs doesn't trigger spurious scope refresh."""
        write(vault_path, "projects/readme.md", "project overview")
        write(vault_path, "projects/projects.rr.toml", 'source_query = "overview"\ndepth = 0')
        cli.sync_run()

        mm_before = find_mm(client, "projects/projects.rr.toml")

        write(vault_path, "projects/_scratch/tmp.md", "scratch content")
        cli.sync_run()

        mm_after = find_mm(client, "projects/projects.rr.toml")
        assert mm_after.tags == mm_before.tags


class TestScopeRefreshConvergence:
    """Scope refresh converges even when reflections are deleted in the same cycle."""

    def test_delete_reflection_plus_dir_change_converges(self, vault_path, cli, client):
        """Deleting a reflection while directory structure changes doesn't cause infinite loop."""
        write(vault_path, "area/doc.md", "content in area")
        write(vault_path, "area/area.rr.toml", 'source_query = "summarize area"\ndepth = 1')
        write(vault_path, "other/other.rr.toml", 'source_query = "summarize other"\ndepth = 1')
        write(vault_path, "other/stuff.md", "other content")
        cli.sync_run()

        assert find_mm(client, "area/area.rr.toml") is not None
        assert find_mm(client, "other/other.rr.toml") is not None

        # Simultaneously: delete a reflection AND change directory structure
        (vault_path / "area/area.rr.toml").unlink()
        write(vault_path, "area/sub/new-doc.md", "new subdir doc")
        cli.sync_run()

        # Deleted reflection is gone
        assert find_mm(client, "area/area.rr.toml") is None
        # Surviving reflection picked up the dir change
        mm = find_mm(client, "other/other.rr.toml")
        assert mm is not None

        # Second cycle is stable (no infinite retry loop)
        cli.sync_run()
        diff_output = cli.sync_diff()
        assert "no changes" in diff_output
