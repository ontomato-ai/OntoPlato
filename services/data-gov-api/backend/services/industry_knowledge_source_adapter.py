"""Adapters that turn external ontology snippets into industry knowledge packs.

The adapter intentionally supports a small, offline-friendly subset of JSON-LD
and Turtle. Full ontology ingestion can be added later without changing the
industry pack contract.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def build_industry_pack_from_source_bundle(package_dir: str | Path) -> dict[str, Any]:
    """Build an import/export payload from a pluggable source bundle directory."""
    root = Path(package_dir)
    metadata = _read_json(root / "metadata.json")
    mapping = _read_json(root / "mapping.json", default={})
    provenance = _read_json(root / "provenance.json", default={})
    source_dir = root / "source"
    assets: list[dict[str, Any]] = []
    if source_dir.exists():
        for source_path in sorted(item for item in source_dir.iterdir() if item.is_file()):
            suffix = source_path.suffix.lower()
            if suffix in {".json", ".jsonld"}:
                assets.extend(parse_jsonld_source(source_path, metadata=metadata, mapping=mapping, provenance=provenance))
            elif suffix in {".ttl", ".rdf", ".owl"}:
                assets.extend(parse_turtle_source(source_path, metadata=metadata, mapping=mapping, provenance=provenance))
    source_summary = dict(metadata.get("source_summary") or {})
    source_summary.setdefault("source_type", "external_ontology")
    source_summary.setdefault("source_package", metadata.get("pack_key") or root.name)
    source_summary.setdefault("usage_note", "外部行业语义资产只作为候选参考，最终以项目资料和数据依据为准。")
    if provenance:
        source_summary["provenance"] = provenance
        source_summary["curation_status"] = _curation_status(provenance)
    pack = {
        "pack_key": metadata.get("pack_key") or root.name,
        "industry_id": metadata.get("industry_id"),
        "name": metadata.get("name") or metadata.get("pack_key") or root.name,
        "version": str(metadata.get("version") or "1.0"),
        "description": metadata.get("description"),
        "status": metadata.get("status") or "published",
        "license_type": metadata.get("license_type"),
        "license_summary": metadata.get("license_summary"),
        "source_summary": source_summary,
        "tags": metadata.get("tags") or mapping.get("tags") or [],
    }
    return {"pack": pack, "assets": assets}


def parse_jsonld_source(
    source_path: str | Path,
    *,
    metadata: dict[str, Any],
    mapping: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    payload = _read_json(Path(source_path))
    graph = payload.get("@graph") if isinstance(payload, dict) else None
    if graph is None and isinstance(payload, list):
        graph = payload
    items = graph if isinstance(graph, list) else []
    return [_entry_to_asset(item, metadata, mapping or {}, provenance or {}) for item in items if _entry_to_asset(item, metadata, mapping or {}, provenance or {})]


def parse_turtle_source(
    source_path: str | Path,
    *,
    metadata: dict[str, Any],
    mapping: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    text = Path(source_path).read_text(encoding="utf-8")
    prefixes = _parse_prefixes(text)
    assets: list[dict[str, Any]] = []
    for subject, body in _iter_turtle_blocks(text):
        entry = {
            "@id": _expand_curie(subject, prefixes),
            "@type": "rdf:Property" if "rdf:Property" in body else "rdfs:Class" if "rdfs:Class" in body else "",
            "rdfs:label": _first_turtle_literal(body, "rdfs:label") or _local_name(subject),
            "rdfs:comment": _first_turtle_literal(body, "rdfs:comment"),
            "rdfs:domain": _expand_curie(_first_turtle_ref(body, "rdfs:domain"), prefixes),
            "rdfs:range": _expand_curie(_first_turtle_ref(body, "rdfs:range"), prefixes),
        }
        asset = _entry_to_asset(entry, metadata, mapping or {}, provenance or {})
        if asset:
            assets.append(asset)
    return assets


def _entry_to_asset(
    entry: dict[str, Any],
    metadata: dict[str, Any],
    mapping: dict[str, Any],
    provenance: dict[str, Any],
) -> dict[str, Any] | None:
    external_uri = _text(entry.get("@id") or entry.get("id") or entry.get("uri"))
    label = _jsonld_text(entry.get("rdfs:label") or entry.get("label") or entry.get("name")) or _local_name(external_uri)
    if not external_uri or not label:
        return None
    entry_type = " ".join(_as_list(entry.get("@type") or entry.get("type")))
    is_property = "Property" in entry_type
    asset_type = mapping.get("property_asset_type" if is_property else "class_asset_type") or ("relation" if is_property else "object")
    title = _translate(label, mapping)
    summary = _jsonld_text(entry.get("rdfs:comment") or entry.get("comment") or entry.get("description"))
    source_summary = metadata.get("source_summary") or {}
    source_kind = source_summary.get("source_type") or "external_ontology"
    license_ref = metadata.get("license_type")
    evidence_ref = {
        "source_type": source_kind,
        "source_name": source_summary.get("source_name") or source_summary.get("source_package") or metadata.get("pack_key"),
        "source_url": source_summary.get("source_url"),
        "external_uri": external_uri,
        "license_type": license_ref,
        "curation_status": _curation_status(provenance),
    }
    payload = {
        "external_uri": external_uri,
        "original_label": label,
        "translation_status": "translated" if title != label else "original",
        "curation_status": _curation_status(provenance),
        "source_name": evidence_ref["source_name"],
    }
    if is_property:
        subject = _endpoint_title(
            entry.get("schema:domainIncludes") or entry.get("rdfs:domain") or entry.get("domain"),
            mapping,
        )
        obj = _endpoint_title(
            entry.get("schema:rangeIncludes") or entry.get("rdfs:range") or entry.get("range"),
            mapping,
        )
        payload.update({
            "subject": subject or "来源对象",
            "object": obj or "目标对象",
            "predicate": title,
            "relation_type": "semantic_reference",
        })
    else:
        payload.update({
            "english_name": _local_name(external_uri),
            "object_type": "external_ontology_class",
            "attributes": [],
        })
    return {
        "asset_key": f"{asset_type}_{_slug(label)}",
        "asset_type": asset_type,
        "title": title,
        "canonical_name": title,
        "summary": summary,
        "payload": payload,
        "evidence_refs": [evidence_ref],
        "confidence": float(mapping.get("confidence", 0.72)),
        "source_kind": source_kind,
        "source_ref": external_uri,
        "license_ref": license_ref,
        "tags": mapping.get("tags") or metadata.get("tags") or [],
        "status": "active",
    }


def _read_json(path: Path, default: Any | None = None) -> Any:
    if not path.exists():
        if default is not None:
            return default
        raise FileNotFoundError(path)
    return json.loads(path.read_text(encoding="utf-8"))


def _jsonld_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return _text(value.get("@value") or value.get("value") or value.get("@id") or value.get("id"))
    if isinstance(value, list) and value:
        return _jsonld_text(value[0])
    return ""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if value is None:
        return []
    return [str(value)]


def _translate(label: str, mapping: dict[str, Any]) -> str:
    translation = mapping.get("translation") or {}
    return str(translation.get(label) or translation.get(_local_name(label)) or label)


def _endpoint_title(value: Any, mapping: dict[str, Any]) -> str:
    uri = ""
    if isinstance(value, dict):
        uri = _text(value.get("@id") or value.get("id"))
    else:
        uri = _text(value)
    return _translate(_local_name(uri), mapping)


def _slug(value: str) -> str:
    text = _local_name(value).lower()
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", text).strip("_")
    return text or "asset"


def _local_name(value: str) -> str:
    text = _text(value)
    if not text:
        return ""
    return re.split(r"[#/]", text)[-1].replace("_", " ").strip()


def _curation_status(provenance: dict[str, Any] | None) -> str:
    sources = (provenance or {}).get("sources") or []
    if sources and sources[0].get("curation_status"):
        return str(sources[0]["curation_status"])
    curation = (provenance or {}).get("curation") or {}
    if curation.get("trimmed") and curation.get("translated"):
        return "trimmed_translated"
    if curation.get("trimmed"):
        return "trimmed"
    if curation.get("translated"):
        return "translated"
    return "raw_reference"


def _parse_prefixes(text: str) -> dict[str, str]:
    prefixes: dict[str, str] = {}
    for match in re.finditer(r"@prefix\s+([A-Za-z0-9_-]+):\s*<([^>]+)>", text):
        prefixes[match.group(1)] = match.group(2)
    prefixes.setdefault("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#")
    prefixes.setdefault("rdfs", "http://www.w3.org/2000/01/rdf-schema#")
    return prefixes


def _iter_turtle_blocks(text: str) -> list[tuple[str, str]]:
    body = re.sub(r"@prefix[^\n]+\n", "", text)
    blocks: list[tuple[str, str]] = []
    for raw in re.split(r"\s*\.\s*(?:\n|$)", body):
        chunk = raw.strip()
        if not chunk:
            continue
        parts = chunk.split(None, 1)
        if len(parts) != 2:
            continue
        blocks.append((parts[0], parts[1]))
    return blocks


def _first_turtle_literal(body: str, predicate: str) -> str:
    match = re.search(re.escape(predicate) + r'\s+"([^"]*)"', body)
    return match.group(1).strip() if match else ""


def _first_turtle_ref(body: str, predicate: str) -> str:
    match = re.search(re.escape(predicate) + r"\s+([A-Za-z0-9_-]+:[A-Za-z0-9_.-]+)", body)
    return match.group(1).strip() if match else ""


def _expand_curie(value: str, prefixes: dict[str, str]) -> str:
    text = _text(value)
    if not text:
        return ""
    if text.startswith("http://") or text.startswith("https://"):
        return text
    if ":" not in text:
        return text
    prefix, local = text.split(":", 1)
    return f"{prefixes.get(prefix, prefix + ':')}{local}"
