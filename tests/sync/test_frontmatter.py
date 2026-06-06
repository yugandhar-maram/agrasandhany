"""Tests for frontmatter parsing."""

import pytest

from agy.sync.actions import _parse_frontmatter


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "---\ncontext: standup notes\n---\n## Body",
            ("standup notes", None),
            id="standard_context_only",
        ),
        pytest.param(
            "---\ncontext: meeting\ntimestamp: 2026-05-20\n---\n## Body",
            ("meeting", "2026-05-20"),
            id="standard_both_fields",
        ),
        pytest.param(
            "---\ntimestamp: unset\n---\n## Body",
            (None, "unset"),
            id="standard_timestamp_unset",
        ),
        pytest.param(
            "---\ncontext: notes\nunknown_key: value\n---\n## Body",
            ("notes", None),
            id="standard_unknown_keys_ignored",
        ),
        pytest.param(
            "---\ncontext: notes\n---\n",
            ("notes", None),
            id="standard_no_body_after_fence",
        ),
        pytest.param(
            "context: standup notes\n---\n## Body",
            ("standup notes", None),
            id="compact_context_only",
        ),
        pytest.param(
            "context: meeting\ntimestamp: 2026-05-30\n---\n## Body",
            ("meeting", "2026-05-30"),
            id="compact_both_fields",
        ),
        pytest.param(
            "---\ncontext: 42\n---\n",
            ("42", None),
            id="context_non_string_coerced",
        ),
        pytest.param(
            '---\ncontext: ""\n---\n## Body',
            ("", None),
            id="empty_context_preserved",
        ),
    ],
)
def test_extracts_fields(text: str, expected: tuple):
    assert _parse_frontmatter(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("## Hello\nSome content", id="no_frontmatter"),
        pytest.param("", id="empty_string"),
        pytest.param("---end of something", id="no_newline_after_opening"),
        pytest.param(
            "---\ncontext: orphaned\n## No closing",
            id="missing_closing_fence",
        ),
        pytest.param(
            "---\ncontext: notes\n---",
            id="closing_without_trailing_newline",
        ),
        pytest.param(
            "---\n\n---\n## Body",
            id="empty_frontmatter_block",
        ),
        pytest.param(
            "---\nstandup notes\n---\n## Body",
            id="non_dict_yaml",
        ),
        pytest.param(
            "---\n: invalid: yaml\n---\n## Body",
            id="malformed_yaml",
        ),
        pytest.param(
            "## Content\n\nText\n---\nMore text",
            id="thematic_break_in_body",
        ),
        pytest.param(
            "just a string\n---\n## Body",
            id="compact_non_dict",
        ),
        pytest.param(
            ": bad yaml\n---\n## Body",
            id="compact_invalid_yaml",
        ),
        pytest.param(
            "# Title\n\nParagraph\n---\nMore",
            id="compact_markdown_not_confused",
        ),
        pytest.param(
            "context: notes\n---",
            id="compact_no_trailing_newline",
        ),
    ],
)
def test_returns_none(text: str):
    assert _parse_frontmatter(text) == (None, None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "---\ntimestamp: 2026-05-20\n---\n",
            "2026-05-20",
            id="date_iso",
        ),
        pytest.param(
            "---\ntimestamp: 2026-05-20T10:30:00\n---\n",
            "2026-05-20T10:30:00",
            id="datetime_iso",
        ),
        pytest.param(
            "---\ntimestamp: 2026-05-20T10:30:00Z\n---\n",
            "2026-05-20T10:30:00+00:00",
            id="datetime_z_suffix",
        ),
        pytest.param(
            "---\ntimestamp: next tuesday\n---\n",
            None,
            id="invalid_ignored",
        ),
        pytest.param(
            "---\ntimestamp: [2026, 5, 20]\n---\n",
            None,
            id="non_string_ignored",
        ),
        pytest.param(
            '---\ntimestamp: "2026-05-20T10:30:00Z"\n---\n',
            "2026-05-20T10:30:00+00:00",
            id="quoted_string_normalized",
        ),
        pytest.param(
            '---\ntimestamp: "2026-05-20 10:30"\n---\n',
            "2026-05-20T10:30:00",
            id="datetime_space_separated",
        ),
        pytest.param(
            '---\ntimestamp: "2026-05-20T10:30:00+05:30"\n---\n',
            "2026-05-20T10:30:00+05:30",
            id="timezone_offset_preserved",
        ),
        pytest.param(
            '---\ntimestamp: "2026-05-20 10:30:00+05:30"\n---\n',
            "2026-05-20T10:30:00+05:30",
            id="space_separator_with_timezone",
        ),
        pytest.param(
            '---\ntimestamp: "12-06"\n---\n',
            None,
            id="ambiguous_rejected",
        ),
    ],
)
def test_timestamp_coercion(text: str, expected: str | None):
    _, timestamp = _parse_frontmatter(text)
    assert timestamp == expected
