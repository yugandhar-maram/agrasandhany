"""Semantic styling helpers for CLI output."""

from __future__ import annotations

import typer

_GREEN = typer.colors.GREEN
_RED = typer.colors.RED
_YELLOW = typer.colors.YELLOW
_CYAN = typer.colors.CYAN


def success(text: str) -> str:
    """Completed actions, positive states."""
    return typer.style(text, fg=_GREEN)


def error(text: str) -> str:
    """Failures, error messages."""
    return typer.style(text, fg=_RED)


def warning(text: str) -> str:
    """Confirmations, in-progress actions, caution."""
    return typer.style(text, fg=_YELLOW)


def reference(text: str) -> str:
    """Commands, URLs, cross-references."""
    return typer.style(text, fg=_CYAN)


def dim(text: str) -> str:
    """Inactive states, secondary metadata."""
    return typer.style(text, dim=True)
