"""Lifecycle and execution-context governance for Python ontology Functions."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from typing import Any, Mapping

from jsonschema import Draft202012Validator
from sqlalchemy import select

from app.models import (
    OntologyEntity,
    OntologyFunction,
    OntologyFunctionVersion,
    OntologyRevision,
)
from services.ontology_capability_contract import capability_policy_for_purity
from services.ontology_capability_anchor import (
    CapabilityAnchorError,
    normalize_capability_evidence,
    validate_capability_anchor_for_activation,
)
from services.ontology_function_runtime import (
    FunctionRuntimePolicyError,
    compute_function_version_hash,
    execute_function_source,
    get_function_runtime_profile,
    normalize_capability_policy,
    normalize_dependency_spec,
    normalize_runtime_profile,
    validate_function_source,
    validate_function_source_for_purity,
)


class OntologyFunctionVersionError(ValueError):
    """A Function version violates its project/ontology lifecycle."""


def function_version_matches_capability(
    function: OntologyFunction,
    version: OntologyFunctionVersion,
) -> bool:
    """Return whether an immutable code version still implements the live contract."""

    try:
        validate_function_version_compatibility(function=function, version=version)
    except OntologyFunctionVersionError:
        return False
    return True


def validate_function_version_compatibility(
    *,
    function: OntologyFunction,
    version: OntologyFunctionVersion,
) -> None:
    """Raise a field-specific error when a code version no longer implements its Function."""

    if dict(getattr(function, "input_schema", None) or {}) != dict(
        getattr(version, "input_schema", None) or {}
    ):
        raise OntologyFunctionVersionError("Function 代码版本的输入结构与当前 Function 不一致")
    if dict(getattr(function, "output_schema", None) or {}) != dict(
        getattr(version, "output_schema", None) or {}
    ):
        raise OntologyFunctionVersionError("Function 代码版本的输出结构与当前 Function 不一致")
    try:
        current_policy = normalize_capability_policy(
            capability_policy_for_purity(getattr(function, "purity", "pure"))
        )
        current_data_scope = normalize_capability_policy(
            getattr(function, "data_scope", None)
        )
        version_policy = normalize_capability_policy(getattr(version, "capability_policy", None))
    except (FunctionRuntimePolicyError, ValueError, TypeError) as exc:
        raise OntologyFunctionVersionError(str(exc)) from exc
    if current_data_scope != current_policy:
        raise OntologyFunctionVersionError(
            "Function 当前数据范围与计算方式不一致，请重新保存 Function 配置"
        )
    if version_policy != current_policy:
        raise OntologyFunctionVersionError(
            "Function 代码版本的上下文策略与当前计算方式不一致，请重新生成或恢复为新草稿"
        )
    if str(getattr(function, "execution_mode", "") or "").strip().lower() != "sandbox_code":
        raise OntologyFunctionVersionError("Function 代码版本只能用于 sandbox_code 执行模式")
    if dict(getattr(function, "execution_binding", None) or {}):
        raise OntologyFunctionVersionError("Function 代码版本不能同时保留外部执行绑定")


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def build_function_version_implementation_ref(version: OntologyFunctionVersion) -> dict[str, Any]:
    """Return the credential-free immutable identity used by a Function anchor."""

    runtime_profile = version.runtime_profile if isinstance(version.runtime_profile, Mapping) else {}
    return {
        "kind": "function_version",
        "function_id": int(version.function_id),
        "version_id": int(version.id),
        "version_no": int(version.version_no),
        "ontology_revision_id": int(version.ontology_revision_id),
        "content_hash": str(version.content_hash or ""),
        "runtime_key": str(runtime_profile.get("runtime_key") or ""),
    }


def _validate_schema_document(schema: Any, *, label: str) -> dict[str, Any]:
    payload = _dict(schema)
    if not payload:
        return {}
    try:
        Draft202012Validator.check_schema(payload)
    except Exception as exc:
        raise OntologyFunctionVersionError(f"{label} 不是有效 JSON Schema") from exc
    return payload


def serialize_function_version(version: OntologyFunctionVersion) -> dict[str, Any]:
    return {
        "id": version.id,
        "function_id": version.function_id,
        "project_id": version.project_id,
        "ontology_id": version.ontology_id,
        "entity_id": version.entity_id,
        "ontology_revision_id": version.ontology_revision_id,
        "version_no": version.version_no,
        "source_code": version.source_code,
        "language": version.language,
        "runtime_profile": version.runtime_profile or {},
        "dependency_spec": version.dependency_spec or [],
        "capability_policy": version.capability_policy or {},
        "input_schema": version.input_schema or {},
        "output_schema": version.output_schema or {},
        "validation_report": version.validation_report or {},
        "test_inputs": version.test_inputs or [],
        "test_results": version.test_results or [],
        "change_summary": version.change_summary or "",
        "content_hash": version.content_hash,
        "status": version.status,
        "created_by": version.created_by,
        "published_by": version.published_by,
        "restored_from_version_id": version.restored_from_version_id,
        "created_at": version.created_at,
        "validated_at": version.validated_at,
        "published_at": version.published_at,
    }


async def load_function_scope(
    db,
    *,
    project_id: int,
    ontology_id: int,
    entity_id: int,
    function_key: str,
) -> OntologyFunction:
    function = await db.scalar(
        select(OntologyFunction).where(
            OntologyFunction.id > 0,
            OntologyFunction.project_id == int(project_id),
            OntologyFunction.ontology_id == int(ontology_id),
            OntologyFunction.entity_id == int(entity_id),
            OntologyFunction.function_key == str(function_key),
        )
    )
    if function is None:
        raise OntologyFunctionVersionError("本体 Function 不存在或不属于当前项目")
    return function


async def load_revision(db, *, project_id: int, ontology_id: int, revision_id: int) -> OntologyRevision:
    revision = await db.scalar(
        select(OntologyRevision).where(
            OntologyRevision.id == int(revision_id),
            OntologyRevision.project_id == int(project_id),
            OntologyRevision.ontology_id == int(ontology_id),
        )
    )
    if revision is None:
        raise OntologyFunctionVersionError("本体语义修订不存在或不属于当前项目")
    return revision


async def latest_revision(db, *, project_id: int, ontology_id: int) -> OntologyRevision:
    revision = await db.scalar(
        select(OntologyRevision)
        .where(
            OntologyRevision.project_id == int(project_id),
            OntologyRevision.ontology_id == int(ontology_id),
        )
        .order_by(OntologyRevision.revision_no.desc(), OntologyRevision.id.desc())
        .limit(1)
    )
    if revision is None:
        raise OntologyFunctionVersionError("当前本体还没有语义修订，请先提交本体版本")
    return revision


_ENTITY_CONTEXT_FIELDS = (
    "entity_key", "class_name", "name_zh", "name_en", "description",
    "entity_type", "domain_key", "identity_rule",
)
_ATTRIBUTE_CONTEXT_FIELDS = (
    "attr_key", "name_zh", "name_en", "data_type", "required",
    "description", "constraint_spec", "generation_spec", "enabled",
)
_RELATIONSHIP_CONTEXT_FIELDS = (
    "relationship_key", "source_entity_key", "target_entity_key", "from_class",
    "to_class", "predicate_zh", "predicate_en", "description", "cardinality",
    "direction", "relationship_rule",
)
_FUNCTION_CONTRACT_FIELDS = (
    "function_key", "entity_key", "name_zh", "name_en", "description",
    "input_schema", "output_schema", "purity",
)


def _snapshot_entity_key(item: Mapping[str, Any]) -> str:
    for key in ("entity_key", "class_key", "class_name", "name_en", "name", "id"):
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def _project_entity_schema(item: Mapping[str, Any], *, entity_key: str) -> dict[str, Any]:
    projected = {
        key: copy.deepcopy(item[key])
        for key in _ENTITY_CONTEXT_FIELDS
        if key in item
    }
    projected["entity_key"] = str(entity_key)
    raw_attributes = _list(item.get("attributes") or item.get("properties"))
    if raw_attributes or "attributes" in item or "properties" in item:
        projected["attributes"] = [
            {
                key: copy.deepcopy(attribute[key])
                for key in _ATTRIBUTE_CONTEXT_FIELDS
                if key in attribute
            }
            for attribute in raw_attributes
            if isinstance(attribute, Mapping)
        ]
    return projected


def _endpoint_key(value: Any, *, entity_key_by_id: Mapping[int, str]) -> str:
    if isinstance(value, Mapping):
        for key in ("entity_key", "class_key", "class_name", "name_en", "name", "id"):
            resolved = _endpoint_key(value.get(key), entity_key_by_id=entity_key_by_id)
            if resolved:
                return resolved
        return ""
    numeric = _int_or_none(value)
    if numeric is not None and numeric in entity_key_by_id:
        return str(entity_key_by_id[numeric])
    return str(value or "").strip()


def _relationship_endpoint(
    relationship: Mapping[str, Any],
    *,
    source: bool,
    entity_key_by_id: Mapping[int, str],
) -> str:
    keys = (
        ("source_entity_key", "source_entity", "source_class", "from_class", "source", "from", "source_entity_id")
        if source
        else ("target_entity_key", "target_entity", "target_class", "to_class", "target", "to", "target_entity_id")
    )
    for key in keys:
        resolved = _endpoint_key(relationship.get(key), entity_key_by_id=entity_key_by_id)
        if resolved:
            return resolved
    return ""


def _project_relationship_schema(
    item: Mapping[str, Any],
    *,
    source_key: str,
    target_key: str,
) -> dict[str, Any]:
    projected = {
        key: copy.deepcopy(item[key])
        for key in _RELATIONSHIP_CONTEXT_FIELDS
        if key in item
    }
    if source_key and "source_entity_key" not in projected and "from_class" not in projected:
        projected["source_entity_key"] = source_key
    if target_key and "target_entity_key" not in projected and "to_class" not in projected:
        projected["target_entity_key"] = target_key
    return projected


def _function_contracts_for_snapshot(
    snapshot: Mapping[str, Any],
    *,
    classes: list[Mapping[str, Any]],
    entity_key: str,
    related_entity_keys: set[str],
    function_key: str,
) -> list[dict[str, Any]]:
    raw_functions: list[tuple[Mapping[str, Any], str]] = [
        (item, "") for item in _list(snapshot.get("functions"))
    ]
    raw_functions.extend(
        (function, _snapshot_entity_key(item))
        for item in classes
        for function in _list(item.get("functions"))
        if isinstance(function, Mapping)
    )
    allowed_entity_keys = set(related_entity_keys) | {entity_key}
    contracts: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for raw, default_entity_key in raw_functions:
        raw_entity_key = str(
            raw.get("entity_key")
            or raw.get("class_key")
            or raw.get("class_name")
            or raw.get("object_type")
            or default_entity_key
            or ""
        ).strip()
        raw_function_key = str(
            raw.get("function_key") or raw.get("key") or raw.get("name_en") or ""
        ).strip()
        if not raw_entity_key or raw_entity_key not in allowed_entity_keys or not raw_function_key:
            continue
        if raw_function_key == function_key:
            continue
        identity = (raw_entity_key, raw_function_key)
        if identity in seen:
            continue
        seen.add(identity)
        contract = {
            key: copy.deepcopy(raw[key])
            for key in _FUNCTION_CONTRACT_FIELDS
            if key in raw
        }
        contract["function_key"] = raw_function_key
        contract["entity_key"] = raw_entity_key
        contracts.append(contract)
    return contracts


def build_function_execution_context(
    *,
    version: OntologyFunctionVersion,
    function: OntologyFunction,
    entity: OntologyEntity,
    revision: OntologyRevision,
    policy: Mapping[str, Any] | None,
    execution_id: str = "",
) -> dict[str, Any]:
    """Project only declared ontology/platform facts into a Function context.

    Data mappings, datasource identities, source rows, credentials, and
    execution handles are intentionally absent. External reads/writes remain
    the separately governed HTTP Function / Action path.
    """

    normalized = normalize_capability_policy(policy)
    snapshot = _dict(revision.snapshot)
    classes = [item for item in _list(snapshot.get("classes")) if isinstance(item, Mapping)]
    entity_key = str(getattr(entity, "entity_key", "") or "").strip()
    if not entity_key:
        raise OntologyFunctionVersionError("Function 绑定对象缺少 entity_key")
    function_entity_id = _int_or_none(getattr(function, "entity_id", None))
    bound_entity_id = _int_or_none(getattr(entity, "id", None))
    if function_entity_id is not None and bound_entity_id is not None and function_entity_id != bound_entity_id:
        raise OntologyFunctionVersionError("Function 与执行对象不匹配")

    entity_key_by_id = {
        item_id: key
        for item in classes
        for key in [_snapshot_entity_key(item)]
        for item_id in [_int_or_none(item.get("entity_id") or item.get("id"))]
        if item_id is not None and key
    }
    class_by_key = {
        _snapshot_entity_key(item): item
        for item in classes
        if _snapshot_entity_key(item)
    }
    bound_snapshot_entity = class_by_key.get(entity_key)
    requested_ontology = set(normalized["ontology_context"])
    entity_scoped_keys = {
        "entity_schema", "related_entity_schemas", "relationship_schema", "function_contracts"
    }
    if requested_ontology & entity_scoped_keys and bound_snapshot_entity is None:
        raise OntologyFunctionVersionError(
            f"Function 绑定的本体修订未包含对象 {entity_key}，请重新绑定语义修订"
        )

    direct_relationships: list[tuple[Mapping[str, Any], str, str]] = []
    related_entity_keys: set[str] = set()
    for relationship in _list(snapshot.get("relationships")):
        source_key = _relationship_endpoint(
            relationship, source=True, entity_key_by_id=entity_key_by_id
        )
        target_key = _relationship_endpoint(
            relationship, source=False, entity_key_by_id=entity_key_by_id
        )
        if entity_key not in {source_key, target_key}:
            continue
        direct_relationships.append((relationship, source_key, target_key))
        related_key = target_key if source_key == entity_key else source_key
        if related_key and related_key != entity_key:
            related_entity_keys.add(related_key)

    context: dict[str, Any] = {}
    if "semantic_revision" in requested_ontology:
        context["semantic_revision"] = {
            "id": _int_or_none(getattr(revision, "id", None)),
            "revision_no": _int_or_none(getattr(revision, "revision_no", None)),
            "content_hash": str(getattr(revision, "content_hash", "") or ""),
        }
    if "entity_schema" in requested_ontology:
        context["entity_schema"] = _project_entity_schema(
            bound_snapshot_entity or {}, entity_key=entity_key
        )
    if "related_entity_schemas" in requested_ontology:
        context["related_entity_schemas"] = [
            _project_entity_schema(item, entity_key=key)
            for item in classes
            for key in [_snapshot_entity_key(item)]
            if key in related_entity_keys
        ]
    if "relationship_schema" in requested_ontology:
        context["relationship_schema"] = [
            _project_relationship_schema(
                relationship, source_key=source_key, target_key=target_key
            )
            for relationship, source_key, target_key in direct_relationships
        ]
    if "function_contracts" in requested_ontology:
        context["function_contracts"] = _function_contracts_for_snapshot(
            snapshot,
            classes=classes,
            entity_key=entity_key,
            related_entity_keys=related_entity_keys,
            function_key=str(getattr(function, "function_key", "") or ""),
        )

    requested_platform = set(normalized["platform_context"])
    if "execution_metadata" in requested_platform:
        context["execution_metadata"] = {
            "execution_id": str(execution_id or ""),
            "function_id": _int_or_none(getattr(function, "id", None)),
            "function_version_id": _int_or_none(getattr(version, "id", None)),
            "entity_id": _int_or_none(getattr(entity, "id", None)),
            "ontology_revision_id": _int_or_none(getattr(revision, "id", None)),
        }
    if "locale_time" in requested_platform:
        context["locale_time"] = {"utc": _utcnow().isoformat() + "Z", "timezone": "UTC"}
    if "runtime_profile" in requested_platform:
        context["runtime_profile"] = normalize_runtime_profile(
            getattr(version, "runtime_profile", None)
        )
    return context


def _next_version_no(versions: list[OntologyFunctionVersion]) -> int:
    return max((int(item.version_no or 0) for item in versions), default=0) + 1


async def list_function_versions(db, *, function_id: int) -> list[dict[str, Any]]:
    result = await db.execute(
        select(OntologyFunctionVersion)
        .where(OntologyFunctionVersion.function_id == int(function_id))
        .order_by(OntologyFunctionVersion.version_no.desc(), OntologyFunctionVersion.id.desc())
    )
    return [serialize_function_version(item) for item in result.scalars().all()]


async def get_function_version(db, *, function_id: int, version_id: int) -> OntologyFunctionVersion:
    version = await db.scalar(
        select(OntologyFunctionVersion).where(
            OntologyFunctionVersion.id == int(version_id),
            OntologyFunctionVersion.function_id == int(function_id),
        )
    )
    if version is None:
        raise OntologyFunctionVersionError("Function 代码版本不存在或不属于当前 Function")
    return version


async def validate_function_version(db, *, version: OntologyFunctionVersion) -> dict[str, Any]:
    immutable_release = str(getattr(version, "status", "") or "").strip().lower() == "published"
    try:
        profile = normalize_runtime_profile(version.runtime_profile)
        dependencies = normalize_dependency_spec(version.dependency_spec, runtime_profile=profile)
        policy = normalize_capability_policy(version.capability_policy)
        _validate_schema_document(version.input_schema, label="input_schema")
        _validate_schema_document(version.output_schema, label="output_schema")
        report = validate_function_source(
            version.source_code,
            dependency_spec=dependencies,
            runtime_profile=profile,
        )
    except (FunctionRuntimePolicyError, OntologyFunctionVersionError) as exc:
        report = {
            "valid": False,
            "entrypoint": "main",
            "dependencies": [],
            "imports": [],
            "errors": [{"code": "contract_invalid", "message": str(exc)}],
            "warnings": [],
        }
        if not immutable_release:
            version.validation_report = report
            version.status = "invalid"
            await db.flush()
        return report

    report["capability_policy"] = policy
    if immutable_release:
        return report
    version.validation_report = report
    version.status = "validated" if report.get("valid") else "invalid"
    version.validated_at = _utcnow() if report.get("valid") else None
    await db.flush()
    return report


async def create_function_version(
    db,
    *,
    function: OntologyFunction,
    revision: OntologyRevision,
    source_code: str,
    dependency_spec: Any = None,
    capability_policy: Mapping[str, Any] | None = None,
    input_schema: Mapping[str, Any] | None = None,
    output_schema: Mapping[str, Any] | None = None,
    runtime_profile: Mapping[str, Any] | None = None,
    change_summary: str = "",
    test_inputs: list[dict[str, Any]] | None = None,
    created_by: int | None = None,
    restored_from_version_id: int | None = None,
    reuse_existing: bool = True,
) -> OntologyFunctionVersion:
    if int(function.project_id) != int(revision.project_id) or int(function.ontology_id) != int(revision.ontology_id):
        raise OntologyFunctionVersionError("Function 与本体语义修订不属于同一项目本体")
    locked_function_id = await db.scalar(
        select(OntologyFunction.id)
        .where(OntologyFunction.id == int(function.id))
        .with_for_update()
    )
    if locked_function_id is None:
        raise OntologyFunctionVersionError("Function 不存在或已被删除")
    profile = normalize_runtime_profile(runtime_profile or get_function_runtime_profile())
    dependencies = normalize_dependency_spec(dependency_spec or [], runtime_profile=profile)
    purity = str(getattr(function, "purity", "pure") or "pure").strip().lower()
    if purity == "external":
        raise OntologyFunctionVersionError(
            "外部计算 Function 不能创建本地代码版本，请配置受治理的执行方式"
        )
    try:
        policy = normalize_capability_policy(capability_policy_for_purity(purity))
    except ValueError as exc:
        raise OntologyFunctionVersionError(str(exc)) from exc
    in_schema = _validate_schema_document(input_schema, label="input_schema")
    out_schema = _validate_schema_document(output_schema, label="output_schema")
    source = str(source_code or "")
    try:
        validate_function_source_for_purity(
            source,
            purity=getattr(function, "purity", "pure"),
        )
    except FunctionRuntimePolicyError as exc:
        raise OntologyFunctionVersionError(str(exc)) from exc
    digest = compute_function_version_hash(
        source_code=source,
        language="python",
        runtime_key=profile["runtime_key"],
        runtime_profile=profile,
        dependency_spec=dependencies,
        capability_policy=policy,
        input_schema=in_schema,
        output_schema=out_schema,
        ontology_revision_id=revision.id,
        test_inputs=test_inputs,
    )
    if reuse_existing:
        existing = await db.scalar(
            select(OntologyFunctionVersion).where(
                OntologyFunctionVersion.function_id == int(function.id),
                OntologyFunctionVersion.content_hash == digest,
                OntologyFunctionVersion.status.in_(("draft", "validated", "invalid", "failed")),
            )
        )
        if existing is not None:
            return existing
    result = await db.execute(
        select(OntologyFunctionVersion).where(OntologyFunctionVersion.function_id == int(function.id))
    )
    version = OntologyFunctionVersion(
        function_id=function.id,
        project_id=function.project_id,
        ontology_id=function.ontology_id,
        entity_id=function.entity_id,
        ontology_revision_id=revision.id,
        version_no=_next_version_no(list(result.scalars().all())),
        source_code=source,
        language="python",
        runtime_profile=profile,
        dependency_spec=dependencies,
        capability_policy=policy,
        input_schema=in_schema,
        output_schema=out_schema,
        validation_report={},
        test_inputs=[item for item in (test_inputs or []) if isinstance(item, Mapping)][:10],
        test_results=[],
        change_summary=str(change_summary or ""),
        content_hash=digest,
        status="draft",
        created_by=created_by,
        restored_from_version_id=restored_from_version_id,
    )
    db.add(version)
    await db.flush()
    function.execution_mode = "sandbox_code"
    function.draft_version_id = version.id
    await db.flush()
    return version


async def restore_function_version(
    db,
    *,
    source: OntologyFunctionVersion,
    function: OntologyFunction,
    revision: OntologyRevision,
    created_by: int | None,
) -> OntologyFunctionVersion:
    restored = await create_function_version(
        db,
        function=function,
        revision=revision,
        source_code=source.source_code,
        dependency_spec=source.dependency_spec,
        capability_policy=source.capability_policy,
        input_schema=source.input_schema,
        output_schema=source.output_schema,
        runtime_profile=source.runtime_profile,
        change_summary=f"恢复版本 v{source.version_no}，生成新草稿",
        test_inputs=source.test_inputs,
        created_by=created_by,
        restored_from_version_id=source.id,
        reuse_existing=False,
    )
    return restored


async def publish_function_version(
    db,
    *,
    version: OntologyFunctionVersion,
    function: OntologyFunction,
    entity: OntologyEntity,
    revision: OntologyRevision,
    published_by: int | None,
    execution_id: str = "publish-validation",
) -> dict[str, Any]:
    if int(version.ontology_revision_id) != int(revision.id):
        raise OntologyFunctionVersionError("Function 版本绑定的本体修订与发布上下文不一致")
    validate_function_version_compatibility(function=function, version=version)
    report = await validate_function_version(db, version=version)
    if not report.get("valid"):
        raise OntologyFunctionVersionError("Function 版本未通过系统校验，不能发布")
    test_results: list[dict[str, Any]] = []
    for test_input in [item for item in (version.test_inputs or []) if isinstance(item, Mapping)][:10]:
        context = build_function_execution_context(
            version=version,
            function=function,
            entity=entity,
            revision=revision,
            policy=version.capability_policy,
            execution_id=execution_id,
        )
        result = await execute_function_source(
            version.source_code,
            inputs=test_input,
            context=context,
            dependency_spec=version.dependency_spec,
            runtime_profile=version.runtime_profile,
            input_schema=version.input_schema,
            output_schema=version.output_schema,
        )
        test_results.append({"inputs": dict(test_input), "result": result})
        if not result.get("success"):
            version.test_results = test_results
            await db.flush()
            raise OntologyFunctionVersionError("Function 发布前测试未通过")
    implementation_ref = build_function_version_implementation_ref(version)
    try:
        capability_anchor = validate_capability_anchor_for_activation(
            getattr(function, "capability_anchor", None) or {},
            kind="function",
            implementation_ref=implementation_ref,
            evidence=getattr(function, "capability_evidence", None) or [],
            execution_mode="sandbox_code",
            execution_binding={},
        )
    except CapabilityAnchorError as exc:
        raise OntologyFunctionVersionError(f"Function 能力锚点未完成，不能发布：{exc}") from exc
    version.test_results = test_results
    version.status = "published"
    version.published_by = published_by
    version.published_at = _utcnow()
    function.execution_mode = "sandbox_code"
    function.capability_anchor = capability_anchor
    function.capability_evidence = normalize_capability_evidence(
        getattr(function, "capability_evidence", None) or capability_anchor.get("evidence_refs") or []
    )
    function.published_version_id = version.id
    function.draft_version_id = version.id
    function.status = "active"
    await db.flush()
    return {"version": serialize_function_version(version), "test_results": test_results}


__all__ = [
    "OntologyFunctionVersionError",
    "build_function_execution_context",
    "build_function_version_implementation_ref",
    "create_function_version",
    "function_version_matches_capability",
    "get_function_version",
    "latest_revision",
    "list_function_versions",
    "load_function_scope",
    "load_revision",
    "publish_function_version",
    "restore_function_version",
    "serialize_function_version",
    "validate_function_version",
    "validate_function_version_compatibility",
]
