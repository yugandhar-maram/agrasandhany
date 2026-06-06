"""Scrapes Hindsight /metrics and logs LLM usage."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import requests

from agy.environment import Environment

log = logging.getLogger(__name__)

_METRIC_PATTERN = re.compile(r"^(hindsight_llm_\w+)\{([^}]*)\}\s+([\d.]+)$", re.MULTILINE)


@dataclass
class _ScopeStats:
    calls: float = 0
    failures: float = 0
    tokens_in: float = 0
    tokens_out: float = 0
    duration_sum: float = 0
    duration_count: float = 0


def scrape_and_log(env: Environment) -> None:
    raw = _fetch(env.api_url)
    if raw is None:
        return
    scopes = _parse(raw)
    for scope, stats in scopes.items():
        if stats.calls <= 0 and stats.failures <= 0:
            continue
        avg_dur = (
            f"{stats.duration_sum / stats.duration_count:.1f}s"
            if stats.duration_count > 0
            else "n/a"
        )
        log.info(
            "LLM scope=%s calls=%d failures=%d tokens_in=%d tokens_out=%d duration_avg=%s",
            scope,
            int(stats.calls),
            int(stats.failures),
            int(stats.tokens_in),
            int(stats.tokens_out),
            avg_dur,
        )


# --- Internal helpers ---


def _fetch(api_url: str) -> str | None:
    url = f"{api_url}/metrics"
    try:
        resp = requests.get(url, timeout=5)
        resp.raise_for_status()
        return resp.text
    except requests.RequestException as e:
        log.warning("Failed to scrape metrics: %s", e)
        return None


def _parse(raw: str) -> dict[str, _ScopeStats]:
    scopes: dict[str, _ScopeStats] = {}
    for match in _METRIC_PATTERN.finditer(raw):
        metric_name, labels_str, value = (
            match.group(1),
            match.group(2),
            float(match.group(3)),
        )
        labels = dict(re.findall(r'(\w+)="([^"]*)"', labels_str))
        scope = labels.get("scope", "unknown")
        if scope not in scopes:
            scopes[scope] = _ScopeStats()
        stats = scopes[scope]
        success = labels.get("success", "true")

        if metric_name == "hindsight_llm_calls_total":
            if success == "true":
                stats.calls = value
            else:
                stats.failures = value
        elif metric_name == "hindsight_llm_tokens_input_tokens_total":
            stats.tokens_in = value
        elif metric_name == "hindsight_llm_tokens_output_tokens_total":
            stats.tokens_out = value
        elif metric_name == "hindsight_llm_duration_seconds_sum":
            stats.duration_sum = value
        elif metric_name == "hindsight_llm_duration_seconds_count":
            stats.duration_count = value

    return scopes
