"""Tests for import_reflections job — writing reflection content as .rr.md files."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from agy.environment import Environment
from agy.hindsight.models import MentalModel
from agy.sync.reflection_import import _import_reflections_for_vault
from agy.sync.vault_registry import VaultConfig

# --- Helpers ---


@pytest.fixture
def env() -> Environment:
    return Environment.resolve()


def _vault(tmp_path: Path) -> VaultConfig:
    return VaultConfig(name="test-vault", path=tmp_path)


def _mm(path: str, content: str | None, refreshed_at: datetime | None = None) -> MentalModel:
    ts = refreshed_at.isoformat() if refreshed_at else None
    return MentalModel(path=path, name=path, tags=[], content=content, last_refreshed_at=ts)


@contextmanager
def _patched_client(mms: list[MentalModel]) -> Generator[MagicMock]:
    with patch("agy.sync.reflection_import.HindsightClient") as MockClient:
        client = MockClient.return_value
        client.list_all_mental_models.return_value = mms
        yield client


# --- Tests ---


def test_writes_rr_md_for_finalized_mm(tmp_path: Path, env: Environment):
    content = "# Summary\nThis is the overview of the backend project scope."
    mm = _mm("projects/overview.rr.toml", content, datetime.now(UTC))

    with _patched_client([mm]):
        _import_reflections_for_vault(_vault(tmp_path), env)

    md_path = tmp_path / "projects" / "overview.rr.md"
    assert md_path.exists()
    assert md_path.read_text() == content


@pytest.mark.parametrize(
    "content",
    [
        "Generating content for this mental model...",
        None,
        "Too short.",
    ],
)
def test_skips_unimportable_content(tmp_path: Path, env: Environment, content: str | None):
    mm = _mm("overview.rr.toml", content, datetime.now(UTC))

    with _patched_client([mm]):
        _import_reflections_for_vault(_vault(tmp_path), env)

    assert not (tmp_path / "overview.rr.md").exists()


def test_skips_when_file_is_newer_than_refresh(tmp_path: Path, env: Environment):
    content = "This reflection summarizes the backend project memories and context."
    md_path = tmp_path / "overview.rr.md"
    md_path.write_text(content)
    mm = _mm("overview.rr.toml", content, datetime.now(UTC) - timedelta(hours=1))

    with _patched_client([mm]):
        _import_reflections_for_vault(_vault(tmp_path), env)

    assert md_path.read_text() == content


def test_overwrites_when_refresh_is_newer_than_file(tmp_path: Path, env: Environment):
    md_path = tmp_path / "overview.rr.md"
    md_path.write_text("old content that is long enough to pass the threshold check")
    new_content = "Updated reflection summarizing the backend project memories now."
    mm = _mm("overview.rr.toml", new_content, datetime.now(UTC) + timedelta(seconds=5))

    with _patched_client([mm]):
        _import_reflections_for_vault(_vault(tmp_path), env)

    assert md_path.read_text() == new_content


def test_removes_orphaned(tmp_path: Path, env: Environment):
    orphan = tmp_path / "old" / "removed.rr.md"
    orphan.parent.mkdir(parents=True)
    orphan.write_text("stale")

    kept = tmp_path / "active.rr.md"
    kept.write_text("still active")

    mm = _mm("active.rr.toml", None)

    with _patched_client([mm]):
        _import_reflections_for_vault(_vault(tmp_path), env)

    assert not orphan.exists()
    assert kept.exists()


def test_single_mm_failure_does_not_abort(tmp_path: Path, env: Environment):
    content_a = "Reflection content for module A that is long enough to export."
    content_b = "Reflection content for module B that is long enough to export."
    mm_a = _mm("a.rr.toml", content_a, datetime.now(UTC))
    mm_b = _mm("b.rr.toml", content_b, datetime.now(UTC))

    with patch("agy.sync.reflection_import.HindsightClient") as MockClient:
        client = MockClient.return_value
        client.list_all_mental_models.return_value = [mm_a, mm_b]
        original_write = Path.write_text

        def failing_write(self, content, *args, **kwargs):
            if "a.rr" in str(self):
                raise OSError("disk full")
            return original_write(self, content, *args, **kwargs)

        with patch.object(Path, "write_text", failing_write):
            _import_reflections_for_vault(_vault(tmp_path), env)

    assert (tmp_path / "b.rr.md").exists()


def test_skips_when_no_refresh_timestamp(tmp_path: Path, env: Environment):
    """Missing refresh timestamp means content isn't ready — skip."""
    content = "Reflection content with no refresh timestamp that is long enough."
    mm = _mm("overview.rr.toml", content, refreshed_at=None)

    with _patched_client([mm]):
        _import_reflections_for_vault(_vault(tmp_path), env)

    assert not (tmp_path / "overview.rr.md").exists()
