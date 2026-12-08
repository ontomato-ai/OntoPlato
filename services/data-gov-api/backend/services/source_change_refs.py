"""Stable references shared by source-change list and detail APIs."""

from __future__ import annotations


def normalize_change_reference(reference: str) -> tuple[str, str]:
    """Return ``(kind, identifier)`` for the public union reference format."""
    value = str(reference or "").strip()
    if ":" not in value:
        return "schema_change", value
    prefix, identifier = value.split(":", 1)
    prefix = prefix.strip().lower()
    identifier = identifier.strip()
    if prefix in {"event", "data_event"}:
        return "event", identifier
    if prefix in {"batch", "data_batch"}:
        return "batch", identifier
    if prefix in {"schema_change", "schema"}:
        return "schema_change", identifier
    return prefix, identifier


__all__ = ["normalize_change_reference"]
