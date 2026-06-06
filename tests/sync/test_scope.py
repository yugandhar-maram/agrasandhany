"""Tests for sync/scope.py — scope tag derivation."""

from __future__ import annotations

import pytest

from agy.sync.scope import extract_scope_tags, scope_from_tag, to_ancestor_scope_tags, to_scope_tag


@pytest.mark.parametrize(
    "path,expected",
    [
        (".", "agy:scope::/"),
        ("/", "agy:scope::/"),
        ("_drafts", "agy:scope::/"),
        ("café", "agy:scope::/café"),
        ("projects/backend", "agy:scope::/projects/backend"),
        ("/projects/backend", "agy:scope::/projects/backend"),
        ("My Projects/Task A", "agy:scope::/my_projects/task_a"),
        ("_archive/projects", "agy:scope::/projects"),
        ("/_archive/projects", "agy:scope::/projects"),
        ("_archive/_drafts/notes", "agy:scope::/notes"),
    ],
)
def test_to_scope_tag(path: str, expected: str) -> None:
    assert to_scope_tag(path) == expected


@pytest.mark.parametrize(
    "tag,expected",
    [
        ("agy:scope::/", "/"),
        ("agy:scope::/café", "/café"),
        ("agy:scope::/projects", "/projects"),
        ("agy:scope::/projects/backend", "/projects/backend"),
    ],
)
def test_scope_from_tag(tag: str, expected: str) -> None:
    assert scope_from_tag(tag) == expected


@pytest.mark.parametrize("bad_tag", ["agy:path::notes.md", "agy:scope::", "random"])
def test_scope_from_tag_rejects_non_scope(bad_tag: str) -> None:
    with pytest.raises(ValueError, match="not a valid scope tag"):
        scope_from_tag(bad_tag)


@pytest.mark.parametrize(
    "path,expected",
    [
        ("", []),
        (".", []),
        ("/", []),
        ("projects", ["agy:scope::/"]),
        ("/projects", ["agy:scope::/"]),
        (
            "projects/backend/api",
            ["agy:scope::/", "agy:scope::/projects", "agy:scope::/projects/backend"],
        ),
        (
            "/projects/backend/api",
            ["agy:scope::/", "agy:scope::/projects", "agy:scope::/projects/backend"],
        ),
    ],
)
def test_to_ancestor_scope_tags(path: str, expected: list[str]) -> None:
    assert to_ancestor_scope_tags(path) == expected


@pytest.mark.parametrize(
    "tags,expected",
    [
        (["agy:path::notes.md", "agy:scope::/projects/backend"], ["agy:scope::/projects/backend"]),
        (["agy:scope::/a", "agy:scope::/b", "agy:path::x"], ["agy:scope::/a", "agy:scope::/b"]),
        (["agy:path::notes.md"], []),
    ],
)
def test_extract_scope_tags(tags: list[str], expected: list[str]) -> None:
    assert extract_scope_tags(tags) == expected
