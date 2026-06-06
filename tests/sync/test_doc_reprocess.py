"""Tests for doc reprocess job — retries docs with failed extraction."""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

from agy.environment import Environment
from agy.hindsight.models import Document
from agy.sync.doc_reprocess import _reprocess_docs_for_vault
from agy.sync.vault_registry import VaultConfig

# --- Helpers ---


_ENV = Environment.resolve()


def _vault() -> VaultConfig:
    return VaultConfig(name="test-vault", path=Path("/tmp/vault"))


def _doc(path: str, *, memory_unit_count: int = 5) -> Document:
    return Document(
        path=path,
        tags=[],
        updated_at="2026-01-01T00:00:00+00:00",
        memory_unit_count=memory_unit_count,
    )


@contextmanager
def _patched_client(docs: list[Document]) -> Generator[MagicMock]:
    with patch("agy.sync.doc_reprocess.HindsightClient") as MockClient:
        client = MockClient.return_value
        client.list_all_docs.return_value = docs
        yield client


# --- Tests ---


def test_reprocesses_doc_with_zero_memory_units():
    doc = _doc("notes.md", memory_unit_count=0)

    with _patched_client([doc]) as client:
        _reprocess_docs_for_vault(_vault(), _ENV, {})

    client.reprocess_doc.assert_called_once_with("notes.md")


def test_reprocesses_doc_with_none_memory_units():
    doc = _doc("notes.md", memory_unit_count=None)

    with _patched_client([doc]) as client:
        _reprocess_docs_for_vault(_vault(), _ENV, {})

    client.reprocess_doc.assert_called_once_with("notes.md")


def test_skips_healthy_doc():
    doc = _doc("notes.md", memory_unit_count=5)

    with _patched_client([doc]) as client:
        _reprocess_docs_for_vault(_vault(), _ENV, {})

    client.reprocess_doc.assert_not_called()


def test_throttled_within_interval():
    doc = _doc("notes.md", memory_unit_count=0)
    last_attempted = {"test-vault": {"notes.md": time.time()}}

    with _patched_client([doc]) as client:
        _reprocess_docs_for_vault(_vault(), _ENV, last_attempted)

    client.reprocess_doc.assert_not_called()


def test_retried_after_interval():
    doc = _doc("notes.md", memory_unit_count=0)
    last_attempted = {"test-vault": {"notes.md": time.time() - 7200}}

    with _patched_client([doc]) as client:
        _reprocess_docs_for_vault(_vault(), _ENV, last_attempted)

    client.reprocess_doc.assert_called_once_with("notes.md")


def test_single_doc_failure_does_not_abort():
    doc_a = _doc("a.md", memory_unit_count=0)
    doc_b = _doc("b.md", memory_unit_count=0)

    def side_effect(path):
        if path == "a.md":
            raise RuntimeError("fail")

    with _patched_client([doc_a, doc_b]) as client:
        client.reprocess_doc.side_effect = side_effect
        _reprocess_docs_for_vault(_vault(), _ENV, {})

    assert client.reprocess_doc.call_count == 2
