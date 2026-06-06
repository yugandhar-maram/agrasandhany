"""Tests for vault_settings — config parsing, validation, and bank config extraction."""

from __future__ import annotations

from pathlib import Path

import pytest

from agy.sync.vault_settings import (
    VaultSettings,
    extract_bank_config,
    load_vault_settings,
)


def _write_vault_toml(vault_path: Path, content: str) -> None:
    (vault_path / "vault.toml").write_text(content, encoding="utf-8")


# --- load_vault_settings ---


def test_missing_config_returns_defaults(tmp_path) -> None:
    result = load_vault_settings(tmp_path)
    assert result == VaultSettings()


def test_corrupt_config_returns_defaults(tmp_path) -> None:
    _write_vault_toml(tmp_path, "\x00\x01not valid toml{{{")
    result = load_vault_settings(tmp_path)
    assert result == VaultSettings()


def test_valid_config_parsed(tmp_path) -> None:
    _write_vault_toml(tmp_path, "sync_interval = 120\ndoc_sync_batch_limit = 8\n")
    result = load_vault_settings(tmp_path)
    assert result.sync_interval == 120
    assert result.doc_sync_batch_limit == 8


@pytest.mark.parametrize(
    "field,value,expected_field,expected_value",
    [
        ("sync_interval", -10, "sync_interval", 300),
        ("sync_interval", "true", "sync_interval", 300),
        ("doc_sync_batch_limit", 0, "doc_sync_batch_limit", 10),
        ("doc_sync_batch_limit", -1, "doc_sync_batch_limit", 10),
    ],
)
def test_invalid_int_fields_fallback_to_default(
    tmp_path, field: str, value, expected_field: str, expected_value: int
) -> None:
    _write_vault_toml(tmp_path, f"{field} = {value}\n")
    result = load_vault_settings(tmp_path)
    assert getattr(result, expected_field) == expected_value


def test_bool_as_batch_limit_rejected(tmp_path) -> None:
    _write_vault_toml(tmp_path, "doc_sync_batch_limit = false\n")
    result = load_vault_settings(tmp_path)
    assert result.doc_sync_batch_limit == 10


def test_reflection_defaults_section_forwarded(tmp_path) -> None:
    _write_vault_toml(
        tmp_path,
        '[reflections.defaults]\nmode = "delta"\ndepth = 2\n',
    )
    result = load_vault_settings(tmp_path)
    assert result.reflection_defaults.mode == "delta"
    assert result.reflection_defaults.depth == 2


# --- metadata ---


@pytest.mark.parametrize(
    "toml,expected",
    [
        (
            '[metadata]\nuser = "alice"\nsource = "obsidian-vault"\n',
            {"user": "alice", "source": "obsidian-vault"},
        ),
        ("sync_interval = 120\n", {}),
        ('[metadata]\nuser = "alice"\ncount = 5\n', {"user": "alice"}),
        ('metadata = "oops"\n', {}),
    ],
    ids=["table_parsed", "missing", "non_string_skipped", "not_a_table"],
)
def test_metadata_resolution(tmp_path, toml: str, expected: dict) -> None:
    _write_vault_toml(tmp_path, toml)
    result = load_vault_settings(tmp_path)
    assert result.metadata == expected


# --- extract_bank_config ---


def test_extract_bank_config_missing_file(tmp_path) -> None:
    result = extract_bank_config(tmp_path)
    assert result == {}


def test_extract_bank_config_only_set_fields(tmp_path) -> None:
    _write_vault_toml(tmp_path, '[documents]\nmission = "test mission"\n')
    result = extract_bank_config(tmp_path)
    assert result == {"retain_mission": "test mission"}


def test_extract_bank_config_multiple_sections(tmp_path) -> None:
    _write_vault_toml(
        tmp_path,
        (
            "[documents]\n"
            'mission = "doc mission"\n'
            'extraction_mode = "concise"\n'
            "\n"
            "[observations]\n"
            "enabled = true\n"
        ),
    )
    result = extract_bank_config(tmp_path)
    assert result == {
        "retain_mission": "doc mission",
        "retain_extraction_mode": "concise",
        "enable_observations": True,
    }
