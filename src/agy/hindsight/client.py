"""Hindsight HTTP client — the single transport boundary.

Callers speak paths; identity (agy:path:: tags) and UUIDs are managed internally.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from json import JSONDecodeError
from uuid import uuid4

import requests

from agy.hindsight._helpers import (
    _build_recall_payload,
    _build_retain_payload,
    _build_wire_tags,
    _parse_document,
    _parse_memories,
    _parse_mental_model,
    _path_tag,
)
from agy.hindsight.models import (
    Document,
    DocumentDetail,
    ListDocsResponse,
    ListMMResponse,
    MentalModel,
    PatchDocTagsRequest,
    RecallRequest,
    RecallResponse,
    RetainDocRequest,
    UpdateBankConfigRequest,
    UpsertMMRequest,
)

log = logging.getLogger(__name__)

_LIST_ALL_PAGE_LIMIT = 1000
# Generously high — if hitting this, consider pruning/compaction before bumping.
_LIST_ALL_MAX_ITEMS = 100_000
_MAX_PAGES = _LIST_ALL_MAX_ITEMS // _LIST_ALL_PAGE_LIMIT

# Soft cap for list_tags — raise or add pagination if real need arises.
_LIST_TAGS_LIMIT = 500


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class HindsightClient:
    """HTTP client for the Hindsight memory API, scoped to a single bank."""

    def __init__(self, api_url: str, bank_id: str) -> None:
        self._api_url = api_url
        self._bank_url = f"{self._api_url}/v1/default/banks/{bank_id}"
        self._session = requests.Session()

    def health(self) -> bool:
        """Check if Hindsight is reachable and healthy."""
        try:
            resp = self._session.get(f"{self._api_url}/health", timeout=3)
            resp.raise_for_status()
            return True
        except requests.RequestException:
            return False

    # --- Internal UUID resolution ---

    def _resolve_doc_uuid(self, path: str) -> str | None:
        """Look up doc UUID by path tag. Returns None if not found."""
        params = {"tags": [_path_tag(path)], "tags_match": "all_strict"}
        resp = self._get("/documents", params=params)
        items = resp.get("items", [])
        if not items:
            return None
        if len(items) > 1:
            log.warning("Duplicate docs for path '%s' (%d found), using latest", path, len(items))
            # Assumes ISO 8601 timestamps (lexicographic sort == chronological).
            items = sorted(items, key=lambda i: i.get("created_at", ""))
        return items[-1]["id"]

    def _resolve_mm_uuid(self, path: str) -> str | None:
        """Look up MM UUID by path tag. Returns None if not found."""
        # "all" is intentional — all_strict doesn't work for MM queries.
        resp = self._get("/mental-models", params={"tags": [_path_tag(path)], "tags_match": "all"})
        items = resp.get("items", [])
        if not items:
            return None
        if len(items) > 1:
            log.warning("Duplicate MMs for path '%s' (%d found), using latest", path, len(items))
            items = sorted(items, key=lambda i: i.get("created_at", ""))
        return items[-1]["id"]

    def _require_doc_uuid(self, path: str) -> str:
        uuid = self._resolve_doc_uuid(path)
        if not uuid:
            raise RuntimeError(f"Document not found: {path}")
        return uuid

    def _require_mm_uuid(self, path: str) -> str:
        uuid = self._resolve_mm_uuid(path)
        if not uuid:
            raise RuntimeError(f"Mental model not found: {path}")
        return uuid

    # --- HTTP helpers ---

    def _request_error(self, method: str, endpoint: str, e: Exception) -> RuntimeError:
        if isinstance(e, requests.HTTPError):
            status = e.response.status_code
            body = e.response.text[:200]
            return RuntimeError(f"{method} {endpoint} failed: {status} {body}")
        return RuntimeError(f"{method} {endpoint} unexpected error: {e}")

    def _get(self, endpoint: str, *, params: dict | None = None, timeout: int = 5) -> dict:
        url = f"{self._bank_url}{endpoint}"
        try:
            resp = self._session.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, JSONDecodeError) as e:
            raise self._request_error("GET", endpoint, e) from e

    def _post(self, endpoint: str, *, json: dict | None = None, timeout: int = 30) -> dict | None:
        url = f"{self._bank_url}{endpoint}"
        try:
            resp = self._session.post(url, json=json, timeout=timeout)
            resp.raise_for_status()
            if resp.content:
                return resp.json()
            return None
        except (requests.RequestException, JSONDecodeError) as e:
            raise self._request_error("POST", endpoint, e) from e

    def _patch(self, endpoint: str, *, json: dict, timeout: int = 30) -> None:
        url = f"{self._bank_url}{endpoint}"
        try:
            resp = self._session.patch(url, json=json, timeout=timeout)
            resp.raise_for_status()
        except requests.RequestException as e:
            raise self._request_error("PATCH", endpoint, e) from e

    def _delete(self, endpoint: str, *, timeout: int = 5) -> None:
        url = f"{self._bank_url}{endpoint}"
        try:
            resp = self._session.delete(url, timeout=timeout)
            resp.raise_for_status()
        except requests.RequestException as e:
            raise self._request_error("DELETE", endpoint, e) from e

    # --- Tags ---

    def list_tags(self, *, q: str | None = None, source: str = "memories") -> list[dict]:
        """List all unique matching tags with usage counts. Supports wildcard (*) search."""
        log.debug("list_tags q=%s source=%s", q, source)
        params: dict = {"limit": _LIST_TAGS_LIMIT, "source": source, "q": q}
        resp = self._get("/tags", params=params, timeout=2)
        items = resp.get("items", [])
        if resp.get("total", 0) >= _LIST_TAGS_LIMIT:
            raise RuntimeError(f"list_tags hit limit ({_LIST_TAGS_LIMIT})")
        return items

    # --- Documents ---

    def get_document(self, doc_id: str) -> DocumentDetail:
        log.debug("get_document doc_id=%s", doc_id)
        resp = self._get(f"/documents/{doc_id}")
        return DocumentDetail(id=resp["id"], original_text=resp["original_text"])

    def list_docs(
        self, *, tags: list[str] | None = None, limit: int = 100, offset: int = 0
    ) -> ListDocsResponse:
        log.debug("list_docs limit=%d offset=%d", limit, offset)
        params: dict = {"limit": limit, "offset": offset}
        if tags:
            params["tags"] = tags
            params["tags_match"] = "any_strict"
        resp = self._get("/documents", params=params)
        raw_items = resp.get("items", [])
        items = [d for raw in raw_items if (d := _parse_document(raw))]
        filtered = len(raw_items) - len(items)
        if filtered:
            log.debug("list_docs filtered %d non-agy items", filtered)
        next_off = offset + limit if len(raw_items) >= limit else None
        log.debug("list_docs returned %d items", len(items))
        return ListDocsResponse(items=items, next_offset=next_off)

    def list_all_docs(self) -> list[Document]:
        """Paginate through all documents."""
        all_docs: list[Document] = []
        offset = 0
        for _ in range(_MAX_PAGES):
            resp = self.list_docs(limit=_LIST_ALL_PAGE_LIMIT, offset=offset)
            all_docs.extend(resp.items)
            if resp.next_offset is None:
                break
            offset = resp.next_offset
        else:
            raise RuntimeError(f"list_all_docs exceeded {_MAX_PAGES} pages ({len(all_docs)} items)")
        log.debug("list_all_docs returned %d items", len(all_docs))
        return all_docs

    def retain_doc(self, req: RetainDocRequest) -> None:
        log.debug("retain_doc path=%s", req.path)
        uuid = self._resolve_doc_uuid(req.path) or str(uuid4())
        payload = _build_retain_payload(req, uuid)
        self._post("/memories", json=payload, timeout=60)

    def patch_doc_tags(self, req: PatchDocTagsRequest) -> None:
        log.debug("patch_doc_tags path=%s", req.path)
        uuid = self._require_doc_uuid(req.path)
        wire_tags = _build_wire_tags(req.path, req.tags)
        self._patch(f"/documents/{uuid}", json={"tags": wire_tags})

    def rename_doc(self, old_path: str, new_path: str, tags: list[str]) -> None:
        log.debug("rename_doc old=%s new=%s", old_path, new_path)
        uuid = self._resolve_doc_uuid(old_path)
        if not uuid:
            uuid = self._resolve_doc_uuid(new_path)
            if not uuid:
                raise RuntimeError(
                    f"Document not found at old or new path: {old_path} / {new_path}"
                )
            log.debug("rename_doc: already at new path, ensuring tags: %s", new_path)
        wire_tags = _build_wire_tags(new_path, tags)
        self._patch(f"/documents/{uuid}", json={"tags": wire_tags})

    def delete_doc(self, path: str) -> None:
        log.debug("delete_doc path=%s", path)
        uuid = self._resolve_doc_uuid(path)
        if not uuid:
            log.debug("delete_doc: not found remotely, skipping: %s", path)
            return
        self._delete(f"/documents/{uuid}")

    def reprocess_doc(self, path: str) -> None:
        log.debug("reprocess_doc path=%s", path)
        uuid = self._require_doc_uuid(path)
        self._post(f"/documents/{uuid}/reprocess", timeout=15)

    # --- Mental Models ---

    def list_mental_models(
        self,
        *,
        tags: list[str] | None = None,
        detail: str = "full",
        limit: int = 100,
        offset: int = 0,
    ) -> ListMMResponse:
        log.debug("list_mental_models detail=%s limit=%d offset=%d", detail, limit, offset)
        params: dict = {"detail": detail, "limit": limit, "offset": offset}
        if tags:
            params["tags"] = tags
            params["tags_match"] = "all"
        resp = self._get("/mental-models", params=params)
        raw_items = resp.get("items", [])
        items = [m for raw in raw_items if (m := _parse_mental_model(raw))]
        filtered = len(raw_items) - len(items)
        if filtered:
            log.debug("list_mental_models filtered %d non-agy items", filtered)
        next_off = offset + limit if len(raw_items) >= limit else None
        log.debug("list_mental_models returned %d items", len(items))
        return ListMMResponse(items=items, next_offset=next_off)

    def list_all_mental_models(self, *, detail: str = "full") -> list[MentalModel]:
        """Paginate through all mental models."""
        log.debug("list_all_mental_models detail=%s", detail)
        all_mms: list[MentalModel] = []
        offset = 0
        for _ in range(_MAX_PAGES):
            resp = self.list_mental_models(detail=detail, limit=_LIST_ALL_PAGE_LIMIT, offset=offset)
            all_mms.extend(resp.items)
            if resp.next_offset is None:
                break
            offset = resp.next_offset
        else:
            raise RuntimeError(
                f"list_all_mental_models exceeded {_MAX_PAGES} pages ({len(all_mms)} items)"
            )
        log.debug("list_all_mental_models returned %d items", len(all_mms))
        return all_mms

    def upsert_mental_model(self, req: UpsertMMRequest, *, refresh: bool = False) -> None:
        log.debug("upsert_mental_model path=%s refresh=%s", req.path, refresh)
        existing_uuid = self._resolve_mm_uuid(req.path)
        wire_tags = _build_wire_tags(req.path, req.tags)
        payload = {
            "name": req.name,
            "source_query": req.source_query,
            "tags": wire_tags,
            "trigger": req.trigger,
        }
        if existing_uuid:
            self._patch(f"/mental-models/{existing_uuid}", json=payload)
            if refresh:
                self._post(f"/mental-models/{existing_uuid}/refresh", timeout=30)
        else:
            payload["id"] = str(uuid4())
            self._post("/mental-models", json=payload)

    def delete_mental_model(self, path: str) -> None:
        log.debug("delete_mental_model path=%s", path)
        uuid = self._resolve_mm_uuid(path)
        if not uuid:
            log.debug("delete_mental_model: not found remotely, skipping: %s", path)
            return
        self._delete(f"/mental-models/{uuid}")

    def refresh_mental_model(self, path: str) -> None:
        log.debug("refresh_mental_model path=%s", path)
        uuid = self._require_mm_uuid(path)
        self._post(f"/mental-models/{uuid}/refresh", timeout=30)

    def clear_mental_model(self, path: str) -> None:
        log.debug("clear_mental_model path=%s", path)
        uuid = self._require_mm_uuid(path)
        self._post(f"/mental-models/{uuid}/clear")

    # --- Recall ---

    def recall(self, req: RecallRequest) -> RecallResponse:
        """Semantic recall over the bank's memories."""
        log.debug("recall %s", req)
        payload = _build_recall_payload(req)
        resp = self._post("/memories/recall", json=payload, timeout=30) or {}
        return RecallResponse(results=_parse_memories(resp.get("results", [])))

    # --- Bulk ---

    def delete_bank(self) -> None:
        log.debug("delete_bank")
        self._delete("")

    # --- Config ---

    def update_bank_config(self, req: UpdateBankConfigRequest) -> None:
        updates = asdict(req)
        log.debug("update_bank_config %s", updates)
        self._patch("/config", json={"updates": updates})

    def reset_bank_config(self) -> None:
        log.debug("reset_bank_config")
        self._delete("/config")
