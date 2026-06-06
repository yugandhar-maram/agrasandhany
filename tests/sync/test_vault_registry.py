"""Tests for vault/registry.py — persistence boundaries and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from agy.sync.vault_registry import VaultRegistry


@pytest.fixture()
def registry(tmp_path: Path) -> VaultRegistry:
    return VaultRegistry(tmp_path / "vaults")


def test_roundtrip_register_find(registry: VaultRegistry, tmp_path: Path) -> None:
    vault_dir = tmp_path / "my-vault"
    vault_dir.mkdir()
    registered = registry.register("work", vault_dir)

    found = registry.find("work")
    assert found is not None
    assert found.name == registered.name
    assert found.path == vault_dir.resolve()


def test_duplicate_name_rejected(registry: VaultRegistry, tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    registry.register("same", tmp_path / "a")
    with pytest.raises(ValueError, match="already registered"):
        registry.register("same", tmp_path / "b")


def test_duplicate_path_rejected(registry: VaultRegistry, tmp_path: Path) -> None:
    d = tmp_path / "shared"
    d.mkdir()
    registry.register("first", d)
    with pytest.raises(ValueError, match="already registered"):
        registry.register("second", d)


def test_unregister_removes(registry: VaultRegistry, tmp_path: Path) -> None:
    d = tmp_path / "v"
    d.mkdir()
    registry.register("gone", d)
    registry.unregister("gone")
    assert registry.find("gone") is None


def test_nonexistent_path_rejected(registry: VaultRegistry, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a directory"):
        registry.register("good", tmp_path / "nope")


@pytest.mark.parametrize(
    "name",
    ["", "a" * 17, "Upper", "-leading", "trailing-", "has space", "special!char"],
)
def test_invalid_name_rejected(registry: VaultRegistry, tmp_path: Path, name: str) -> None:
    d = tmp_path / "v"
    d.mkdir(exist_ok=True)
    with pytest.raises(ValueError):
        registry.register(name, d)


def test_corrupt_file_graceful(tmp_path: Path) -> None:
    vaults_dir = tmp_path / "vaults"
    vaults_dir.mkdir()
    (vaults_dir / "bad.json").write_text("{{{not json")

    registry = VaultRegistry(vaults_dir)
    assert registry.load() == []
    assert registry.find("bad") is None
