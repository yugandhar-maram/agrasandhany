"""Shared tool definition type."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ToolDef:
    handler: Callable
    name: str
    description: str
