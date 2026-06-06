"""Tests for actions — planning and execution of doc/reflect sync actions."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agy.hindsight.models import (
    PatchDocTagsRequest,
    RetainDocRequest,
    UpsertMMRequest,
)
from agy.sync.actions import (
    DeleteDocAction,
    DeleteReflectAction,
    PatchDocAction,
    RenameDocAction,
    RetainDocAction,
    UpsertReflectAction,
    execute_doc_actions,
    execute_reflect_actions,
    plan_doc_actions,
    plan_reflect_actions,
)
from agy.sync.reflection_config import ReflectionConfig, Trigger
from agy.sync.snapshot import Diff
from agy.sync.vault_settings import VaultSettings


def _write(vault: Path, rel_path: str, content: str = "hello") -> None:
    full = vault / rel_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")


def _make_reflect_config() -> ReflectionConfig:
    return ReflectionConfig(
        name="test_reflect",
        source_query="summarize",
        tags=["agy:scope::/"],
        trigger=Trigger(mode="full", fact_types=["world"]),
    )


# --- plan_doc_actions ---


def test_plan_doc_all_categories_with_ordering(tmp_path) -> None:
    _write(tmp_path, "projects/added.md", "new content")
    _write(tmp_path, "renamed.md", "data")
    _write(tmp_path, "sub/patched.md")
    diff = Diff(
        deleted=["del.md"],
        renamed=[("old.md", "renamed.md")],
        added=["projects/added.md"],
        patched=["sub/patched.md"],
    )

    actions, unresolved = plan_doc_actions(diff, tmp_path, VaultSettings())

    assert unresolved == []
    types = [type(a) for a in actions]
    assert types == [DeleteDocAction, RenameDocAction, RetainDocAction, PatchDocAction]

    assert actions[0].rel_path == "del.md"
    assert actions[1].old_path == "old.md"
    assert actions[1].rel_path == "renamed.md"
    assert actions[2].content == "new content"
    assert actions[2].tags == ["agy:scope::/projects"]
    assert actions[3].tags == ["agy:scope::/sub"]


def test_plan_doc_unreadable_added(tmp_path) -> None:
    actions, unresolved = plan_doc_actions(Diff(added=["missing.md"]), tmp_path, VaultSettings())
    assert actions == []
    assert unresolved == ["missing.md"]


# --- plan_reflect_actions ---


@pytest.mark.parametrize(
    "diff_kwargs,refresh",
    [
        ({"added": ["r.rr.toml"]}, False),
        ({"modified": ["r.rr.toml"]}, True),
    ],
)
def test_plan_reflect_upsert(tmp_path, diff_kwargs: dict, refresh: bool) -> None:
    _write(tmp_path, "r.rr.toml", 'source_query = "q"\n')
    actions, unresolved = plan_reflect_actions(Diff(**diff_kwargs), tmp_path, None, VaultSettings())
    assert len(actions) == 1
    assert isinstance(actions[0], UpsertReflectAction)
    assert actions[0].refresh is refresh
    assert unresolved == []


def test_plan_reflect_renamed_produces_delete_then_upsert(tmp_path) -> None:
    _write(tmp_path, "new.rr.toml", 'source_query = "test"\n')
    actions, _ = plan_reflect_actions(
        Diff(renamed=[("old.rr.toml", "new.rr.toml")]), tmp_path, None, VaultSettings()
    )
    assert len(actions) == 2
    assert isinstance(actions[0], DeleteReflectAction)
    assert actions[0].rel_path == "old.rr.toml"
    assert isinstance(actions[1], UpsertReflectAction)
    assert actions[1].refresh is False


def test_plan_reflect_unreadable(tmp_path) -> None:
    actions, unresolved = plan_reflect_actions(
        Diff(added=["missing.rr.toml"]), tmp_path, None, VaultSettings()
    )
    assert actions == []
    assert unresolved == ["missing.rr.toml"]


# --- execute_doc_actions: dispatch ---


def test_execute_doc_retain_calls_retain_doc() -> None:
    client = MagicMock()
    action = RetainDocAction(rel_path="dir/a.md", content="body", tags=["agy:scope::/dir"])
    execute_doc_actions([action], client)

    client.retain_doc.assert_called_once()
    req = client.retain_doc.call_args[0][0]
    assert isinstance(req, RetainDocRequest)
    assert req.path == "dir/a.md"
    assert req.content == "body"
    assert req.tags == ["agy:scope::/dir"]


def test_execute_doc_patch_calls_patch_doc_tags() -> None:
    client = MagicMock()
    action = PatchDocAction(rel_path="x.md", tags=["agy:scope::/"])
    execute_doc_actions([action], client)

    client.patch_doc_tags.assert_called_once()
    req = client.patch_doc_tags.call_args[0][0]
    assert isinstance(req, PatchDocTagsRequest)
    assert req.path == "x.md"
    assert req.tags == ["agy:scope::/"]


def test_execute_doc_rename_calls_rename_doc() -> None:
    client = MagicMock()
    action = RenameDocAction(old_path="old.md", rel_path="new.md", tags=["t"])
    execute_doc_actions([action], client)

    client.rename_doc.assert_called_once_with("old.md", "new.md", ["t"])


# --- execute_reflect_actions: dispatch ---


def test_execute_reflect_insert_calls_upsert_without_refresh() -> None:
    client = MagicMock()
    config = _make_reflect_config()
    action = UpsertReflectAction(rel_path="r.rr.toml", config=config, refresh=False)
    execute_reflect_actions([action], client)

    client.upsert_mental_model.assert_called_once()
    req = client.upsert_mental_model.call_args[0][0]
    assert isinstance(req, UpsertMMRequest)
    assert req.path == "r.rr.toml"
    assert req.name == "test_reflect"
    assert req.source_query == "summarize"
    assert req.tags == ["agy:scope::/"]
    assert req.trigger["mode"] == "full"
    assert client.upsert_mental_model.call_args[1]["refresh"] is False


def test_execute_reflect_update_calls_upsert_with_refresh() -> None:
    client = MagicMock()
    config = _make_reflect_config()
    action = UpsertReflectAction(rel_path="r.rr.toml", config=config, refresh=True)
    execute_reflect_actions([action], client)

    client.upsert_mental_model.assert_called_once()
    req = client.upsert_mental_model.call_args[0][0]
    assert isinstance(req, UpsertMMRequest)
    assert req.path == "r.rr.toml"
    assert client.upsert_mental_model.call_args[1]["refresh"] is True


# --- Failure handling ---


def test_execute_doc_rename_failure_includes_old_path() -> None:
    client = MagicMock()
    client.rename_doc.side_effect = RuntimeError("timeout")
    actions = [RenameDocAction(old_path="old.md", rel_path="new.md", tags=["t"])]
    result = execute_doc_actions(actions, client)
    assert "new.md" in result.failed
    assert "old.md" in result.failed


def test_execute_doc_partial_failure() -> None:
    client = MagicMock()
    client.delete_doc.side_effect = [None, RuntimeError("fail"), None]
    actions = [
        DeleteDocAction(rel_path="a.md"),
        DeleteDocAction(rel_path="b.md"),
        DeleteDocAction(rel_path="c.md"),
    ]
    result = execute_doc_actions(actions, client)
    assert result.succeeded == ["a.md", "c.md"]
    assert result.failed == ["b.md"]


def test_execute_reflect_upsert_failure() -> None:
    client = MagicMock()
    client.upsert_mental_model.side_effect = RuntimeError("timeout")
    config = _make_reflect_config()
    action = UpsertReflectAction(rel_path="r.rr.toml", config=config, refresh=True)
    result = execute_reflect_actions([action], client)

    client.upsert_mental_model.assert_called_once()
    assert result.failed == ["r.rr.toml"]
    assert result.succeeded == []
