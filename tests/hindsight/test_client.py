"""Unit tests for HindsightClient — edge cases not covered by integration tests."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from agy.hindsight._helpers import _parse_document, _parse_mental_model
from agy.hindsight.client import HindsightClient
from agy.hindsight.models import (
    RecallRequest,
    RetainDocRequest,
    UpdateBankConfigRequest,
    UpsertMMRequest,
)


@pytest.fixture
def client():
    return HindsightClient("http://127.0.0.1:9443", "test-bank")


@patch("agy.hindsight.client.HindsightClient._resolve_doc_uuid", return_value=None)
@patch("agy.hindsight.client.HindsightClient._post")
def test_caller_path_tags_dropped(mock_post, mock_resolve, client):
    req = RetainDocRequest(
        path="notes/a.md", content="x", tags=["agy:path::/evil.md", "agy:ns::/notes"]
    )
    client.retain_doc(req)

    item = mock_post.call_args.kwargs["json"]["items"][0]
    wire_tags = item["tags"]
    assert "agy:path::/evil.md" not in wire_tags
    assert wire_tags[0] == "agy:path::/notes/a.md"
    assert "agy:ns::/notes" in wire_tags
    assert "agy:path::/evil.md" not in item["observation_scopes"][0]


@patch("agy.hindsight.client.HindsightClient._resolve_doc_uuid", return_value=None)
@patch("agy.hindsight.client.HindsightClient._post")
def test_duplicate_tags_removed(mock_post, mock_resolve, client):
    req = RetainDocRequest(path="a.md", content="x", tags=["t1", "t1", "t2"])
    client.retain_doc(req)

    wire_tags = mock_post.call_args.kwargs["json"]["items"][0]["tags"]
    assert wire_tags == ["agy:path::/a.md", "t1", "t2"]


class TestRenameDocIdempotency:
    """rename_doc converges when server already applied the rename (timeout scenario)."""

    @patch("agy.hindsight.client.HindsightClient._patch")
    @patch("agy.hindsight.client.HindsightClient._resolve_doc_uuid")
    def test_old_path_found_normal_rename(self, mock_resolve, mock_patch, client):
        mock_resolve.return_value = "uuid-1"
        client.rename_doc("a.md", "b.md", ["agy:scope::/"])
        mock_patch.assert_called_once()
        assert mock_patch.call_args.kwargs["json"]["tags"][0] == "agy:path::/b.md"

    @patch("agy.hindsight.client.HindsightClient._patch")
    @patch("agy.hindsight.client.HindsightClient._resolve_doc_uuid")
    def test_already_at_new_path_patches_tags(self, mock_resolve, mock_patch, client):
        """Server already renamed (timeout on prior call) — patches tags to ensure consistency."""
        mock_resolve.side_effect = [None, "uuid-1"]  # old=None, new=found
        client.rename_doc("a.md", "b.md", ["agy:scope::/"])
        mock_patch.assert_called_once()
        assert mock_patch.call_args.kwargs["json"]["tags"][0] == "agy:path::/b.md"

    @patch("agy.hindsight.client.HindsightClient._resolve_doc_uuid")
    def test_neither_path_found_raises(self, mock_resolve, client):
        mock_resolve.return_value = None
        with pytest.raises(RuntimeError, match="not found at old or new path"):
            client.rename_doc("a.md", "b.md", ["agy:scope::/"])


class TestUpsertMentalModelIdempotency:
    """upsert_mental_model creates or patches depending on existence."""

    @patch("agy.hindsight.client.HindsightClient._post")
    @patch("agy.hindsight.client.HindsightClient._resolve_mm_uuid", return_value=None)
    def test_fresh_create(self, mock_resolve, mock_post, client):
        req = UpsertMMRequest(path="a.rr.toml", name="a", source_query="q", tags=["t"], trigger={})
        client.upsert_mental_model(req)
        mock_post.assert_called_once()

    @patch("agy.hindsight.client.HindsightClient._post")
    @patch("agy.hindsight.client.HindsightClient._patch")
    @patch("agy.hindsight.client.HindsightClient._resolve_mm_uuid", return_value="uuid-1")
    def test_already_exists_patches_no_refresh(self, mock_resolve, mock_patch, mock_post, client):
        """Retry after timeout — patches config, no refresh (Hindsight already generating)."""
        req = UpsertMMRequest(path="a.rr.toml", name="a", source_query="q", tags=["t"], trigger={})
        client.upsert_mental_model(req, refresh=False)
        mock_patch.assert_called_once()
        mock_post.assert_not_called()

    @patch("agy.hindsight.client.HindsightClient._post")
    @patch("agy.hindsight.client.HindsightClient._patch")
    @patch("agy.hindsight.client.HindsightClient._resolve_mm_uuid", return_value="uuid-1")
    def test_exists_with_refresh(self, mock_resolve, mock_patch, mock_post, client):
        """Modified reflection — patches config and triggers refresh."""
        req = UpsertMMRequest(path="a.rr.toml", name="a", source_query="q", tags=["t"], trigger={})
        client.upsert_mental_model(req, refresh=True)
        mock_patch.assert_called_once()
        mock_post.assert_called_once()


class TestBankConfig:
    @patch("agy.hindsight.client.HindsightClient._patch")
    def test_update_bank_config(self, mock_patch, client):
        client.update_bank_config(UpdateBankConfigRequest(retain_mission="focus on code"))
        mock_patch.assert_called_once()
        payload = mock_patch.call_args.kwargs["json"]["updates"]
        assert payload["retain_mission"] == "focus on code"
        assert payload["retain_extraction_mode"] == "concise"
        assert payload["enable_observations"] is True

    @patch("agy.hindsight.client.HindsightClient._delete")
    def test_reset_bank_config(self, mock_delete, client):
        client.reset_bank_config()
        mock_delete.assert_called_once_with("/config")


@patch("agy.hindsight.client.HindsightClient._get")
def test_duplicate_docs_picks_latest_by_created_at(mock_get, client):
    mock_get.return_value = {
        "items": [
            {"id": "older", "tags": ["agy:path::/a.md"], "created_at": "2025-01-01T00:00:00Z"},
            {"id": "newest", "tags": ["agy:path::/a.md"], "created_at": "2025-03-01T00:00:00Z"},
            {"id": "middle", "tags": ["agy:path::/a.md"], "created_at": "2025-02-01T00:00:00Z"},
        ]
    }
    assert client._resolve_doc_uuid("a.md") == "newest"


def test_missing_path_tag_returns_none():
    assert _parse_document({"id": "uuid-1", "tags": ["agy:ns::/notes"]}) is None


def test_multiple_path_tags_raises():
    with pytest.raises(RuntimeError, match="Multiple path tags"):
        _parse_document({"id": "uuid-1", "tags": ["agy:path::/a.md", "agy:path::/b.md"]})


def test_parse_mental_model_missing_path_returns_none():
    raw = {
        "id": "uuid-1",
        "name": "overview",
        "tags": ["agy:scope::/"],
        "trigger": {"mode": "delta"},
    }
    assert _parse_mental_model(raw) is None


@patch("agy.hindsight.client.HindsightClient._post")
def test_recall(mock_post, client):
    mock_post.return_value = {
        "results": [{"id": "m1", "text": "deploy broke", "tags": ["agy:scope::/work"]}],
    }
    resp = client.recall(RecallRequest(query="deploy", tags=["agy:scope::/work"]))

    payload = mock_post.call_args.kwargs["json"]
    assert payload["tags_match"] == "any_strict"
    assert resp.results[0].text == "deploy broke"


class TestPagination:
    """list_all_docs/list_all_mental_models terminate correctly."""

    _PAGE_PATCH = patch("agy.hindsight.client._LIST_ALL_PAGE_LIMIT", 3)

    @_PAGE_PATCH
    @patch("agy.hindsight.client.HindsightClient._get")
    def test_list_all_docs_accumulates_pages(self, mock_get, client):
        """Multiple pages are accumulated until a short page signals the end."""
        page1 = {"items": [{"id": f"d{i}", "tags": [f"agy:path::/{i}.md"]} for i in range(3)]}
        page2 = {"items": [{"id": "d3", "tags": ["agy:path::/3.md"]}]}
        mock_get.side_effect = [page1, page2]

        docs = client.list_all_docs()
        assert len(docs) == 4
        assert mock_get.call_count == 2

    @_PAGE_PATCH
    @patch("agy.hindsight.client._LIST_ALL_MAX_ITEMS", 6)
    @patch("agy.hindsight.client._MAX_PAGES", 2)
    @patch("agy.hindsight.client.HindsightClient._get")
    def test_list_all_docs_raises_on_page_overflow(self, mock_get, client):
        """Terminates with RuntimeError if page count exceeds safety bound."""
        full_page = {"items": [{"id": f"d{i}", "tags": [f"agy:path::/{i}.md"]} for i in range(3)]}
        mock_get.return_value = full_page

        with pytest.raises(RuntimeError, match="exceeded .* pages"):
            client.list_all_docs()

    @_PAGE_PATCH
    @patch("agy.hindsight.client.HindsightClient._get")
    def test_list_all_mental_models_accumulates_pages(self, mock_get, client):
        page1 = {
            "items": [
                {"id": f"m{i}", "tags": [f"agy:path::/{i}.rr.toml"], "name": f"m{i}", "trigger": {}}
                for i in range(3)
            ]
        }
        page2 = {
            "items": [{"id": "m3", "tags": ["agy:path::/3.rr.toml"], "name": "m3", "trigger": {}}]
        }
        mock_get.side_effect = [page1, page2]

        mms = client.list_all_mental_models()
        assert len(mms) == 4
        assert mock_get.call_count == 2

    @_PAGE_PATCH
    @patch("agy.hindsight.client._LIST_ALL_MAX_ITEMS", 6)
    @patch("agy.hindsight.client._MAX_PAGES", 2)
    @patch("agy.hindsight.client.HindsightClient._get")
    def test_list_all_mental_models_raises_on_page_overflow(self, mock_get, client):
        full_page = {
            "items": [
                {"id": f"m{i}", "tags": [f"agy:path::/{i}.rr.toml"], "name": f"m{i}", "trigger": {}}
                for i in range(3)
            ]
        }
        mock_get.return_value = full_page

        with pytest.raises(RuntimeError, match="exceeded .* pages"):
            client.list_all_mental_models()
