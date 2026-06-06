"""Tests for reflection_refresh — staleness propagation and periodic maintenance."""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from agy.environment import Environment
from agy.hindsight.models import MentalModel, TriggerMode
from agy.sync.reflection_refresh import (
    _maintain_for_vault,
    _refresh_stale_for_vault,
)
from agy.sync.vault_registry import VaultConfig

# --- Helpers ---

_LEAF_SCOPES = ["agy:scope::/projects/backend"]
_MID_SCOPES = ["agy:scope::/projects", "agy:scope::/projects/backend"]
_ROOT_SCOPES = ["agy:scope::/", "agy:scope::/projects", "agy:scope::/projects/backend"]
_FRONTEND_SCOPES = ["agy:scope::/projects/frontend"]

_ENV = Environment.resolve()


def _now() -> datetime:
    return datetime.now(UTC)


def _mm(
    path: str,
    scopes: list[str],
    refreshed_at: datetime | None = None,
    *,
    trigger_mode: str = "delta",
    content: str | None = "generated content",
    refresh_after_consolidation: bool = True,
    exclude_mental_models: bool = False,
) -> MentalModel:
    ts = refreshed_at.isoformat() if refreshed_at else None
    return MentalModel(
        path=path,
        name=path.split("/")[-1],
        tags=scopes,
        trigger_mode=TriggerMode(trigger_mode),
        last_refreshed_at=ts,
        content=content,
        refresh_after_consolidation=refresh_after_consolidation,
        exclude_mental_models=exclude_mental_models,
    )


def _vault() -> VaultConfig:
    return VaultConfig(name="test-vault", path=Path("/tmp/vault"))


def _seeded_refresh_times(mms: list[MentalModel], **overrides: str) -> dict:
    """Build refresh_times pre-seeded (past first-tick), with optional overrides."""
    vault_times = {mm.path: mm.last_refreshed_at for mm in mms}
    vault_times.update(overrides)
    return {"test-vault": vault_times}


@contextmanager
def _patched_client(mms: list[MentalModel]) -> Generator[MagicMock]:
    with patch("agy.sync.reflection_refresh.HindsightClient") as MockClient:
        client = MockClient.return_value
        client.list_all_mental_models.return_value = mms
        yield client


# --- Staleness propagation (Job 1) ---


class TestStalePropagation:
    def test_refreshes_stale_parent(self):
        now = _now()
        source = _mm("projects/backend/child.rr.toml", _LEAF_SCOPES, now)
        dependent = _mm("overview.rr.toml", _MID_SCOPES, now - timedelta(hours=1))
        refresh_times = _seeded_refresh_times(
            [source, dependent],
            **{source.path: (now - timedelta(hours=2)).isoformat()},
        )

        with _patched_client([dependent, source]) as client:
            _refresh_stale_for_vault(_vault(), _ENV, refresh_times)

        client.refresh_mental_model.assert_called_once_with(dependent.path)

    def test_skips_non_stale_parent(self):
        now = _now()
        source = _mm("projects/backend/child.rr.toml", _LEAF_SCOPES, now)
        dependent = _mm("overview.rr.toml", _MID_SCOPES, now + timedelta(seconds=31))
        refresh_times = _seeded_refresh_times(
            [source, dependent],
            **{source.path: (now - timedelta(hours=1)).isoformat()},
        )

        with _patched_client([dependent, source]) as client:
            _refresh_stale_for_vault(_vault(), _ENV, refresh_times)

        client.refresh_mental_model.assert_not_called()

    def test_partial_failure_does_not_advance_state(self):
        now = _now()
        source = _mm("projects/backend/child.rr.toml", _LEAF_SCOPES, now)
        dependent = _mm("overview.rr.toml", _MID_SCOPES, now - timedelta(hours=1))
        old_source_ts = (now - timedelta(hours=2)).isoformat()
        refresh_times = _seeded_refresh_times(
            [source, dependent],
            **{source.path: old_source_ts},
        )

        with _patched_client([dependent, source]) as client:
            client.refresh_mental_model.side_effect = RuntimeError("fail")
            _refresh_stale_for_vault(_vault(), _ENV, refresh_times)

        assert refresh_times["test-vault"][source.path] == old_source_ts

    def test_success_advances_state(self):
        now = _now()
        source = _mm("projects/backend/child.rr.toml", _LEAF_SCOPES, now)
        dependent = _mm("overview.rr.toml", _MID_SCOPES, now - timedelta(hours=1))
        old_source_ts = (now - timedelta(hours=2)).isoformat()
        refresh_times = _seeded_refresh_times(
            [source, dependent],
            **{source.path: old_source_ts},
        )

        with _patched_client([dependent, source]):
            _refresh_stale_for_vault(_vault(), _ENV, refresh_times)

        assert refresh_times["test-vault"][source.path] == source.last_refreshed_at

    @pytest.mark.parametrize(
        ("path", "scopes", "kwargs"),
        [
            pytest.param(
                "projects/frontend/f.rr.toml", _FRONTEND_SCOPES, {}, id="no_scope_overlap"
            ),
            pytest.param(
                "overview.rr.toml",
                _MID_SCOPES,
                {"refresh_after_consolidation": False},
                id="refresh_after_consolidation_false",
            ),
            pytest.param(
                "overview.rr.toml",
                _MID_SCOPES,
                {"exclude_mental_models": True},
                id="exclude_mental_models",
            ),
        ],
    )
    def test_cascade_skipped(self, path, scopes, kwargs):
        now = _now()
        source = _mm("projects/backend/child.rr.toml", _LEAF_SCOPES, now)
        dependent = _mm(path, scopes, now - timedelta(hours=1), **kwargs)
        refresh_times = _seeded_refresh_times(
            [source, dependent],
            **{source.path: (now - timedelta(hours=1)).isoformat()},
        )

        with _patched_client([dependent, source]) as client:
            _refresh_stale_for_vault(_vault(), _ENV, refresh_times)

        client.refresh_mental_model.assert_not_called()

    def test_cascade_one_level_per_tick(self):
        now = _now()
        leaf = _mm("projects/backend/leaf.rr.toml", _LEAF_SCOPES, now)
        mid = _mm("projects/p.rr.toml", _MID_SCOPES, now - timedelta(hours=1))
        root = _mm("overview.rr.toml", _ROOT_SCOPES, now - timedelta(hours=2))
        refresh_times = _seeded_refresh_times(
            [leaf, mid, root],
            **{leaf.path: (now - timedelta(hours=3)).isoformat()},
        )

        with _patched_client([leaf, mid, root]) as client:
            _refresh_stale_for_vault(_vault(), _ENV, refresh_times)

        client.refresh_mental_model.assert_called_once_with(mid.path)

    def test_first_tick_seeds_baseline(self):
        now = _now()
        source = _mm("projects/backend/child.rr.toml", _LEAF_SCOPES, now)
        dependent = _mm("overview.rr.toml", _MID_SCOPES, now - timedelta(hours=1))
        refresh_times: dict[str, dict[str, str | None]] = {}

        with _patched_client([dependent, source]):
            _refresh_stale_for_vault(_vault(), _ENV, refresh_times)

        assert refresh_times["test-vault"][source.path] == source.last_refreshed_at
        assert refresh_times["test-vault"][dependent.path] == dependent.last_refreshed_at


# --- Periodic maintenance (Job 2) ---


class TestMaintenance:
    @pytest.mark.parametrize("content", [None, ""], ids=["none", "empty_string"])
    def test_reprocesses_mm_without_content(self, content):
        mm = _mm("overview.rr.toml", _LEAF_SCOPES, _now(), content=content)

        with _patched_client([mm]) as client:
            _maintain_for_vault(_vault(), _ENV, {})

        client.refresh_mental_model.assert_called_once_with(mm.path)

    def test_skips_mm_with_content_and_recent_refresh(self):
        mm = _mm("overview.rr.toml", _LEAF_SCOPES, _now(), trigger_mode="full")

        with _patched_client([mm]) as client:
            _maintain_for_vault(_vault(), _ENV, {})

        client.refresh_mental_model.assert_not_called()

    def test_skips_mm_with_content_but_no_last_refreshed_at(self):
        mm = _mm("overview.rr.toml", _LEAF_SCOPES, None, trigger_mode="full")

        with _patched_client([mm]) as client:
            _maintain_for_vault(_vault(), _ENV, {})

        client.refresh_mental_model.assert_not_called()
        client.clear_mental_model.assert_not_called()

    def test_refreshes_full_mode_past_threshold(self):
        mm = _mm("overview.rr.toml", _LEAF_SCOPES, _now() - timedelta(days=8), trigger_mode="full")

        with _patched_client([mm]) as client:
            _maintain_for_vault(_vault(), _ENV, {})

        client.refresh_mental_model.assert_called_once_with(mm.path)
        client.clear_mental_model.assert_not_called()

    def test_resynthesizes_delta_mode_past_threshold(self):
        mm = _mm("overview.rr.toml", _LEAF_SCOPES, _now() - timedelta(days=8), trigger_mode="delta")

        with _patched_client([mm]) as client:
            call_order: list[str] = []
            client.clear_mental_model.side_effect = lambda p: call_order.append("clear")
            client.refresh_mental_model.side_effect = lambda p: call_order.append("refresh")
            _maintain_for_vault(_vault(), _ENV, {})

        assert call_order == ["clear", "refresh"]

    def test_reprocess_throttled_within_interval(self):
        mm = _mm("overview.rr.toml", _LEAF_SCOPES, _now(), content=None)
        last_attempted = {"test-vault": {"overview.rr.toml": time.time()}}

        with _patched_client([mm]) as client:
            _maintain_for_vault(_vault(), _ENV, last_attempted)

        client.refresh_mental_model.assert_not_called()

    def test_single_failure_does_not_abort(self):
        mm_a = _mm("a.rr.toml", _LEAF_SCOPES, _now(), content=None)
        mm_b = _mm("b.rr.toml", _LEAF_SCOPES, _now(), content=None)

        def side_effect(path):
            if path == "a.rr.toml":
                raise RuntimeError("fail")

        with _patched_client([mm_a, mm_b]) as client:
            client.refresh_mental_model.side_effect = side_effect
            _maintain_for_vault(_vault(), _ENV, {})

        assert client.refresh_mental_model.call_count == 2

    def test_resynthesize_bottom_up_ordering(self):
        old = _now() - timedelta(days=8)
        leaf = _mm("projects/backend/leaf.rr.toml", _LEAF_SCOPES, old, trigger_mode="delta")
        root = _mm("overview.rr.toml", _ROOT_SCOPES, old, trigger_mode="delta")
        call_order: list[str] = []

        with _patched_client([root, leaf]) as client:
            client.refresh_mental_model.side_effect = lambda p: call_order.append(p)
            _maintain_for_vault(_vault(), _ENV, {})

        assert call_order == [leaf.path, root.path]

    def test_resynthesize_partial_failure_clear_succeeds_refresh_fails(self):
        mm = _mm("overview.rr.toml", _LEAF_SCOPES, _now() - timedelta(days=8), trigger_mode="delta")

        with _patched_client([mm]) as client:
            client.refresh_mental_model.side_effect = RuntimeError("LLM down")
            _maintain_for_vault(_vault(), _ENV, {})

        client.clear_mental_model.assert_called_once_with(mm.path)
        client.refresh_mental_model.assert_called_once_with(mm.path)
