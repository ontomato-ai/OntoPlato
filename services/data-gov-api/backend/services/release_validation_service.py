"""Deterministic orchestration helpers for ontology release validation."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import logging
import re
from typing import Any, Iterable, Mapping

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    OntologyReleaseCandidate,
    # 用户 2026-09-30：发布校验记录本体结构指纹需要读本体行（第 7 维）
    OntologyModel,
    OntologyReleaseValidationFinding,
    OntologyReleaseValidationSnapshot,
    OntologyVersion,
)
from app.time_utils import utc_now
from app.services.ontology_mapping.publishing import (
    validate_release_bundle,
)
from services.ontology_release_candidate_service import (
    release_finding_blocks_version_publish,
    release_finding_is_waivable,
    validation_completion_status,
)
from services.release_validation_registry import ReleaseValidationRegistry
from services.relationship_validation_evidence import RELATIONSHIP_SOURCE_VALIDATION_CONTRACT
from services.mapping_operator_contract import MAPPING_OPERATOR_CONTRACT_VERSION
from services.generated_identity_attribute_contract import IDENTITY_ATTRIBUTE_CONTRACT_VERSION


logger = logging.getLogger(__name__)


_RELEASE_CONTENT_KEYS = (
    "semantic_revision_id",
    "semantic_revision_hash",
    "mapping_bundle_id",
    "mapping_bundle_hash",
    "mapping_rule_versions",
    "source_schema_refs",
)
_FINDING_HASH_KEYS = (
    "check_key",
    "check_version",
    "target_ref",
    "expected_result",
    "actual_result",
    "status",
    "severity",
)
# 校验计算口径变化时递增（例如聚合预览从阻断降级为 warning、ignored
# 字段不再计入 missing_rule、去除聚合预览占位 Finding、新增目标方言输出
# 校验闸门）。历史快照保持不可变，重新校验时生成新快照。
_VALIDATION_INPUT_PIPELINE_VERSION = 11


def validation_uses_current_evidence(snapshot):
    summary = getattr(snapshot, "summary", None) or {}
    return summary.get("validation_pipeline_version") in {10, _VALIDATION_INPUT_PIPELINE_VERSION}


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _digest(value: Any) -> str:
    payload = json.dumps(_json_safe(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(payload.encode("utf-8")).hexdigest()


def _release_content_payload(bundle: Mapping[str, Any] | None) -> dict[str, Any]:
    source = dict(bundle or {})
    semantic = source.get("semantic_revision") if isinstance(source.get("semantic_revision"), Mapping) else {}
    mapping = source.get("mapping_bundle") if isinstance(source.get("mapping_bundle"), Mapping) else {}
    rules = source.get("mapping_rule_versions")
    if rules is None:
        rules = mapping.get("mapping_rule_versions") or mapping.get("rule_versions") or []
    schema_refs = source.get("source_schema_refs")
    if schema_refs is None:
        schema_refs = mapping.get("source_schema_refs") or source.get("sources") or []
    return {
        "semantic_revision_id": source.get("semantic_revision_id", semantic.get("id")),
        "semantic_revision_hash": source.get("semantic_revision_hash", semantic.get("hash")),
        "mapping_bundle_id": source.get("mapping_bundle_id", mapping.get("id")),
        "mapping_bundle_hash": source.get("mapping_bundle_hash", mapping.get("hash")),
        "mapping_rule_versions": _json_safe(rules or []),
        "source_schema_refs": _json_safe(schema_refs or []),
    }


def build_release_content_hash(bundle: Mapping[str, Any] | None) -> str:
    """Hash only immutable release inputs, excluding descriptions and quality results."""
    payload = _release_content_payload(bundle)
    return _digest({key: payload.get(key) for key in _RELEASE_CONTENT_KEYS})


def _normalize_fingerprint(value: Any) -> str:
    """Normalize scalar or structured runtime fingerprints for comparisons."""

    if value is None:
        return ""
    if isinstance(value, (Mapping, list, tuple, set)):
        return _digest(value)
    return str(value).strip()


def _fingerprint_changed(current: Any, bound: Any) -> bool:
    current_value = _normalize_fingerprint(current)
    bound_value = _normalize_fingerprint(bound)
    # A legacy release may not have captured this dimension at publication
    # time.  It cannot be proven stale from a newly observed value alone.
    if not bound_value:
        return False
    if not current_value:
        return True
    return current_value != bound_value


def _fingerprint_unproven(current: Any, bound: Any) -> bool:
    """该维度是否「无法证明新鲜」：发布时没记（bound 为空），但当前能取到值。

    用户 2026-09-30 拍板（"算不出来要说算不出来"）：`_fingerprint_changed` 在 bound 为空时
    一律返回 False（fail-open）⇒ 老版本/后加的维度会被**静默当作新鲜**。这里只做**标注**，
    不改变 `status`（避免历史版本一夜之间全变红），把"证明不了"如实暴露给调用方。
    """

    return not _normalize_fingerprint(bound) and bool(_normalize_fingerprint(current))


def coerce_positive_int(value: Any) -> int | None:
    """Convert an untrusted identifier to a positive integer when possible."""

    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def compute_freshness(
    *,
    release_content_hash: str | None,
    release_quality_status: str = "passed",
    current_schema_fingerprint: Any = None,
    bound_schema_fingerprint: Any = None,
    current_target_hash: Any = None,
    bound_target_hash: Any = None,
    current_preview_fingerprint: Any = None,
    bound_preview_fingerprint: Any = None,
    current_data_fingerprint: Any = None,
    bound_data_fingerprint: Any = None,
    current_llm_runtime_fingerprint: Any = None,
    bound_llm_runtime_fingerprint: Any = None,
    current_prompt_fingerprint: Any = None,
    bound_prompt_fingerprint: Any = None,
    # 用户 2026-09-30：第 7 维「本体结构」。原来 6 维里没有本体，导致
    # **AI 改完本体（属性/关系/身份规则）后，发布版本的 freshness 不变** ⇒ 旧结论被当成新鲜。
    current_ontology_fingerprint: Any = None,
    bound_ontology_fingerprint: Any = None,
) -> dict[str, Any]:
    """Project current runtime freshness without changing release-time quality.

    ``release_quality_status`` is the immutable conclusion captured when the
    version was published. Runtime changes only affect ``status`` and target
    eligibility, so an already passed release remains visibly passed even when
    a source schema or target capability has drifted.
    """

    quality_status = str(release_quality_status or "legacy_unverified").strip().lower()
    stale_reasons: list[str] = []
    unproven_dimensions: list[str] = []
    if _fingerprint_changed(current_schema_fingerprint, bound_schema_fingerprint):
        stale_reasons.append("source_schema")
    if _fingerprint_changed(current_data_fingerprint, bound_data_fingerprint):
        stale_reasons.append("source_data")
    if _fingerprint_changed(current_target_hash, bound_target_hash):
        stale_reasons.append("target_context")
    if _fingerprint_changed(current_preview_fingerprint, bound_preview_fingerprint):
        stale_reasons.append("data_preview")
    if _fingerprint_changed(current_llm_runtime_fingerprint, bound_llm_runtime_fingerprint):
        stale_reasons.append("llm_runtime")
    if _fingerprint_changed(current_prompt_fingerprint, bound_prompt_fingerprint):
        stale_reasons.append("prompt")
    if _fingerprint_changed(current_ontology_fingerprint, bound_ontology_fingerprint):
        stale_reasons.append("ontology_structure")
    # 「证明不了新鲜」的维度：发布时没记录，但当前有值 —— 只标注、不改判（见 _fingerprint_unproven）。
    for dimension, current_value, bound_value in (
        ("source_schema", current_schema_fingerprint, bound_schema_fingerprint),
        ("source_data", current_data_fingerprint, bound_data_fingerprint),
        ("target_context", current_target_hash, bound_target_hash),
        ("data_preview", current_preview_fingerprint, bound_preview_fingerprint),
        ("llm_runtime", current_llm_runtime_fingerprint, bound_llm_runtime_fingerprint),
        ("prompt", current_prompt_fingerprint, bound_prompt_fingerprint),
        ("ontology_structure", current_ontology_fingerprint, bound_ontology_fingerprint),
    ):
        if _fingerprint_unproven(current_value, bound_value):
            unproven_dimensions.append(dimension)

    if quality_status == "legacy_unverified":
        status = "unverified"
    elif stale_reasons:
        status = "stale"
    else:
        status = "fresh"

    if quality_status == "passed":
        target_eligibility = "stale" if stale_reasons else "ready"
    else:
        # A waived, blocked, validating, or historical release is never
        # promoted to a synchronizable target by a read-only projection.
        target_eligibility = "blocked"

    return {
        "status": status,
        "release_quality_status": quality_status,
        "release_content_hash": str(release_content_hash or ""),
        "stale_reasons": stale_reasons,
        "unproven_dimensions": unproven_dimensions,
        "target_eligibility": target_eligibility,
    }


def _version_manifest(record: Any) -> dict[str, Any]:
    manifest = getattr(record, "release_manifest", None)
    return dict(manifest) if isinstance(manifest, Mapping) else {}


def _version_release_content_hash(record: Any, manifest: Mapping[str, Any] | None = None) -> str:
    source = manifest if isinstance(manifest, Mapping) else _version_manifest(record)
    return str(
        getattr(record, "release_content_hash", None)
        or getattr(record, "content_hash", None)
        or source.get("release_content_hash")
        or ""
    ).strip()


def _legacy_release_content_payload(record: Any, manifest: Mapping[str, Any]) -> dict[str, Any]:
    semantic = manifest.get("semantic_revision") if isinstance(manifest.get("semantic_revision"), Mapping) else {}
    mapping = manifest.get("mapping_bundle") if isinstance(manifest.get("mapping_bundle"), Mapping) else {}
    return {
        "semantic_revision_id": getattr(record, "semantic_revision_id", None) or semantic.get("id"),
        "semantic_revision_hash": semantic.get("hash"),
        "mapping_bundle_id": getattr(record, "mapping_bundle_id", None) or mapping.get("id"),
        "mapping_bundle_hash": mapping.get("hash"),
        "mapping_rule_versions": manifest.get("mapping_rule_versions") or [],
        "source_schema_refs": manifest.get("source_schema_refs") or [],
    }


def build_schema_context_fingerprint(refs: Any) -> str:
    rows = []
    for item in refs if isinstance(refs, (list, tuple)) else []:
        if not isinstance(item, Mapping):
            continue
        fingerprint = str(
            item.get("schema_fingerprint")
            or item.get("schema_hash")
            or item.get("fingerprint")
            or ""
        ).strip()
        if not fingerprint:
            continue
        rows.append({
            "datasource_id": item.get("datasource_id"),
            "table_name": item.get("table_name") or item.get("table_ref"),
            "schema_fingerprint": fingerprint,
        })
    if not rows:
        return ""
    if len(rows) == 1:
        return str(rows[0]["schema_fingerprint"])
    rows.sort(key=lambda item: (
        str(item.get("datasource_id") or ""),
        str(item.get("table_name") or ""),
        str(item.get("schema_fingerprint") or ""),
    ))
    return _digest(rows)


def build_data_context_fingerprint(refs: Any) -> str:
    rows = []
    for item in refs if isinstance(refs, (list, tuple)) else []:
        if not isinstance(item, Mapping):
            continue
        fingerprint = str(item.get("data_fingerprint") or item.get("data_hash") or "").strip()
        revision_id = item.get("data_revision_id")
        if not fingerprint and revision_id is None:
            continue
        rows.append({
            "datasource_id": item.get("datasource_id"),
            "table_name": item.get("table_name") or item.get("table_ref"),
            "data_revision_id": revision_id,
            "data_fingerprint": fingerprint,
        })
    if not rows:
        return ""
    return _digest(sorted(rows, key=lambda item: (
        str(item.get("datasource_id") or ""),
        str(item.get("table_name") or ""),
        str(item.get("data_revision_id") or ""),
    )))


def build_table_schema_fingerprint(columns: Any) -> str:
    """Create the canonical fingerprint used by release and history paths."""

    fields = []
    for item in columns if isinstance(columns, list) else []:
        if not isinstance(item, Mapping):
            continue
        metadata = item.get("metadata") if isinstance(item.get("metadata"), Mapping) else {}
        fields.append({
            "id": item.get("name") or item.get("field_id"),
            "type": item.get("type") or item.get("normalized_type"),
            "source_type": item.get("source_type"),
            "nullable": item.get("nullable"),
            "default": item.get("default") if "default" in item else item.get("default_value"),
            "length": item.get("length"),
            "precision": item.get("precision"),
            "scale": item.get("scale"),
            "is_primary_key": item.get("is_primary_key") or item.get("primary_key"),
            "is_foreign_key": item.get("is_foreign_key"),
            "relation_target": metadata.get("relation_target"),
        })
    return _digest(sorted(fields, key=lambda item: str(item.get("id") or "")))


def build_target_context_fingerprint(targets: Any) -> str:
    """Hash public target metadata without credentials or runtime rows."""

    normalized = []
    for item in targets if isinstance(targets, (list, tuple)) else []:
        if not isinstance(item, Mapping):
            continue
        normalized.append({
            key: _json_safe(item.get(key))
            for key in (
                "id",
                "target_key",
                "name",
                "target_type",
                "endpoint",
                "auth_type",
                "config",
                "is_active",
                "is_primary",
            )
            if item.get(key) is not None
        })
    normalized.sort(key=lambda item: (
        str(item.get("id") or ""),
        str(item.get("target_key") or ""),
    ))
    return _digest(normalized) if normalized else ""


async def resolve_current_target_context(db: Any, *, project_id: int) -> dict[str, Any]:
    """Read target metadata from the data-sync control plane."""

    try:
        from services.data_sync_plugin_client import DataSyncPluginClient

        payload = await DataSyncPluginClient().list_targets(project_id=int(project_id))
        targets = payload.get("items") if isinstance(payload, Mapping) else payload
        targets = [dict(item) for item in targets if isinstance(item, Mapping)]
        return {"targets": targets, "fingerprint": build_target_context_fingerprint(targets)}
    except Exception as exc:  # The version read remains available, but stale is conservative.
        logger.warning("Unable to resolve current publication targets: project_id=%s: %s", project_id, exc)
        return {"targets": [], "fingerprint": "", "unavailable": True}


async def resolve_current_llm_runtime_fingerprint(db: Any) -> str:
    """Hash active default/lightweight model configuration from the DB."""

    try:
        from app.models import LLMConfig

        rows = (await db.execute(
            select(LLMConfig)
            .where(LLMConfig.is_active.is_(True), LLMConfig.scene.in_(("default", "lightweight")))
            .order_by(LLMConfig.scene.asc(), LLMConfig.priority.asc(), LLMConfig.id.asc())
        )).scalars().all()
        payload = [{
            "id": row.id,
            "scene": row.scene,
            "model_name": row.model_name,
            "base_url": row.base_url,
            "config": row.config or {},
            "updated_at": _json_safe(row.updated_at),
        } for row in rows]
        return _digest(payload) if payload else ""
    except Exception as exc:
        logger.warning("Unable to resolve current LLM configuration: %s", exc)
        return ""


async def resolve_current_prompt_fingerprint(db: Any, *, project_id: int) -> str:
    """Hash the governed Prompt asset actually used by LLM structuring."""

    del db, project_id
    try:
        from services.ai_runtime.prompt_assets import load_builtin_prompt

        prompt_key = "mapping_rule_design.llm_structuring_sample_validation"
        payload = load_builtin_prompt(prompt_key)
        return _digest({
            "prompt_key": prompt_key,
            "asset_ref": payload.get("asset_ref") or {},
            "system_prompt_template": payload.get("system_prompt_template") or "",
            "user_prompt_template": payload.get("user_prompt_template") or "",
        })
    except Exception as exc:
        logger.warning("Unable to resolve current LLM structuring Prompt asset: %s", exc)
        return ""


def build_llm_structuring_runtime_fingerprint(
    *,
    llm_runtime_fingerprint: Any = None,
    prompt_fingerprint: Any = None,
) -> str:
    """Build the opaque cache scope for one model/Prompt runtime."""

    values = {
        "llm_runtime_fingerprint": str(llm_runtime_fingerprint or "").strip(),
        "prompt_fingerprint": str(prompt_fingerprint or "").strip(),
    }
    return _digest(values) if any(values.values()) else ""


async def resolve_current_preview_fingerprint(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    llm_runtime_fingerprint: str = "",
    prompt_fingerprint: str = "",
) -> str:
    """Resolve the current preview input address without executing extraction.

    The preview service resolves a stored snapshot by rule, source metadata and runtime
    revision, without reading source rows or running extraction. Unversioned external
    row changes cannot be inferred from a schema timestamp.
    """

    try:
        from app.services.ontology_data_preview_service import get_ontology_data_preview

        preview = await get_ontology_data_preview(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            limit=20,
            force_refresh=False,
            llm_runtime_fingerprint=str(llm_runtime_fingerprint or ""),
            prompt_fingerprint=str(prompt_fingerprint or ""),
            snapshot_only=True,
        )
        snapshot = preview.get("snapshot") if isinstance(preview, Mapping) else None
        return str(
            (snapshot or {}).get("fingerprint") or ""
            if isinstance(snapshot, Mapping)
            else ""
        ).strip()
    except Exception as exc:
        logger.warning(
            "Unable to resolve current preview fingerprint: project_id=%s ontology_id=%s: %s",
            project_id,
            ontology_id,
            exc,
        )
        return ""


def build_version_freshness(
    record: Any,
    *,
    current_schema_fingerprint: Any = None,
    current_data_fingerprint: Any = None,
    current_target_hash: Any = None,
    current_preview_fingerprint: Any = None,
    current_llm_runtime_fingerprint: Any = None,
    current_prompt_fingerprint: Any = None,
    # 用户 2026-09-30：第 7 维「本体结构」（见 compute_freshness 注释）。
    current_ontology_fingerprint: Any = None,
) -> dict[str, Any]:
    """Compute the read-time freshness projection for one immutable version."""

    manifest = _version_manifest(record)
    validation = manifest.get("validation") if isinstance(manifest.get("validation"), Mapping) else {}
    mapping_snapshot = (
        manifest.get("mapping_snapshot")
        if isinstance(manifest.get("mapping_snapshot"), Mapping)
        else {}
    )
    source_schema_refs = manifest.get("source_schema_refs")
    if not isinstance(source_schema_refs, list) or not source_schema_refs:
        source_schema_refs = (
            mapping_snapshot.get("source_schema_refs")
            or mapping_snapshot.get("sources")
            or []
        )
    bound_schema_fingerprint = build_schema_context_fingerprint(
        source_schema_refs
    )
    bound_data_fingerprint = (
        validation.get("data_fingerprint")
        or manifest.get("data_fingerprint")
        or build_data_context_fingerprint(manifest.get("data_context_refs"))
        or build_data_context_fingerprint(source_schema_refs)
    )
    bound_target_hash = validation.get("target_context_hash") or manifest.get("target_context_hash")
    bound_preview_fingerprint = (
        validation.get("preview_fingerprint")
        or manifest.get("preview_fingerprint")
    )
    bound_llm_runtime_fingerprint = (
        validation.get("llm_runtime_fingerprint")
        or manifest.get("llm_runtime_fingerprint")
    )
    bound_prompt_fingerprint = (
        validation.get("prompt_fingerprint")
        or manifest.get("prompt_fingerprint")
    )
    # 本体结构维：发布时若记了就用记录值；没记（老版本）**留空**。
    # ⚠️ 2026-09-30 自查发现的误报：曾经用 `semantic_revision:<id>` 当弱兜底，但它的**形状**与
    # `build_ontology_context_fingerprint` 产出的 `版本号|updated_at` 不同 ⇒ 二者永不相等
    # ⇒ **所有老版本都会被误报为 stale**（真机 366 实测：v0.3 报 stale_reasons 含 ontology_structure，
    # 而它其实只是"发布时没记这一维"）。按"不追溯阻断、只标 unproven"的口径，这里必须留空。
    bound_ontology_fingerprint = (
        validation.get("ontology_fingerprint")
        or manifest.get("ontology_fingerprint")
        or ""
    )

    return compute_freshness(
        release_content_hash=_version_release_content_hash(record, manifest),
        release_quality_status=getattr(record, "release_quality_status", None)
        or manifest.get("release_quality_status")
        or "legacy_unverified",
        current_schema_fingerprint=current_schema_fingerprint,
        bound_schema_fingerprint=bound_schema_fingerprint,
        current_data_fingerprint=current_data_fingerprint,
        bound_data_fingerprint=bound_data_fingerprint,
        current_target_hash=current_target_hash,
        bound_target_hash=bound_target_hash,
        current_preview_fingerprint=current_preview_fingerprint,
        bound_preview_fingerprint=bound_preview_fingerprint,
        current_llm_runtime_fingerprint=current_llm_runtime_fingerprint,
        bound_llm_runtime_fingerprint=bound_llm_runtime_fingerprint,
        current_prompt_fingerprint=current_prompt_fingerprint,
        bound_prompt_fingerprint=bound_prompt_fingerprint,
        current_ontology_fingerprint=current_ontology_fingerprint,
        bound_ontology_fingerprint=bound_ontology_fingerprint,
    )


def build_ontology_context_fingerprint(version: Any, *, updated_at: Any = None) -> str:
    """本体结构指纹（第 7 维）：用「版本号 + 结构最后修改时间」表达，便宜且客观。

    为什么不用模型快照哈希：这一步要在**读接口**里对每个版本现算，取全量 model_json 太重；
    而改造本体（属性/关系/身份规则）一定会更新本体行的 ``updated_at``。
    宁可**误报**（多提示一次"建议重验"）也不放过 —— 与我们"数据条件不阻断、结论必须可见"的口径一致。
    """

    if version is None:
        return ""
    version_text = str(getattr(version, "version", "") or "").strip()
    stamp = updated_at if updated_at is not None else getattr(version, "updated_at", None)
    stamp_text = stamp.isoformat() if hasattr(stamp, "isoformat") else str(stamp or "").strip()
    if not version_text and not stamp_text:
        return ""
    return f"{version_text}|{stamp_text}"


# 2026-09-30 自查：原先这里有一个 `_bound_ontology_fingerprint_from_record`（用 `semantic_revision:<id>` 兜底），
# 但它与 `build_ontology_context_fingerprint` 的 `版本号|updated_at` 形状不同 ⇒ 永不相等 ⇒ 老版本被误报 stale。
# 已删除：老版本一律留空 bound，由 freshness 标 `unproven_dimensions` 如实表达"证明不了新鲜"。


async def backfill_legacy_release(
    db: Any,
    version: Any,
    *,
    commit: bool = False,
) -> Any:
    """Backfill metadata for a pre-validation published version.

    Historical rows intentionally remain ``legacy_unverified`` and are never
    assigned a validation snapshot or a fabricated pass result. The existing
    ``content_hash`` is reused as the release-content identity when available;
    otherwise a stable manifest hash is generated and stored in the release
    manifest for later evidence collection.
    """

    record = version
    if isinstance(version, (int, str)):
        record = await db.scalar(
            select(OntologyVersion).where(OntologyVersion.id == int(version))
        )
    if record is None:
        raise ValueError("本体正式版本不存在")
    release_kind = str(getattr(record, "release_kind", "published") or "published").strip().lower()
    if release_kind != "published":
        raise ValueError("只有正式发布版本可以执行历史回填")

    manifest = _version_manifest(record)
    release_content_hash = _version_release_content_hash(record, manifest)
    if not release_content_hash:
        release_content_hash = build_release_content_hash(_legacy_release_content_payload(record, manifest))
        # OntologyVersion uses ``content_hash`` as the persisted release
        # identity. Keep the newer alias on lightweight/future model objects.
        if hasattr(type(record), "content_hash") or hasattr(record, "content_hash"):
            record.content_hash = release_content_hash
    try:
        setattr(record, "release_content_hash", release_content_hash)
    except Exception:
        pass

    manifest.setdefault("release_content_hash", release_content_hash)
    manifest["legacy_backfill"] = {
        "status": "legacy_unverified",
        "evidence_source": "legacy_backfill",
        "validation_snapshot_id": None,
        "reason": "该版本在新版本体组合发布校验启用前已经发布，未补造通过结论。",
    }
    record.release_manifest = manifest
    # Never attach an old or synthetic snapshot to a legacy row.
    if hasattr(record, "release_validation_snapshot_id"):
        record.release_validation_snapshot_id = None
    if str(getattr(record, "release_quality_status", "") or "").strip().lower() not in {
        "passed",
        "released_with_waiver",
    }:
        record.release_quality_status = "legacy_unverified"
    await db.flush()
    if commit and hasattr(db, "commit"):
        await db.commit()
    return record


def build_validation_input_fingerprint(
    *,
    release_content_hash: str,
    policy_version: str,
    source_context_hash: str,
    target_context_hash: str,
    preview_fingerprint: str,
    llm_runtime_fingerprint: str,
    # 用户 2026-09-30：本体结构指纹（第 7 维）。参与输入指纹 ⇒ 本体变了就不复用旧校验快照。
    ontology_fingerprint: str = "",
) -> str:
    # 校验管线语义版本参与输入指纹：校验计算口径变化后，旧快照不得被
    # “同输入复用”命中，必须重新生成新的不可变校验快照。
    return _digest({
        "validation_pipeline_version": _VALIDATION_INPUT_PIPELINE_VERSION,
        "relationship_source_validation_contract": RELATIONSHIP_SOURCE_VALIDATION_CONTRACT,
        "mapping_operator_contract": MAPPING_OPERATOR_CONTRACT_VERSION,
        "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
        "release_content_hash": str(release_content_hash or ""),
        "policy_version": str(policy_version or ""),
        "source_context_hash": str(source_context_hash or ""),
        "target_context_hash": str(target_context_hash or ""),
        "preview_fingerprint": str(preview_fingerprint or ""),
        "llm_runtime_fingerprint": str(llm_runtime_fingerprint or ""),
        "ontology_fingerprint": str(ontology_fingerprint or ""),
    })


def build_finding_hash(finding: Mapping[str, Any] | None) -> str:
    source = dict(finding or {})
    return _digest({key: _json_safe(source.get(key)) for key in _FINDING_HASH_KEYS})


def build_validation_snapshot_hash(payload: Mapping[str, Any] | None) -> str:
    """Bind one immutable validation result to its input and ordered Findings."""

    source = dict(payload or {})
    return _digest({
        "candidate_id": source.get("candidate_id"),
        "validation_no": source.get("validation_no"),
        "input_fingerprint": source.get("input_fingerprint"),
        "release_content_hash": source.get("release_content_hash"),
        "policy_key": source.get("policy_key"),
        "policy_version": source.get("policy_version"),
        "finding_hashes": list(source.get("finding_hashes") or []),
        "quality_status": source.get("quality_status"),
    })


def classify_quality_status(values: Iterable[Any]) -> str:
    severities: list[str] = []
    for value in values:
        if isinstance(value, Mapping):
            if not release_finding_blocks_version_publish(value):
                continue
            severity = value.get("severity")
            if str(severity or "").strip().lower() == "error" and not release_finding_is_waivable(value):
                return "blocked"
        else:
            severity = value
        normalized = str(severity or "").strip().lower()
        if normalized:
            severities.append(normalized)
    if "fatal" in severities:
        return "blocked"
    if "error" in severities:
        return "waiver_required"
    return "passed"


def summarize_findings(findings: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [dict(item) for item in findings]
    failed = [
        item for item in rows
        if str(item.get("status") or "").strip().lower() in {"failed", "skipped"}
    ]
    quality_status = classify_quality_status(failed)
    return {
        "total": len(rows),
        "passed": sum(1 for item in rows if item.get("status") == "passed"),
        "failed": sum(1 for item in rows if item.get("status") == "failed"),
        "skipped": sum(1 for item in rows if item.get("status") == "skipped"),
        "info": sum(1 for item in failed if item.get("severity") == "info"),
        "warning": sum(1 for item in failed if item.get("severity") == "warning"),
        "error": sum(1 for item in failed if item.get("severity") == "error"),
        "fatal": sum(1 for item in failed if item.get("severity") == "fatal"),
        "quality_status": quality_status,
    }


def build_modeling_scope_findings(
    *,
    scope_hash: str,
    conflicts: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Translate unresolved modeling-scope conflicts into release blockers."""

    findings = []
    for conflict in conflicts:
        row = dict(conflict)
        target_ref = {
            "kind": row.get("kind"),
            "mapping_id": row.get("mapping_id"),
            "rule_version_id": row.get("rule_version_id"),
            "rule_version_ids": row.get("rule_version_ids") or [],
            "resource_key": row.get("resource_key"),
        }
        findings.append(
            {
                "check_key": "ontology_modeling_scope_conflict",
                "check_version": "v1",
                "status": "failed",
                "severity": "error",
                "category": "本体建模范围",
                "principle_code": "ONTOLOGY_MODELING_SCOPE",
                "principle_title": "发布来源必须属于当前本体建模范围",
                "principle_description": "活动映射和规则不得消费项目已明确排除的来源。",
                "target_ref": target_ref,
                "evidence_refs": [],
                "expected_result": {"scope_conflict_count": 0},
                "actual_result": {"scope_hash": scope_hash, "conflict": row},
                "impact": "继续发布会让本体产物消费用户已排除的来源。",
                "recommendation": "将精确来源保留为参与例外，或按范围软停用映射后重新验证。",
                "action_key": "open_modeling_scope_conflicts",
                "action_payload": target_ref,
                "waivable": False,
                "blocks_version_publish": True,
                "blocks_data_sync": True,
            }
        )
    return findings


def _typed_preview_value_for_dialect(value: Any, target_type: Any) -> Any:
    """把预览快照里被 JSON 序列化的数值字符串还原成数值类型再做方言判定。

    只还原**规范数值文本**（``115200.00`` / ``-3`` / ``1e5``）：映射执行器在写快照前
    已经用目标类型断言校验过类型化值，这里面对的是序列化后的展示形态。真正的坏值
    （``abc``、``1,234``）不在还原范围，仍由方言断言照旧拦下。
    """

    if not isinstance(value, str):
        return value
    from services.field_type_contract import canonical_governance_type

    governance = canonical_governance_type(target_type)
    if governance not in {"int", "bigint", "double", "decimal"}:
        return value
    text = value.strip()
    if not _NUMERIC_TEXT_RE.fullmatch(text):
        return value
    try:
        parsed = Decimal(text)
    except (InvalidOperation, ValueError):
        return value
    if not parsed.is_finite():
        return value
    if governance in {"int", "bigint"}:
        return int(parsed) if parsed == parsed.to_integral_value() else value
    return parsed


_NUMERIC_TEXT_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def build_target_dialect_finding(
    *,
    preview: Mapping[str, Any],
    targets: Iterable[Any],
) -> dict[str, Any] | None:
    """校验预览输出值是否符合目标方言（M3/MySQL/PostgreSQL）的类型与格式。

    执行器已把最终断言收紧为三方交集规范，这里对预览的每格输出值再做一次
    目标方言级闸门：只要有一个样例值写不进任一目标库的物理列，就生成
    ``blocks_data_sync=True`` 的阻断发现，避免「样例试跑通过但同步写库失败」。

    **数值字符串要先还原成数值类型再判定**（2026-09-21 真机 129）：预览快照是 JSON，
    映射执行器产出的 ``Decimal``（直连映射按目标类型归约后的形态，同步端同样按数值写入）
    在落快照时被序列化成字符串，直接拿字符串过方言断言就会得到"值 '115200.00' 不是数值"
    这类**假阻断**（真机 196/129 共 151 条）。这里只对"规范数值文本"做类型还原，
    ``abc`` 这类坏值仍然照旧失败；契约本身不放松（``assert_output_matches_dialect``
    仍然拒绝数值字符串，映射执行器的类型断言才是"是否是数值"的仲裁者）。
    """
    from services.target_dialect_contract import assert_output_matches_dialect

    dialects: list[str] = []
    for item in (targets if isinstance(targets, (list, tuple)) else []):
        if not isinstance(item, Mapping):
            continue
        target_type = str(item.get("target_type") or item.get("type") or "").strip().lower()
        if target_type in {"onn", "m3"}:
            dialects.append("m3")
        elif target_type in {"mysql", "postgresql"}:
            dialects.append(target_type)
    dialects = sorted(set(dialects))
    if not dialects:
        return None

    preview_dict = dict(preview) if isinstance(preview, Mapping) else {}
    tables = preview_dict.get("tables") if isinstance(preview_dict.get("tables"), list) else []
    failures: list[dict[str, Any]] = []
    checked = 0
    for table in tables:
        if not isinstance(table, dict):
            continue
        columns = table.get("columns") if isinstance(table.get("columns"), list) else []
        column_types: dict[str, str] = {}
        for column in columns:
            if not isinstance(column, dict):
                continue
            key = str(column.get("key") or column.get("attribute_key") or "").strip()
            data_type = str(
                column.get("data_type") or column.get("target_type") or column.get("type") or ""
            ).strip()
            if key and data_type:
                column_types[key] = data_type
        rows = table.get("rows") if isinstance(table.get("rows"), list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            values = row.get("values") if isinstance(row.get("values"), dict) else {}
            # Failed sample conversions retain the intermediate value for
            # diagnosis. These cells are skipped by the executor and are not
            # target output; keep their evidence in aggregated_preview.
            skipped_keys = {
                str(issue.get("attribute_key") or "")
                for issue in (row.get("cell_issues") or [])
                if isinstance(issue, Mapping) and issue.get("sample_skipped") is True
            }
            for key, value in values.items():
                data_type = column_types.get(str(key))
                if not data_type or value is None or str(key) in skipped_keys:
                    continue
                checked += 1
                checked_value = _typed_preview_value_for_dialect(value, data_type)
                for dialect in dialects:
                    try:
                        assert_output_matches_dialect(
                            checked_value,
                            target_type=data_type,
                            dialect=dialect,
                        )
                    except ValueError as exc:
                        failures.append({
                            "table": table.get("source_table") or table.get("key"),
                            "attribute_key": key,
                            "value": value,
                            "data_type": data_type,
                            "dialect": dialect,
                            "message": str(exc),
                        })
                        break
    if not failures:
        return None

    snapshot = preview_dict.get("snapshot")
    snapshot_id = snapshot.get("id") if isinstance(snapshot, dict) else None
    return {
        "check_key": "target_dialect_output",
        "check_version": "v1",
        "status": "failed",
        "severity": "error",
        # 用户 2026-09-30：**面向用户改成人话** —— 原来 category/principle 用的是"目标方言输出"
        # 这类内部术语（界面上拼成「目标方言输出未通过」），业务用户完全看不懂。
        # 口径不变（仍是"字段值必须能按目标库类型/格式写入"），只换措辞。
        "category": "字段值写不进目标库",
        "principle_code": "TARGET_DIALECT_OUTPUT",
        "principle_title": "字段值必须能写入目标库",
        "principle_description": "抽查发布样例时发现有字段值写不进目标库（M3 / MySQL / PostgreSQL）：值的格式或类型与目标列对不上，发布后会写不进去或写错。",
        "target_ref": {},
        "evidence_refs": [{"type": "ontology_data_preview", "id": snapshot_id}],
        "expected_result": {"dialect_output_failure_count": 0},
        "actual_result": {
            "checked_value_count": checked,
            "dialect_output_failure_count": len(failures),
            "dialects": dialects,
            "failures": failures[:20],
        },
        "impact": "样例映射输出不符合目标库类型/格式，同步会写入失败或产生脏数据。",
        "recommendation": "同步到受影响目标前，请核对相应字段值和目标列类型。",
        "waivable": False,
        "blocks_version_publish": False,
        "blocks_data_sync": True,
    }


def serialize_validation_snapshot(snapshot: Any, *, publish_quality: str | None = None) -> dict[str, Any]:
    return {
        "id": getattr(snapshot, "id", None),
        "project_id": getattr(snapshot, "project_id", None),
        "ontology_id": getattr(snapshot, "ontology_id", None),
        "candidate_id": getattr(snapshot, "candidate_id", None),
        "ontology_version_id": getattr(snapshot, "ontology_version_id", None),
        "validation_no": getattr(snapshot, "validation_no", None),
        "policy_key": getattr(snapshot, "policy_key", None),
        "policy_version": getattr(snapshot, "policy_version", None),
        "release_content_hash": getattr(snapshot, "release_content_hash", None),
        "input_fingerprint": getattr(snapshot, "input_fingerprint", None),
        "source_context_hash": getattr(snapshot, "source_context_hash", None),
        "target_context_hash": getattr(snapshot, "target_context_hash", None),
        "llm_runtime_fingerprint": getattr(snapshot, "llm_runtime_fingerprint", None),
        "preview_snapshot_id": getattr(snapshot, "preview_snapshot_id", None),
        "publication_plan_checksum": getattr(snapshot, "publication_plan_checksum", None),
        "status": getattr(snapshot, "status", None),
        "quality_status": publish_quality or getattr(snapshot, "quality_status", None),
        "summary": {
            **(getattr(snapshot, "summary", None) or {}),
            **({"quality_status": publish_quality} if publish_quality else {}),
        },
        "snapshot_hash": getattr(snapshot, "snapshot_hash", None),
        "created_by": getattr(snapshot, "created_by", None),
        "created_at": _json_safe(getattr(snapshot, "created_at", None)),
        "completed_at": _json_safe(getattr(snapshot, "completed_at", None)),
        "error_details": getattr(snapshot, "error_details", None) or {},
    }


def serialize_validation_finding(finding: Any) -> dict[str, Any]:
    principle = {
        "code": getattr(finding, "principle_code", None),
        "title": getattr(finding, "principle_title", None),
        "description": getattr(finding, "principle_description", None) or "",
    }
    result = {
        "expected": getattr(finding, "expected_result", None) or {},
        "actual": getattr(finding, "actual_result", None) or {},
    }
    return {
        "id": getattr(finding, "id", None),
        "snapshot_id": getattr(finding, "snapshot_id", None),
        "check_key": getattr(finding, "check_key", None),
        "rule_owner": result["actual"].get("rule_owner"),
        "change_basis": result["actual"].get("change_basis"),
        "check_version": getattr(finding, "check_version", None),
        "category": getattr(finding, "category", None),
        "target_ref": getattr(finding, "target_ref", None) or {},
        "status": getattr(finding, "status", None),
        "severity": getattr(finding, "severity", None),
        "principle": principle,
        "principle_code": principle["code"],
        "principle_title": principle["title"],
        "principle_description": principle["description"],
        "evidence_refs": getattr(finding, "evidence_refs", None) or [],
        "result": result,
        "expected_result": result["expected"],
        "actual_result": result["actual"],
        "impact": getattr(finding, "impact", None) or "",
        "recommendation": getattr(finding, "recommendation", None) or "",
        "action_key": getattr(finding, "action_key", None),
        "action_payload": getattr(finding, "action_payload", None) or {},
        "skip_reason": getattr(finding, "skip_reason", None),
        "waivable": bool(getattr(finding, "waivable", False)),
        "blocks_version_publish": release_finding_blocks_version_publish(finding),
        "blocks_data_sync": bool(getattr(finding, "blocks_data_sync", False)),
        "finding_hash": getattr(finding, "finding_hash", None),
        "created_at": _json_safe(getattr(finding, "created_at", None)),
    }


@dataclass(frozen=True)
class ValidationEvaluation:
    findings: tuple[dict[str, Any], ...]
    quality_status: str
    summary: dict[str, Any]


def _assemble_candidate_findings(
    bundle: Mapping[str, Any],
    preview: dict[str, Any],
    *,
    technical_error: str | None = None,
) -> list[dict[str, Any]]:
    """Bundle findings plus the single preview-backed aggregated_preview finding.

    ``validate_release_bundle`` emits a placeholder passed finding for every
    policy check_key without matching bundle issues; the aggregated_preview
    evidence can only come from a real preview snapshot, so that placeholder
    is dropped here and replaced by the one authoritative finding below.
    """
    findings_payload = [
        item
        for item in validate_release_bundle(bundle)
        if str(item.get("check_key") or "").strip() != "aggregated_preview"
    ]
    findings_payload.append(
        ReleaseValidationService._preview_finding(preview, technical_error=technical_error)
    )
    return findings_payload


class ReleaseValidationService:
    """Shared normalization boundary used by API, worker and tests."""

    def __init__(self, db: Any = None, *, registry: ReleaseValidationRegistry | None = None) -> None:
        self.db = db
        self.registry = registry or ReleaseValidationRegistry()

    @staticmethod
    def _context_hash(value: Any) -> str:
        return _digest(value or {})

    @staticmethod
    def _candidate_bundle(candidate: Any) -> dict[str, Any]:
        stored = candidate.publication_plan if isinstance(getattr(candidate, "publication_plan", None), dict) else {}
        bundle = dict(stored)
        bundle.setdefault("project_id", getattr(candidate, "project_id", None))
        bundle.setdefault("ontology_id", getattr(candidate, "ontology_id", None))
        bundle.setdefault("semantic_revision_id", getattr(candidate, "semantic_revision_id", None))
        bundle.setdefault("mapping_bundle_id", getattr(candidate, "mapping_bundle_id", None))
        bundle.setdefault("ontology_snapshot", getattr(candidate, "model_snapshot", None) or {})
        bundle.setdefault("mapping_snapshot", getattr(candidate, "mapping_snapshot", None) or {})
        bundle.setdefault("source_schema_refs", getattr(candidate, "source_schema_refs", None) or [])
        bundle.setdefault("source_scans", getattr(candidate, "source_schema_refs", None) or [])
        bundle.setdefault("mapping_rule_version_ids", getattr(candidate, "mapping_rule_version_ids", None) or [])
        bundle.setdefault("quality_policy", getattr(candidate, "quality_policy", None) or {})
        bundle.setdefault("release_content_hash", getattr(candidate, "release_content_hash", None))
        collection_issues = (
            (getattr(candidate, "risk_summary", None) or {}).get("collection_issues")
            if isinstance(getattr(candidate, "risk_summary", None), dict)
            else []
        )
        if collection_issues:
            bundle.setdefault("issues", list(collection_issues))
        return bundle

    @staticmethod
    def _preview_finding(preview: dict[str, Any], *, technical_error: str | None = None) -> dict[str, Any]:
        summary = preview.get("summary") if isinstance(preview.get("summary"), dict) else {}
        failed_cells = int(summary.get("failed_cell_count") or 0)
        missing_rules = int(summary.get("missing_rule_count") or 0)
        if summary.get('reason') == 'bound_preview_missing':
            return {'check_key': 'aggregated_preview', 'status': 'skipped', 'severity': 'info',
                    'skip_reason': '没有当前来源和规则版本的预览快照，发布检查不会现场取样。',
                    'recommendation': '需要核对输出时，请先在数据预览页生成本版本的样例。',
                    'actual_result': summary, 'waivable': False, 'blocks_version_publish': False, 'blocks_data_sync': False}
        has_issues = bool(technical_error or failed_cells or missing_rules)
        if technical_error:
            actual_result = {"error": technical_error}
            impact = "无法生成表级预览依据，但不影响确定性映射规则与样例试跑的正确性门禁。"
            recommendation = "检查数据源访问和规则快照后重新运行预览。"
        elif failed_cells or missing_rules:
            actual_result = summary
            impact = "样例中存在未处理规则或单元格失败，可作为发布前修正提示。"
            if int(summary.get("sample_skipped_cell_count") or 0):
                impact += (
                    f"另有 {int(summary.get('sample_skipped_cell_count') or 0)} 个样例值无法按配置转换，"
                    "按样例问题跳过（不阻断发布，也不进本体治理阻断待办）。"
                )
            recommendation = "结合映射规则与样例试跑结果修复后重新预览。"
        else:
            actual_result = summary
            impact = ""
            if int(summary.get("sample_skipped_cell_count") or 0):
                impact = (
                    f"{int(summary.get('sample_skipped_cell_count') or 0)} 个样例值无法按配置转换，"
                    "按样例问题跳过（不阻断发布）。"
                )
            recommendation = "保留样例预览作为发布依据。"
        return {
            "check_key": "aggregated_preview",
            "status": "failed" if has_issues else "passed",
            "severity": "warning",
            "category": "聚合数据预览",
            "principle_code": "AGGREGATED_PREVIEW",
            "principle_title": "表级预览必须可复现",
            "principle_description": "按表聚合展示固定规则版本对受控样例的处理结果。",
            "actual_result": actual_result,
            "expected_result": {"missing_rule_count": 0, "failed_cell_count": 0},
            "impact": impact,
            "recommendation": recommendation,
            "evidence_refs": [{"type": "ontology_data_preview", "id": (preview.get("snapshot") or {}).get("id")}],
            "target_ref": {},
            "waivable": False,
            "blocks_version_publish": False,
            "blocks_data_sync": False,
        }

    async def validate_candidate(
        self,
        *,
        candidate_id: int,
        project_id: int,
        actor_id: int | None = None,
        force_refresh: bool = False,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Run deterministic checks and persist one immutable validation snapshot."""

        if self.db is None:
            raise ValueError("发布校验需要数据库会话")
        candidate = await self.db.scalar(
            select(OntologyReleaseCandidate).where(
                OntologyReleaseCandidate.id == int(candidate_id),
                OntologyReleaseCandidate.project_id == int(project_id),
            ).with_for_update().execution_options(populate_existing=True)
        )
        if candidate is None:
            raise ValueError("发布候选不存在或不属于当前项目")
        return await self.validate_locked_candidate(candidate, actor_id=actor_id, force_refresh=force_refresh, commit=commit)

    async def validate_locked_candidate(self, candidate, *, actor_id=None, force_refresh=False, commit=False):
        """Validate an inserted or FOR UPDATE locked candidate within its owning transaction."""
        if not force_refresh and (candidate.status != "validating" or candidate.validation_status != "running"):
            return {"candidate": candidate, "snapshot": None, "findings": [], "superseded": True}
        candidate_id, project_id = candidate.id, candidate.project_id
        # 重新检查必须产生新报告；仍由后台任务执行并保留预览内容寻址缓存。
        force_refresh = force_refresh or bool(candidate.active_validation_snapshot_id)
        candidate.validation_status = "running"
        candidate.status = "validating"
        await self.db.flush()

        bundle = self._candidate_bundle(candidate)
        release_content_hash = str(
            candidate.release_content_hash
            or bundle.get("release_content_hash")
            or build_release_content_hash(bundle)
        )
        release_source_context = {
            "source_schema_refs": list(candidate.source_schema_refs or []),
            "project_id": int(project_id),
            "ontology_id": int(candidate.ontology_id),
        }
        from services.ontology_modeling_scope import OntologyModelingScopeService

        modeling_scope_service = OntologyModelingScopeService(self.db)
        modeling_scope = await modeling_scope_service.resolve_project(int(project_id))
        modeling_scope_conflicts = await modeling_scope_service.list_conflicts(
            int(project_id),
            resolved_scope=modeling_scope,
        )
        modeling_scope_conflicts = [
            item
            for item in modeling_scope_conflicts
            if int(item.get("ontology_id") or 0) == int(candidate.ontology_id)
        ]
        release_source_context["modeling_scope"] = {
            "scope_hash": modeling_scope.scope_hash,
            "scope_revision": modeling_scope.revision,
        }
        # Preview content addressing is intentionally limited to facts that
        # the read-time freshness path can reproduce: mappings, exact rules,
        # bounded samples, source read state and the LLM runtime. The release
        # source refs remain separately bound in ``source_context_hash`` and
        # ``source_schema_refs`` so candidate-only metadata does not make a
        # just-published version appear stale immediately.
        preview_source_context: dict[str, Any] = {}
        quality_policy = dict(candidate.quality_policy) if isinstance(candidate.quality_policy, dict) else {}
        target_context = quality_policy.get("target_context") if isinstance(quality_policy.get("target_context"), (list, dict)) else None
        if isinstance(target_context, dict):
            target_context = target_context.get("targets")
        # Target connections belong to a sync request. A semantic release must also
        # work when the sync service is offline or no target has been configured.
        source_context_hash = self._context_hash(release_source_context)
        target_context_hash = (
            build_target_context_fingerprint(target_context)
            if isinstance(target_context, list)
            else ""
        )
        llm_runtime_fingerprint = str(quality_policy.get("llm_runtime_fingerprint") or "").strip()
        if not llm_runtime_fingerprint:
            llm_runtime_fingerprint = await resolve_current_llm_runtime_fingerprint(self.db)
            if llm_runtime_fingerprint:
                quality_policy["llm_runtime_fingerprint"] = llm_runtime_fingerprint
        prompt_fingerprint = str(quality_policy.get("prompt_fingerprint") or "").strip()
        if not prompt_fingerprint:
            prompt_fingerprint = await resolve_current_prompt_fingerprint(
                self.db,
                project_id=int(project_id),
            )
            if prompt_fingerprint:
                quality_policy["prompt_fingerprint"] = prompt_fingerprint
        preview: dict[str, Any] = {"summary": {"status": "not_run", "reason": "bound_preview_missing"}}
        technical_error: str | None = None
        # Only an explicit recheck attaches optional cached samples to the report.
        if force_refresh:
            try:
                from app.services.ontology_data_preview_service import get_ontology_data_preview

                preview = await get_ontology_data_preview(
                    self.db,
                    project_id=int(project_id),
                    ontology_id=int(candidate.ontology_id),
                    limit=int(quality_policy.get("preview_limit") or 20),
                    force_refresh=False,
                    created_by=actor_id,
                    rule_version_ids=list(candidate.mapping_rule_version_ids or []),
                    llm_runtime_fingerprint=llm_runtime_fingerprint,
                    prompt_fingerprint=prompt_fingerprint,
                    source_context=preview_source_context,
                    commit_snapshot=False,
                    snapshot_only=True,
                )
            except Exception as exc:  # Keep a technical failure visible in the report.
                technical_error = f"数据预览执行失败：{exc}"
                preview = {}
        preview_meta = preview.get("snapshot") if isinstance(preview.get("snapshot"), dict) else {}
        preview_fingerprint = str(preview_meta.get("fingerprint") or "").strip()
        quality_policy["preview_fingerprint"] = preview_fingerprint
        # 用户 2026-09-30（第 2 步）：发布校验时把**当前本体结构指纹**一起记下来 ——
        # ① 写进 quality_policy ⇒ 随 manifest 落库，成为后续 freshness 比对的 bound；
        # ② 参与 input_fingerprint ⇒ **本体变了就不会复用旧校验快照**（避免拿着旧结论当新校验）。
        ontology_fingerprint = ""
        try:
            ontology_row = await self.db.scalar(
                select(OntologyModel).where(OntologyModel.id == int(candidate.ontology_id))
            )
            if ontology_row is not None:
                updated_at = getattr(ontology_row, "updated_at", None)
                ontology_fingerprint = build_ontology_context_fingerprint(
                    ontology_row,
                    updated_at=updated_at,
                )
        except Exception as exc:  # 记不上就留空 ⇒ 后续会被标成 unproven，绝不假装新鲜
            logger.warning(
                "Unable to resolve ontology fingerprint for candidate %s: %s",
                getattr(candidate, "id", None),
                str(exc)[:200],
            )
        if ontology_fingerprint:
            quality_policy["ontology_fingerprint"] = ontology_fingerprint
        candidate.quality_policy = quality_policy
        input_fingerprint = build_validation_input_fingerprint(
            release_content_hash=release_content_hash,
            policy_version=self.registry.policy_version,
            source_context_hash=source_context_hash,
            target_context_hash=target_context_hash,
            preview_fingerprint=preview_fingerprint,
            llm_runtime_fingerprint=llm_runtime_fingerprint,
            ontology_fingerprint=ontology_fingerprint,
        )
        # 治理待办里被忽略的作用域（2026-09-21 ⑫ 用户拍板 (b)）：发布校验也要认它 ——
        # 否则用户在待办里忽略后，校验结论仍停在 waiver_required，确认发布要求正式豁免，
        # 与"忽略 = 任何地方都不再阻断"的口径冲突（预览/同步计划/同步预检/data-sync 都已认）。
        from services.ontology_governance_dispositions import (
            load_ignored_waiver_tokens,
            partition_by_waiver,
        )

        ignored_tokens = await load_ignored_waiver_tokens(self.db, project_id=int(project_id))
        if ignored_tokens:
            bundle["issues"] = partition_by_waiver(
                [item for item in (bundle.get("issues") or []) if isinstance(item, dict)],
                ignored_tokens,
            )[0]
            policy = dict(bundle.get("quality_policy")) if isinstance(bundle.get("quality_policy"), dict) else {}
            completion = dict(policy.get("ontology_completion")) if isinstance(policy.get("ontology_completion"), dict) else {}
            if completion:
                completion["blocking_issues"] = partition_by_waiver(
                    [
                        item
                        for item in (completion.get("blocking_issues") or [])
                        if isinstance(item, dict)
                    ],
                    ignored_tokens,
                )[0]
                if not completion["blocking_issues"]:
                    completion["sync_stage_ready"] = True
                policy["ontology_completion"] = completion
            if isinstance(policy.get("blocking_issues"), list):
                policy["blocking_issues"] = partition_by_waiver(
                    [item for item in policy["blocking_issues"] if isinstance(item, dict)],
                    ignored_tokens,
                )[0]
            remaining = list(completion.get("blocking_issues") or []) + list(
                policy.get("blocking_issues") or []
            )
            if (
                str(policy.get("release_readiness") or "").strip().lower()
                in {"blocked", "waiver_required"}
                and not remaining
            ):
                policy["release_readiness"] = "ready"
            bundle["quality_policy"] = policy
            # 冻结质量政策同样按当前忽略作用域落库（供确认发布/数据同步读取）
            quality_policy = {**quality_policy, **policy}
            candidate.quality_policy = quality_policy
        # A completed snapshot with the same immutable input is reusable; this is
        # the cache boundary that prevents repeated LLM structuring extraction.
        # ⚠️ 有忽略记录时不复用缓存：缓存指纹不含忽略作用域，复用会把"忽略前"的结论
        # 原样返回（真机踩过：忽略后重新校验仍 waiver_required）。
        cached = (
            None
            if force_refresh or ignored_tokens
            else await self.db.scalar(
                select(OntologyReleaseValidationSnapshot)
                .where(
                    OntologyReleaseValidationSnapshot.candidate_id == int(candidate_id),
                    OntologyReleaseValidationSnapshot.input_fingerprint == input_fingerprint,
                    OntologyReleaseValidationSnapshot.status == "completed",
                )
                .order_by(OntologyReleaseValidationSnapshot.validation_no.desc())
                .limit(1)
            )
        )
        if cached is not None:
            candidate.active_validation_snapshot_id = cached.id
            candidate.validation_status = "completed"
            candidate.status = validation_completion_status(cached.quality_status)
            candidate.release_quality_status = cached.quality_status
            candidate.quality_summary = cached.summary or {}
            if commit:
                await self.db.commit()
            else:
                await self.db.flush()
            return {
                "candidate": candidate,
                "snapshot": serialize_validation_snapshot(cached),
                "findings": await self.list_findings(
                    snapshot_id=int(cached.id),
                    project_id=int(project_id),
                    filters={},
                ),
                "reused": True,
            }

        bundle["release_content_hash"] = release_content_hash
        findings_payload = _assemble_candidate_findings(
            bundle,
            preview,
            technical_error=technical_error,
        )
        findings_payload.extend(
            build_modeling_scope_findings(
                scope_hash=modeling_scope.scope_hash,
                conflicts=modeling_scope_conflicts,
            )
        )
        dialect_finding = build_target_dialect_finding(
            preview=preview,
            targets=target_context,
        )
        if dialect_finding is not None:
            findings_payload.append(dialect_finding)
        finalized = [self._finalize_finding(item) for item in findings_payload]
        seen_targets: set[tuple[str, str]] = set()
        for index, item in enumerate(finalized):
            key = (str(item.get("check_key") or ""), str(item.get("target_ref_hash") or ""))
            if key in seen_targets:
                target_ref = dict(item.get("target_ref") or {})
                target_ref["finding_index"] = index
                item["target_ref"] = target_ref
                item["target_ref_hash"] = _digest(target_ref)
                item["finding_hash"] = build_finding_hash(item)
                key = (key[0], item["target_ref_hash"])
            seen_targets.add(key)
        summary = summarize_findings(finalized)
        summary["validation_pipeline_version"] = _VALIDATION_INPUT_PIPELINE_VERSION
        summary["relationship_source_validation_contract"] = RELATIONSHIP_SOURCE_VALIDATION_CONTRACT
        summary["mapping_operator_contract"] = MAPPING_OPERATOR_CONTRACT_VERSION
        summary["identity_attribute_contract"] = IDENTITY_ATTRIBUTE_CONTRACT_VERSION
        quality_status = str(summary["quality_status"])
        snapshot_status = "completed"
        summary["modeling_scope"] = {
            "scope_hash": modeling_scope.scope_hash,
            "scope_revision": modeling_scope.revision,
            "conflict_count": len(modeling_scope_conflicts),
        }
        validation_no = int(
            (await self.db.scalar(
                select(func.max(OntologyReleaseValidationSnapshot.validation_no)).where(
                    OntologyReleaseValidationSnapshot.candidate_id == int(candidate_id)
                )
            ) or 0)
        ) + 1
        snapshot_payload = {
            "candidate_id": int(candidate_id),
            "validation_no": validation_no,
            "input_fingerprint": input_fingerprint,
            "release_content_hash": release_content_hash,
            "policy_key": self.registry.policy_key,
            "policy_version": self.registry.policy_version,
            "finding_hashes": [item["finding_hash"] for item in finalized],
            "quality_status": quality_status,
        }
        snapshot = OntologyReleaseValidationSnapshot(
            project_id=int(project_id),
            ontology_id=int(candidate.ontology_id),
            candidate_id=int(candidate_id),
            validation_no=validation_no,
            policy_key=self.registry.policy_key,
            policy_version=self.registry.policy_version,
            release_content_hash=release_content_hash,
            input_fingerprint=input_fingerprint,
            source_context_hash=source_context_hash,
            target_context_hash=target_context_hash,
            llm_runtime_fingerprint=llm_runtime_fingerprint,
            preview_snapshot_id=preview_meta.get("id"),
            publication_plan_checksum=(candidate.publication_plan or {}).get("plan_checksum") if isinstance(candidate.publication_plan, dict) else None,
            status=snapshot_status,
            quality_status=quality_status,
            summary=summary,
            snapshot_hash=build_validation_snapshot_hash(snapshot_payload),
            created_by=actor_id,
            completed_at=utc_now() if snapshot_status == "completed" else None,
            error_details={"message": technical_error} if technical_error else {},
        )
        self.db.add(snapshot)
        await self.db.flush()
        finding_rows = []
        for item in finalized:
            finding_rows.append(OntologyReleaseValidationFinding(
                snapshot_id=int(snapshot.id),
                check_key=item["check_key"],
                check_version=item.get("check_version") or self.registry.policy_version,
                category=item.get("category") or "未分类",
                target_ref=item.get("target_ref") or {},
                target_ref_hash=item.get("target_ref_hash") or _digest(item.get("target_ref") or {}),
                status=item.get("status") or "failed",
                severity=item.get("severity") or "error",
                principle_code=item.get("principle_code") or item["check_key"],
                principle_title=item.get("principle_title") or item["check_key"],
                principle_description=item.get("principle_description") or "",
                evidence_refs=item.get("evidence_refs") or [],
                expected_result=item.get("expected_result") or {},
                actual_result=item.get("actual_result") or {},
                impact=item.get("impact") or "",
                recommendation=item.get("recommendation") or "",
                action_key=item.get("action_key"),
                action_payload=item.get("action_payload") or {},
                skip_reason=item.get("skip_reason"),
                waivable=bool(item.get("waivable", False)),
                blocks_version_publish=bool(item.get("blocks_version_publish", False)),
                blocks_data_sync=bool(item.get("blocks_data_sync", False)),
                finding_hash=item["finding_hash"],
            ))
        self.db.add_all(finding_rows)
        await self.db.flush()
        candidate.active_validation_snapshot_id = int(snapshot.id)
        candidate.validation_status = snapshot_status
        candidate.status = validation_completion_status(quality_status)
        candidate.release_quality_status = quality_status
        candidate.quality_summary = summary
        candidate.risk_summary = {
            **(candidate.risk_summary if isinstance(candidate.risk_summary, dict) else {}),
            "quality_status": quality_status,
            "blocking_issues": [
                item for item in finalized
                if item.get("status") in {"failed", "skipped"}
                and release_finding_blocks_version_publish(item)
            ],
        }
        self.db.add(AuditLog(
            user_id=actor_id,
            action="release_validation_failed" if snapshot_status == "failed" else "release_validation_completed",
            module="ontology_release",
            resource_type="ontology_release_validation_snapshot",
            resource_id=snapshot.id,
            new_value={
                "project_id": int(project_id),
                "ontology_id": int(candidate.ontology_id),
                "candidate_id": int(candidate.id),
                "snapshot_id": int(snapshot.id),
                "quality_status": quality_status,
            },
        ))
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return {
            "candidate": candidate,
            "snapshot": serialize_validation_snapshot(snapshot),
            "findings": [serialize_validation_finding(item) for item in finding_rows],
            "reused": False,
        }

    async def project_pending_publish_quality(self, snapshot_ids: Iterable[int]) -> dict[int, str]:
        """为待确认旧候选按当前规则显示发布结论，原始快照和哈希保持不变。"""
        ids = sorted(set(snapshot_ids))
        if not ids:
            return {}
        rows = (await self.db.execute(
            select(OntologyReleaseValidationFinding).where(
                OntologyReleaseValidationFinding.snapshot_id.in_(ids),
                OntologyReleaseValidationFinding.status.in_(("failed", "skipped")),
                OntologyReleaseValidationFinding.severity.in_(("error", "fatal")),
            )
        )).scalars().all()
        by_snapshot: dict[int, list[dict[str, Any]]] = {key: [] for key in ids}
        for row in rows:
            by_snapshot[row.snapshot_id].append(serialize_validation_finding(row))
        return {key: classify_quality_status(items) for key, items in by_snapshot.items()}

    async def list_snapshots(self, *, candidate_id: int, project_id: int) -> list[dict[str, Any]]:
        result = await self.db.execute(
            select(OntologyReleaseValidationSnapshot)
            .where(
                OntologyReleaseValidationSnapshot.candidate_id == int(candidate_id),
                OntologyReleaseValidationSnapshot.project_id == int(project_id),
            )
            .order_by(OntologyReleaseValidationSnapshot.validation_no.desc(), OntologyReleaseValidationSnapshot.id.desc())
        )
        rows = list(result.scalars().all())
        active = await self.db.scalar(select(OntologyReleaseCandidate.active_validation_snapshot_id).where(
            OntologyReleaseCandidate.id == int(candidate_id),
            OntologyReleaseCandidate.project_id == int(project_id),
            OntologyReleaseCandidate.status == "pending_confirmation",
            OntologyReleaseCandidate.validation_status == "completed",
        )) if any(item.quality_status in {"blocked", "waiver_required"} for item in rows) else None
        projection = await self.project_pending_publish_quality(
            item.id for item in rows if item.id == active and item.quality_status in {"blocked", "waiver_required"}
        )
        return [serialize_validation_snapshot(item, publish_quality=projection.get(item.id)) for item in rows]

    async def get_snapshot(self, *, snapshot_id: int, project_id: int) -> Any:
        return await self.db.scalar(
            select(OntologyReleaseValidationSnapshot).where(
                OntologyReleaseValidationSnapshot.id == int(snapshot_id),
                OntologyReleaseValidationSnapshot.project_id == int(project_id),
            )
        )

    async def list_findings(
        self,
        *,
        snapshot_id: int,
        project_id: int,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        options = filters if isinstance(filters, dict) else {}
        statement = select(OntologyReleaseValidationFinding).where(
            OntologyReleaseValidationFinding.snapshot_id == int(snapshot_id),
            OntologyReleaseValidationSnapshot.id == int(snapshot_id),
            OntologyReleaseValidationSnapshot.project_id == int(project_id),
        ).join(
            OntologyReleaseValidationSnapshot,
            OntologyReleaseValidationSnapshot.id == OntologyReleaseValidationFinding.snapshot_id,
        )
        for field in ("category", "status", "severity"):
            value = str(options.get(field) or "").strip()
            if value:
                statement = statement.where(getattr(OntologyReleaseValidationFinding, field) == value)
        result = await self.db.execute(statement.order_by(OntologyReleaseValidationFinding.id.asc()))
        rows = list(result.scalars().all())
        target_type = str(options.get("target_type") or "").strip().lower()
        keyword = str(options.get("keyword") or "").strip().lower()
        if target_type or keyword:
            rows = [
                item for item in rows
                if (not target_type or target_type in str((item.target_ref or {}).get("target_type") or "").lower())
                and (not keyword or keyword in json.dumps({
                    "principle": item.principle_title,
                    "actual": item.actual_result,
                    "recommendation": item.recommendation,
                    "target": item.target_ref,
                }, ensure_ascii=False, default=str).lower())
            ]
        total = len(rows)
        page = max(int(options.get("page") or 1), 1)
        page_size = min(max(int(options.get("page_size") or 50), 1), 200)
        start = (page - 1) * page_size
        return {
            "items": [serialize_validation_finding(item) for item in rows[start:start + page_size]],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    async def evaluate(self, context: Any) -> ValidationEvaluation:
        raw_findings = await self.registry.run_all(context)
        findings = tuple(self._finalize_finding(item) for item in raw_findings)
        summary = summarize_findings(findings)
        quality_status = str(summary["quality_status"])
        return ValidationEvaluation(findings=findings, quality_status=quality_status, summary=summary)

    @staticmethod
    def _finalize_finding(finding: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(finding)
        key = result['check_key']
        # Store attribution inside the hashed and persisted facts, including ad-hoc dialect/scope checks.
        basis = result.get('change_basis') or ('release_validation_service.py#build_target_dialect_finding' if key == 'target_dialect_output'
                else 'release_validation_service.py#build_modeling_scope_findings' if key == 'ontology_modeling_scope_conflict'
                else f'ontology-release/v1.yaml#{key}')
        result['actual_result'] = {**(result.get('actual_result') or {}), 'rule_owner': result.get('rule_owner') or f'ontology-release/{key}',
                                   'change_basis': basis}
        target_ref = result.get("target_ref") if isinstance(result.get("target_ref"), dict) else {}
        result["target_ref"] = target_ref
        result["target_ref_hash"] = _digest(target_ref)
        result["finding_hash"] = build_finding_hash(result)
        if result.get("status") == "skipped" and not result.get("skip_reason"):
            result["skip_reason"] = "检查项未满足执行前提"
        return result


__all__ = [
    "ReleaseValidationService",
    "ValidationEvaluation",
    "backfill_legacy_release",
    "build_finding_hash",
    "build_release_content_hash",
    "build_data_context_fingerprint",
    "build_schema_context_fingerprint",
    "build_table_schema_fingerprint",
    "build_version_freshness",
    "build_validation_snapshot_hash",
    "build_validation_input_fingerprint",
    "classify_quality_status",
    "coerce_positive_int",
    "compute_freshness",
    "summarize_findings",
]

