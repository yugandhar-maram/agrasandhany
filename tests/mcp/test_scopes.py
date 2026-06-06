"""Unit tests for MCP scope helpers."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from agy.mcp.tools._scopes import ScopeEntry, list_rolledup_scopes, rollup_scopes
from agy.sync.scope import ROOT_SCOPE, to_scope_tag

# --- rollup ---


_PROJECTS_SCOPES = [
    ("/projects", 8),
    ("/projects/atlas/backend", 12),
    ("/projects/atlas/frontend", 7),
    ("/projects/infra", 4),
]

_WORK_SCOPES = [
    ("/work/meetings", 20),
    ("/work/emails", 15),
    ("/work/meetings/standup", 5),
    ("/work/meetings/retro", 3),
]

_ROOT_SCOPES = [(ROOT_SCOPE, 2), ("/journal", 10), *_WORK_SCOPES, *_PROJECTS_SCOPES]


@pytest.mark.parametrize(
    "prefix, scopes, depth, expected",
    [
        # Root prefix, depth=0: everything rolls up into prefix, which has unlisted children
        (
            ROOT_SCOPE,
            _ROOT_SCOPES,
            0,
            [ScopeEntry(ROOT_SCOPE, 2, 84, True)],
        ),
        # Root prefix, depth=1: show 1 segment. descendant totals are depth-independent.
        (
            ROOT_SCOPE,
            _ROOT_SCOPES,
            1,
            [
                ScopeEntry(ROOT_SCOPE, 2, 84, False),
                ScopeEntry("/journal", 10, 0, False),
                ScopeEntry("/projects", 8, 23, True),
                ScopeEntry("/work", 0, 43, True),
            ],
        ),
        # Root prefix, depth=2: show 2 segments
        (
            ROOT_SCOPE,
            _ROOT_SCOPES,
            2,
            [
                ScopeEntry(ROOT_SCOPE, 2, 84, False),
                ScopeEntry("/journal", 10, 0, False),
                ScopeEntry("/projects", 8, 23, False),
                ScopeEntry("/projects/atlas", 0, 19, True),
                ScopeEntry("/projects/infra", 4, 0, False),
                ScopeEntry("/work", 0, 43, False),
                ScopeEntry("/work/emails", 15, 0, False),
                ScopeEntry("/work/meetings", 20, 8, True),
            ],
        ),
        # Sub-prefix, depth=0: everything rolls up into prefix
        (
            "/projects",
            _PROJECTS_SCOPES,
            0,
            [ScopeEntry("/projects", 8, 23, True)],
        ),
        # Sub-prefix, depth=1: show 1 segment relative to projects
        (
            "/projects",
            _PROJECTS_SCOPES,
            1,
            [
                ScopeEntry("/projects", 8, 23, False),
                ScopeEntry("/projects/atlas", 0, 19, True),
                ScopeEntry("/projects/infra", 4, 0, False),
            ],
        ),
        # Sub-prefix "work", depth=0: no direct "work" scope, all rolled up
        (
            "/work",
            _WORK_SCOPES,
            0,
            [ScopeEntry("/work", 0, 43, True)],
        ),
        # Sub-prefix "work", depth=1: show 1 segment relative to work
        (
            "/work",
            _WORK_SCOPES,
            1,
            [
                ScopeEntry("/work", 0, 43, False),
                ScopeEntry("/work/emails", 15, 0, False),
                ScopeEntry("/work/meetings", 20, 8, True),
            ],
        ),
        # Sub-prefix "work", depth=2: fully expanded, no unlisted children
        (
            "/work",
            _WORK_SCOPES,
            2,
            [
                ScopeEntry("/work", 0, 43, False),
                ScopeEntry("/work/emails", 15, 0, False),
                ScopeEntry("/work/meetings", 20, 8, False),
                ScopeEntry("/work/meetings/retro", 3, 0, False),
                ScopeEntry("/work/meetings/standup", 5, 0, False),
            ],
        ),
        # Empty input
        (ROOT_SCOPE, [], 2, []),
    ],
)
def test_rollup_scopes(prefix, scopes, depth, expected):
    assert rollup_scopes(prefix, scopes, depth) == expected


# --- list_rolledup_scopes ---


@pytest.mark.parametrize(
    "prefix, expected_query",
    [
        (None, to_scope_tag("/*")),
        ("/", to_scope_tag("/*")),
        ("/projects", to_scope_tag("/projects*")),
        ("/projects/", to_scope_tag("/projects*")),
    ],
)
def test_list_rolledup_scopes_query(prefix, expected_query):
    """list_rolledup_scopes appends '*' to prefix for wildcard matching."""
    client = MagicMock()
    client.list_tags.return_value = []
    list_rolledup_scopes(client, prefix, 2)
    client.list_tags.assert_called_once_with(q=expected_query)


def test_list_rolledup_scopes_filters_non_boundary_matches():
    """list_rolledup_scopes excludes scopes that share a prefix but not a segment boundary."""
    client = MagicMock()
    client.list_tags.return_value = [
        {"tag": to_scope_tag("/projects"), "count": 8},
        {"tag": to_scope_tag("/projects/atlas"), "count": 12},
        {"tag": to_scope_tag("/projects_archive/old"), "count": 5},
    ]
    result = list_rolledup_scopes(client, "/projects", 2)
    scopes = [e.scope for e in result]
    assert "/projects" in scopes
    assert "/projects/atlas" in scopes
    assert "/projects_archive/old" not in scopes
