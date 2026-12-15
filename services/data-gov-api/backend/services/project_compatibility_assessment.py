"""基于当前项目事实评估映射 IR 和 API 数据源兼容性。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from urllib.parse import urlsplit

from sqlalchemy import cast, func, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import settings
from app.models import DataSource, OntologyAttribute, OntologyEntity, OntologyFieldMapping, OntologyModel
from app.models.api_source_sync import ApiSourceResourceBinding
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
from app.schemas.field_mapping import mapping_definition_is_inactive
from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service
from app.services.mapping_value_executor import canonical_type
from app.services.ontology_mapping.publishing import _mapping_ir_target_type_blockers
from services.api_source_control_service import (
    binding_certification_stale_reason,
    current_connector_version,
    datasource_config_fingerprint,
    schema_fingerprint,
)
from services.api_sources.definitions import (
    compile_provider_runtime_config,
    normalize_form_schema,
    normalize_runtime_spec,
    require_provider_definition,
)
from services.api_sources.identity import (
    API_SOURCE_TYPE,
    API_SOURCE_TYPE_ALIASES,
    normalize_api_source_identity,
)
from services.data_sync_publication_plan import publication_attribute_field_name
from services.datasource_secret_service import hydrate_datasource_config
from services.datasource_secrets import split_secret_config
from services.mapping_expression_contract import mapping_ir_expression_issue

_MAX_ISSUES = 50
_BATCH_SIZE = 200
_EXECUTABLE_STATUSES = {"ready", "published"}


def _issue(code: str, locator: dict, reason: str) -> dict:
    return {"code": code, "status": "needs_review", "locator": locator, "reason": reason[:500]}


def _mapping_issues(
    mapping: OntologyFieldMapping,
    entity: OntologyEntity | None,
    attribute: OntologyAttribute | None,
    version: OntologyMappingRuleVersion | None,
) -> Iterator[dict]:
    locator = {
        "ontology_id": mapping.ontology_id,
        "mapping_definition_id": mapping.mapping_key or f"mapping_{mapping.id}",
        "datasource_id": mapping.datasource_id,
        "table_name": mapping.table_name,
        "field_name": mapping.field_name,
    }
    if entity is None or attribute is None:
        yield _issue(
            "mapping_target_missing", locator, "映射引用的目标对象或属性已不存在，或不属于当前本体。"
        )
    else:
        locator.update(target_object=entity.entity_key, target_field=attribute.attr_key)
    if version is None:
        yield _issue("mapping_ir_missing", locator, "当前字段映射没有可执行规则。")
        return
    locator = {**locator, "rule_version_id": version.id}
    if str(version.status or "").strip().lower() not in _EXECUTABLE_STATUSES:
        yield _issue("mapping_rule_version_not_executable", locator, "最新映射规则版本尚不可执行。")
        return
    snapshot = version.ir_snapshot
    ir = snapshot.get("mapping_ir") if isinstance(snapshot, dict) else None
    if not isinstance(ir, dict) or not ir:
        yield _issue("mapping_ir_missing", locator, "最新映射规则版本缺少可执行 IR。")
        return
    if str(ir.get("status") or "").strip().lower() not in _EXECUTABLE_STATUSES:
        yield _issue("mapping_ir_status_invalid", locator, "最新映射规则的 IR 未处于可执行状态。")
    policy = ir.get("validation_policy")
    if not isinstance(policy, dict) or not isinstance(policy.get("required_before_publish"), bool):
        yield _issue(
            "mapping_ir_validation_policy_missing",
            locator,
            "已保存的规则 IR 缺少发布验证策略，请核对当前可执行规则。",
        )
    for key in ("execution_plan", "conditions"):
        if key in ir and not isinstance(ir[key], list):
            yield _issue("mapping_ir_shape_invalid", {**locator, "field": key}, "规则 IR 字段必须是数组。")
    try:
        issues = mapping_rule_canvas_service.mapping_ir_contract_issues(ir)
        expression_issue = mapping_ir_expression_issue(ir)
    except (AttributeError, TypeError, ValueError):
        yield _issue(
            "mapping_ir_shape_invalid", locator, "规则 IR 的来源、执行步骤或参数形状不符合当前契约。"
        )
        return
    if expression_issue and not any(
        (item.get("code"), item.get("node_key"))
        == (expression_issue["code"], expression_issue.get("node_key"))
        for item in issues
    ):
        issues.append(expression_issue)
    for issue in issues:
        step_locator = (
            {**locator, "node_key": str(issue["node_key"])[:200]} if issue.get("node_key") else locator
        )
        yield _issue(issue["code"], step_locator, issue["message"])
    target = ir.get("target_ref")
    if not isinstance(target, dict) or entity is None or attribute is None:
        return
    expected_field = publication_attribute_field_name(
        {"attr_key": attribute.attr_key, "name_en": attribute.name_en}
    )
    if (target.get("entity_key"), target.get("attribute_key"), target.get("field_name")) != (
        entity.entity_key,
        attribute.attr_key,
        expected_field,
    ):
        yield _issue(
            "mapping_ir_target_binding_stale",
            locator,
            "规则 IR 指向的对象、属性或物理字段与当前本体映射不一致。",
        )
    if not canonical_type(target.get("canonical_type")):
        yield _issue("mapping_ir_target_type_missing", locator, "规则 IR 缺少目标输出类型。")
    for blocker in _mapping_ir_target_type_blockers(
        [
            {
                "id": locator["mapping_definition_id"],
                "target": {
                    "class_name": entity.entity_key,
                    "attribute_name": attribute.attr_key,
                    "target_type_final": attribute.data_type,
                },
                "_mapping_ir": ir,
            }
        ]
    ):
        yield _issue(blocker["code"], locator, blocker["reason"])


async def _assess_mapping(db: AsyncSession, project_id: int, record_issue: Callable[[dict], None]) -> None:
    mapping = OntologyFieldMapping
    version = OntologyMappingRuleVersion
    candidate = aliased(version)
    latest_version_id = (
        select(candidate.id)
        .where(
            candidate.project_id == mapping.project_id,
            candidate.ontology_id == mapping.ontology_id,
            candidate.mapping_definition_id == func.btrim(mapping.mapping_key),
        )
        .order_by(candidate.version_no.desc(), candidate.id.desc())
        .limit(1)
        .correlate(mapping)
        .scalar_subquery()
    )
    query = (
        select(mapping, OntologyEntity, OntologyAttribute, version)
        .outerjoin(
            OntologyEntity,
            (OntologyEntity.id == mapping.entity_id)
            & (OntologyEntity.ontology_id == mapping.ontology_id)
            & (OntologyEntity.project_id == mapping.project_id),
        )
        .outerjoin(
            OntologyAttribute,
            (OntologyAttribute.id == mapping.attribute_id)
            & (OntologyAttribute.ontology_id == mapping.ontology_id)
            & (OntologyAttribute.entity_id == OntologyEntity.id),
        )
        .outerjoin(version, version.id == latest_version_id)
        .where(mapping.project_id == project_id)
        .order_by(mapping.id)
        .limit(_BATCH_SIZE)
    )
    last_id = 0
    while rows := (await db.execute(query.where(mapping.id > last_id))).all():
        for row in rows:
            if mapping_definition_is_inactive(row[0]):
                continue
            for issue in _mapping_issues(*row):
                record_issue(issue)
        last_id = rows[-1][0].id


async def _api_config_issue(
    db: AsyncSession, source: DataSource, config: dict, canonical: dict
) -> dict | None:
    locator = {"datasource_id": source.id}
    if "provider_config" in config and not isinstance(config["provider_config"], dict):
        return _issue("api_source_provider_config_invalid", locator, "接口提供方配置必须是 JSON 对象。")
    resource_ids = config.get("resource_ids")
    if resource_ids is not None and (
        not isinstance(resource_ids, list)
        or any(not isinstance(value, str) or not value.strip() for value in resource_ids)
    ):
        return _issue(
            "api_source_resource_scope_invalid",
            locator,
            "选定的 API 资源范围必须使用非空资源标识组成的数组。",
        )
    snapshot = canonical.get("provider_definition_snapshot")
    if not isinstance(snapshot, dict):
        return _issue(
            "api_source_provider_snapshot_missing",
            locator,
            "API 数据源缺少接口提供方定义快照，请核对当前项目的提供方配置。",
        )
    try:
        definition_id = int(config.get("provider_definition_id") or snapshot.get("id") or 0)
        if (
            definition_id <= 0
            or int(snapshot.get("id") or 0) != definition_id
            or int(snapshot.get("project_id") or 0) != source.project_id
        ):
            raise ValueError
    except (TypeError, ValueError):
        return _issue(
            "api_source_provider_snapshot_invalid", locator, "接口提供方快照与绑定的定义或所属项目不一致。"
        )
    locator["provider_definition_id"] = definition_id
    try:
        definition = await require_provider_definition(
            db, project_id=source.project_id, definition_id=definition_id
        )
    except LookupError:
        return _issue("api_source_provider_unavailable", locator, "当前项目的接口提供方定义不存在或已停用。")
    if any(
        str(canonical.get(key) or "") != str(snapshot.get(key) or "")
        or str(snapshot.get(key) or "") != str(getattr(definition, key))
        for key in ("provider_key", "provider_version", "protocol")
    ):
        return _issue(
            "api_source_provider_snapshot_stale",
            locator,
            "API 数据源的提供方标识、版本或协议与当前定义不一致。",
        )
    try:
        runtime_spec = snapshot.get("runtime_spec")
        if not isinstance(runtime_spec, dict):
            raise ValueError
        normalize_runtime_spec(runtime_spec)
    except (AttributeError, TypeError, ValueError):
        return _issue(
            "api_source_provider_runtime_spec_invalid",
            locator,
            "接口提供方快照中的请求、认证或响应配置不符合当前契约。",
        )
    try:
        hydrated = await hydrate_datasource_config(
            db,
            project_id=source.project_id,
            connector_key=API_SOURCE_TYPE,
            config=canonical,
            datasource_id=source.id,
        )
    except (LookupError, RuntimeError, TypeError, ValueError):
        return _issue(
            "api_source_credentials_unavailable", locator, "当前数据源引用的凭据不可读取，请核对凭据绑定。"
        )
    try:
        runtime = compile_provider_runtime_config(hydrated)
        url = urlsplit(str(runtime.get("base_url") or ""))
        allow_http = runtime.get("allow_insecure_http") and settings.API_SOURCE_ALLOW_INSECURE_HTTP
        allowed_schemes = {"https", "http"} if allow_http else {"https"}
        if (
            url.scheme not in allowed_schemes
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or (url.port is not None and not 1 <= url.port <= 65535)
            or not str(runtime.get("resource_path") or runtime.get("path") or "").strip()
        ):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        # 渲染后的配置可能包含凭据，结果仅提供固定原因和定位信息。
        return _issue(
            "api_source_provider_config_invalid",
            locator,
            "接口配置缺少必填参数，或解析后的 API 地址或请求路径无效。",
        )
    return None


async def _normalize_equivalent_api_config(
    db: AsyncSession, source: DataSource, config: dict, canonical: dict
) -> dict | None:
    if source.type != API_SOURCE_TYPE or "provider_config" in config or not canonical["provider_config"]:
        return None
    # 保留旧字段，并且只镜像由现行表单明确声明的非敏感参数。
    form_schema = canonical["provider_definition_snapshot"].get("form_schema")
    fields = normalize_form_schema(form_schema or {"fields": []})["fields"]
    public_fields = {field["key"] for field in fields if not field["secret"]}
    if not canonical["provider_config"].keys() <= public_fields:
        return None
    updated = {**config, "provider_config": canonical["provider_config"]}
    if (
        normalize_api_source_identity(source.type, updated)[1] != canonical
        or split_secret_config(source.type, config)[1]
        or datasource_config_fingerprint(source.type, config)
        != datasource_config_fingerprint(source.type, updated)
    ):
        return None
    repaired_id = await db.scalar(
        update(DataSource)
        .where(
            DataSource.id == source.id,
            DataSource.project_id == source.project_id,
            DataSource.type == source.type,
            cast(DataSource.config, JSONB) == cast(config, JSONB),
        )
        .values(config=updated)
        .returning(DataSource.id)
        .execution_options(synchronize_session=False)
    )
    if repaired_id is None:
        return None
    # 刷新会话缓存以便调用方在同一事务内继续读取。
    await db.refresh(source, ["config", "updated_at"])
    return {"code": "api_source_provider_config_normalized", "locator": {"datasource_id": repaired_id}}


async def _api_binding_issues(
    db: AsyncSession, source: DataSource, binding: ApiSourceResourceBinding, canonical: dict
) -> AsyncIterator[dict]:
    locator = {
        "datasource_id": source.id,
        "binding_id": binding.id,
        "resource_id": binding.remote_resource_id,
    }
    if (
        binding.connector_key != API_SOURCE_TYPE
        or binding.connector_version != current_connector_version(API_SOURCE_TYPE)
        or (
            canonical.get("provider_key")
            and (
                binding.provider_key != canonical["provider_key"]
                or binding.provider_version != canonical["provider_version"]
            )
        )
    ):
        yield _issue(
            "api_source_binding_identity_stale",
            locator,
            "资源绑定的连接器或提供方标识、版本与当前 API 数据源不一致。",
        )
    if not str(binding.remote_resource_id or "").strip():
        yield _issue("api_source_binding_resource_missing", locator, "资源绑定缺少远端资源标识。")
    if binding.status != "ready":
        yield _issue("api_source_binding_not_ready", locator, "API 资源绑定尚未就绪，请检查资源结构和配置。")
    try:
        snapshot = binding.schema_snapshot
        if (
            not isinstance(snapshot, dict)
            or not binding.schema_fingerprint
            or schema_fingerprint(snapshot) != binding.schema_fingerprint
        ):
            yield _issue(
                "api_source_binding_schema_stale", locator, "资源绑定的已保存结构与结构指纹缺失或不一致。"
            )
    except (AttributeError, TypeError, ValueError):
        yield _issue("api_source_binding_schema_stale", locator, "资源绑定的已保存结构无法根据当前契约读取。")
    report = binding.capability_report
    if not isinstance(report, dict):
        yield _issue(
            "api_source_binding_certification_invalid", locator, "资源绑定的认证报告必须是 JSON 对象。"
        )
    elif report.get("incremental_certified") or report.get("certification_stale_reason"):
        try:
            stale_reason = await binding_certification_stale_reason(db, datasource=source, binding=binding)
        except (AttributeError, TypeError, ValueError):
            stale_reason = "certification_context_invalid"
        if stale_reason:
            yield _issue(
                "api_source_binding_certification_stale",
                locator,
                f"资源绑定的增量认证需复核（{stale_reason}）。",
            )


async def _assess_api(
    db: AsyncSession, project_id: int, record_issue: Callable[[dict], None], repairs: list[dict]
) -> None:
    source_query = (
        select(DataSource)
        .where(
            DataSource.project_id == project_id,
            func.lower(func.btrim(DataSource.type)).in_((API_SOURCE_TYPE, *API_SOURCE_TYPE_ALIASES)),
        )
        .order_by(DataSource.id)
        .limit(_BATCH_SIZE)
    )
    last_id = 0
    while sources := (await db.scalars(source_query.where(DataSource.id > last_id))).all():
        for source in sources:
            config = source.config
            if isinstance(config, dict):
                _, canonical = normalize_api_source_identity(source.type, config)
                config_issue = await _api_config_issue(db, source, config, canonical)
            else:
                canonical = {}
                config_issue = _issue(
                    "api_source_config_invalid",
                    {"datasource_id": source.id},
                    "API 数据源配置必须是 JSON 对象。",
                )
            if config_issue:
                record_issue(config_issue)
            if config_issue is None and len(repairs) < _MAX_ISSUES:
                repaired = await _normalize_equivalent_api_config(db, source, config, canonical)
                if repaired:
                    repairs.append(repaired)
            selected = canonical.get("resource_ids")
            unbound_resources = (
                {value for value in selected if isinstance(value, str) and value.strip()}
                if isinstance(selected, list)
                else set()
            )
            if isinstance(single := canonical.get("resource_id"), str) and single.strip():
                unbound_resources.add(single)
            binding_query = (
                select(ApiSourceResourceBinding)
                .where(
                    ApiSourceResourceBinding.project_id == project_id,
                    ApiSourceResourceBinding.datasource_id == source.id,
                )
                .order_by(ApiSourceResourceBinding.id)
                .limit(_BATCH_SIZE)
            )
            last_binding_id = 0
            while bindings := (
                await db.scalars(binding_query.where(ApiSourceResourceBinding.id > last_binding_id))
            ).all():
                for binding in bindings:
                    unbound_resources.discard(binding.remote_resource_id)
                    async for binding_issue in _api_binding_issues(db, source, binding, canonical):
                        record_issue(binding_issue)
                last_binding_id = bindings[-1].id
            for resource_id in sorted(unbound_resources):
                record_issue(
                    _issue(
                        "api_source_binding_missing",
                        {"datasource_id": source.id, "resource_id": resource_id[:500]},
                        "API 数据源已选择该资源，但当前项目没有相应的资源绑定。",
                    )
                )
        last_id = sources[-1].id


async def _assess_identity_snapshots(db, project_id, record_issue):
    from services.object_identity_stability import identity_contract_changes
    from services.ontology_identity_compatibility import working_identity_projection
    from services.ontology_version_service import OntologyVersionService

    versions = OntologyVersionService(db)
    models = (await db.execute(select(OntologyModel.id, OntologyModel.namespace).where(
        OntologyModel.project_id == project_id,
    ))).all()
    equivalent_count = 0
    for ontology_id, namespace in models:
        baseline = await versions.get_latest_published_release(ontology_id=ontology_id)
        if baseline is None:
            continue
        entities = (await db.scalars(select(OntologyEntity).where(
            OntologyEntity.project_id == project_id, OntologyEntity.ontology_id == ontology_id,
        ))).all()
        diagnostics = []
        identity_contract_changes(baseline.model_snapshot, {
            "namespace": namespace,
            "classes": [{"entity_key": item.entity_key, "identity_rule": working_identity_projection(item)} for item in entities],
        }, compatibility_diagnostics=diagnostics)
        for item in diagnostics:
            if item["status"] == "equivalent":
                equivalent_count += 1
            elif item["status"] == "unknown":
                record_issue(_issue(item["code"], {"ontology_id": ontology_id, "target_object": item["target"]},
                                    "旧身份快照缺少足以证明等价的来源信息，记录供后台核对。"))
    return equivalent_count


async def assess_project_compatibility(db: AsyncSession, project_id: int) -> dict:
    """评估项目下所有本体与 API 配置，调用方负责提交等价配置写入。"""
    issues: list[dict] = []
    repairs: list[dict] = []
    issue_count = 0

    def record_issue(issue: dict) -> None:
        nonlocal issue_count
        issue_count += 1
        if len(issues) < _MAX_ISSUES:
            issues.append(issue)

    await _assess_mapping(db, project_id, record_issue)
    await _assess_api(db, project_id, record_issue, repairs)
    identity_equivalent_count = await _assess_identity_snapshots(db, project_id, record_issue)
    return {
        "identity_equivalent_count": identity_equivalent_count,
        "issues": issues,
        "issue_count": issue_count,
        "issues_truncated": issue_count > len(issues),
        "repaired_count": len(repairs),
        "repairs": repairs,
    }
