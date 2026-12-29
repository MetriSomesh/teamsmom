"""Strict no-dash sanitizer and validator for generated MoM prose."""

from __future__ import annotations

import re
from typing import Any

# Matches em dash, en dash, figure dash, horizontal bar, minus sign, and spaced hyphen dashes.
_UNICODE_DASHES_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_SPACED_HYPHEN_RE = re.compile(r"\s+-\s+")
_LEADING_DASH_BULLET_RE = re.compile(r"(?m)^(\s*)-{1,3}\s+")
_DOUBLE_HYPHEN_RE = re.compile(r"-{2,}")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def strip_dashes(text: str, *, preserve_dates: bool = True) -> str:
    """Remove dashes from human-readable prose while preserving ISO dates or identifiers when requested."""
    if not text:
        return ""
    cleaned = text
    # Replace unicode dashes with comma or space depending on surroundings.
    cleaned = re.sub(r"\s*[\u2012\u2013\u2014\u2015]\s*", ", ", cleaned)
    cleaned = cleaned.replace("\u2212", "minus ")
    cleaned = _LEADING_DASH_BULLET_RE.sub(r"\1", cleaned)
    cleaned = _SPACED_HYPHEN_RE.sub(", ", cleaned)
    cleaned = _DOUBLE_HYPHEN_RE.sub(", ", cleaned)
    if not preserve_dates:
        cleaned = cleaned.replace("-", " ")
    else:
        # Remove hyphens inside regular words (e.g., "follow-up" -> "follow up"),
        # while keeping YYYY-MM-DD dates intact.
        protected: dict[str, str] = {}

        def _protect(match: re.Match[str]) -> str:
            key = f"__DATE{len(protected)}__"
            protected[key] = match.group(0)
            return key

        cleaned = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", _protect, cleaned)
        cleaned = re.sub(r"(?<=\w)-(?=\w)", " ", cleaned)
        cleaned = re.sub(r"(?<!\S)-|-(?!\S)", "", cleaned)
        for key, value in protected.items():
            cleaned = cleaned.replace(key, value)

    # Clean punctuation artifacts created by replacing dashes with commas.
    cleaned = re.sub(r",\s*,+", ", ", cleaned)
    cleaned = re.sub(r",\s*\.", ".", cleaned)
    cleaned = re.sub(r"\(\s*,\s*", "(", cleaned)
    cleaned = re.sub(r"\s*,\s*\)", ")", cleaned)
    cleaned = re.sub(r":\s*,", ":", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    return cleaned.strip(" ,")


def find_dash_violations(text: str) -> list[str]:
    """Return a list of dash characters or prose dash patterns found in text."""
    violations: list[str] = []
    if _UNICODE_DASHES_RE.search(text):
        violations.append("unicode dash")
    if _SPACED_HYPHEN_RE.search(text):
        violations.append("spaced hyphen")
    if _DOUBLE_HYPHEN_RE.search(text):
        violations.append("double hyphen")
    return violations


def sanitize_mom_payload(obj: Any, *, _key: str = "") -> Any:
    """Recursively strip dashes from all prose fields of an MoM JSON dictionary.

    Technical keys such as timestamps, IDs, ISO dates, and quote references keep exact values.
    """
    keep_exact = {
        "id",
        "date",
        "due_date",
        "timestamp",
        "start",
        "end",
        "speaker",
        "language",
        "status",
        "priority",
        "slug",
        "source_quote",
        "model_id",
    }
    if isinstance(obj, str):
        if _key in keep_exact:
            return obj.strip()
        return strip_dashes(obj, preserve_dates=True)
    if isinstance(obj, list):
        return [sanitize_mom_payload(item, _key=_key) for item in obj]
    if isinstance(obj, dict):
        return {k: sanitize_mom_payload(v, _key=k) for k, v in obj.items()}
    return obj
