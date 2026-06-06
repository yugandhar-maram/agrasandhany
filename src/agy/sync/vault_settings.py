"""Per-vault settings — sync tuning and vault.toml parsing."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from agy.sync.reflection_config import (
    ReflectionDefaults,
    load_reflection_defaults,
    read_toml,
    reflection_fields_block,
)

log = logging.getLogger(__name__)

# --- Constants ---

_VAULT_CONFIG = "vault.toml"
_DEFAULT_SYNC_INTERVAL = 300
_DEFAULT_DOC_SYNC_BATCH_LIMIT = 10


# --- Types ---


@dataclass(frozen=True, slots=True)
class VaultSettings:
    sync_interval: int = _DEFAULT_SYNC_INTERVAL
    doc_sync_batch_limit: int = _DEFAULT_DOC_SYNC_BATCH_LIMIT
    reflection_defaults: ReflectionDefaults = field(default_factory=ReflectionDefaults)
    metadata: dict[str, str] = field(default_factory=dict)


# --- Public API ---


def vault_config_path(vault_path: Path) -> Path:
    return vault_path / _VAULT_CONFIG


def load_vault_settings(vault_path: Path) -> VaultSettings:
    """Load vault.toml from vault root. Returns defaults if missing or invalid."""
    log.debug("load_vault_settings vault_path=%s", vault_path)
    raw = _load_raw(vault_path)
    if not raw:
        return VaultSettings()
    try:
        refl_defaults_raw = raw.get("reflections", {}).get("defaults", {})
        reflection_defaults = load_reflection_defaults(refl_defaults_raw)
        sync_interval = _resolved_sync_interval(raw)
        doc_sync_batch_limit = _resolved_doc_sync_batch_limit(raw)
        metadata = _resolved_metadata(raw)
        settings = VaultSettings(
            sync_interval=sync_interval,
            doc_sync_batch_limit=doc_sync_batch_limit,
            reflection_defaults=reflection_defaults,
            metadata=metadata,
        )
        log.debug("load_vault_settings resolved: %s", settings)
        return settings
    except Exception as e:
        log.warning("Failed to parse %s, using defaults: %s", _VAULT_CONFIG, e)
        return VaultSettings()


def extract_bank_config(vault_path: Path) -> dict[str, object]:
    """Return explicitly-set bank config fields from vault.toml."""
    raw = _load_raw(vault_path) or {}

    kwargs: dict[str, object] = {}
    for section, fields in _BANK_FIELD_MAP.items():
        section_data = raw.get(section, {})
        for toml_key, api_key in fields.items():
            if toml_key in section_data:
                kwargs[api_key] = section_data[toml_key]
    return kwargs


def render_vault_config_template() -> str:
    """Generate a vault.toml template with all options commented out."""
    return f"""\
# Uncomment and edit to override defaults.
# See: docs/configuration.md for full reference.

# sync_interval = {_DEFAULT_SYNC_INTERVAL}         # seconds between sync cycles

# key=value string pairs
# attached to every doc (and used in extraction)
[metadata]
# user = "alice"

[documents]
# mission = "..."
# extraction_mode = "concise"  # "concise", "verbose", "verbatim", "chunks", or "custom"
# custom_instructions = "..."  # requires extraction_mode = "custom"

[observations]
# enabled = true
# mission = "..."

[reflections]
# mission = "..."

[reflections.defaults]
{reflection_fields_block()}

"""


# --- Internal helpers ---


def _load_raw(vault_path: Path) -> dict | None:
    return read_toml(vault_config_path(vault_path))


_BANK_FIELD_MAP: dict[str, dict[str, str]] = {
    "documents": {
        "mission": "retain_mission",
        "extraction_mode": "retain_extraction_mode",
        "custom_instructions": "retain_custom_instructions",
    },
    "observations": {
        "enabled": "enable_observations",
        "mission": "observations_mission",
    },
    "reflections": {
        "mission": "reflect_mission",
    },
}


# --- Resolvers ---


def _resolved_int(value: object, field_name: str, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        log.warning("'%s' must be an integer in %s, ignoring", field_name, _VAULT_CONFIG)
        return default
    return value


def _resolved_sync_interval(raw: dict) -> int:
    value = raw.get("sync_interval")
    result = _resolved_int(value, "sync_interval", _DEFAULT_SYNC_INTERVAL)
    if result < 0:
        log.warning("sync_interval must be non-negative in %s, ignoring", _VAULT_CONFIG)
        return _DEFAULT_SYNC_INTERVAL
    return result


def _resolved_doc_sync_batch_limit(raw: dict) -> int:
    value = raw.get("doc_sync_batch_limit")
    result = _resolved_int(value, "doc_sync_batch_limit", _DEFAULT_DOC_SYNC_BATCH_LIMIT)
    if result < 1:
        log.warning("doc_sync_batch_limit must be >= 1 in %s, ignoring", _VAULT_CONFIG)
        return _DEFAULT_DOC_SYNC_BATCH_LIMIT
    return result


def _resolved_metadata(raw: dict) -> dict[str, str]:
    value = raw.get("metadata")
    if value is None:
        return {}
    if not isinstance(value, dict):
        log.warning("'metadata' must be a table in %s, ignoring", _VAULT_CONFIG)
        return {}
    resolved: dict[str, str] = {}
    for key, val in value.items():
        if isinstance(val, str):
            resolved[key] = val
        else:
            log.warning(
                "metadata value for '%s' must be a string in %s, skipping", key, _VAULT_CONFIG
            )
    return resolved
