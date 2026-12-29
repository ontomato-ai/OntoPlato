"""Runtime context API shared by host-managed and remote plugins."""
from __future__ import annotations

import hmac
import json
import logging
import re
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select

from app.config import settings
from app.database import get_db
from app.deps import get_current_identity
from app.api.data_access.support.permissions import verify_project_access
from app.models import (
    DataSource,
    OntologyModel,
    OntologyReleaseCandidate,
    OntologyReleaseValidationFinding,
    OntologyReleaseValidationSnapshot,
    SourceDataRevision,
)
from app.models.api_source_sync import ApiSourceResourceBinding, ApiSourceSyncDispatch
from app.schemas_base import BaseResponse
from app.services.ontology_mapping.publishing import MappingPublishBlockedError
from plugins import plugin_manager
from plugins.contracts import plugin_context_contract
from app.services.ontology_mapping_service import ontology_mapping_service
from services.ontology_repository import OntologyRepository
from services.ontology_snapshot_service import OntologySnapshotService
from services.ontology_revision_service import (
    build_mapping_bundle,
    ensure_revision_for_snapshot,
)
from services.data_sync_publication_plan import (
    MappingSampleEvidenceError,
    RelationshipPlanError,
    bind_lineage_execution,
    apply_release_validation_binding,
    build_publication_plan,
    publication_attribute_field_name,
)
from services.quality_governance_chain import (
    record_mapping_publish_failure,
    record_mapping_publish_success,
)
from services.quality_report_artifacts import refresh_project_quality_report_artifacts

router = APIRouter(prefix="/plugins/runtime-context", tags=["插件运行上下文"])
logger = logging.getLogger(__name__)

if settings.GEWU_NATIVE_PROJECT_ID > 0 and settings.GEWU_NATIVE_APPROVAL:
    from app.api.native_sync import native_batch

    router.add_api_route("/native-batch", native_batch, methods=["POST"], include_in_schema=False)


async def _authorize_runtime_context_request(
    *,
    project_id: int,
    authorization: str,
    x_data_sync_token: str,
    db,
) -> str:
    """Authorize either a project user or the configured internal sync service."""

    provided_service_token = str(x_data_sync_token or "").strip()
    expected_service_token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    if provided_service_token:
        if not expected_service_token:
            raise HTTPException(status_code=503, detail="DATA_SYNC_INTERNAL_TOKEN 未配置")
        if not hmac.compare_digest(provided_service_token, expected_service_token):
            raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")
        return "internal_service"

    scheme, _, token = str(authorization or "").strip().partition(" ")
    if scheme.casefold() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="缺少插件运行上下文访问凭证")
    current_user = await get_current_identity(token=token.strip(), db=db)
    await verify_project_access(int(project_id), current_user, db)
    return "project_user"


async def _lock_runtime_context_scope(db, project_id: int) -> None:
    from services.ontology_modeling_scope import OntologyModelingScopeService

    await OntologyModelingScopeService(db).get_state(int(project_id), for_update=True)


def _scope_api_source_scans(
    source_scans: list[dict[str, Any]],
    scope_config: dict[str, Any],
) -> list[dict[str, Any]]:
    sync = scope_config.get("api_source_sync") if isinstance(scope_config, dict) else None
    if not isinstance(sync, dict):
        return list(source_scans or [])
    binding_ids = {
        int(value)
        for value in (
            sync.get("resource_binding_ids")
            or [sync.get("resource_binding_id")]
        )
        if value is not None and int(value) > 0
    }
    if not binding_ids:
        raise ValueError("API source sync scope requires resource_binding_id")
    # API 绑定只限定「从哪些 API 表读取」，不能连带删掉由这些表派生出来的
    # 本地数据集。真实形态：API 三级部门 + 四级小组先物化为 staging 数据集，
    # 本体对象的主来源已切到数据集；若这里只保留带 resource_binding_id 的扫描，
    # 计划里会出现对象主表与 sources 不一致，最终仍按旧 API 表写出 18 行。
    derived_local_scans = [
        dict(scan)
        for scan in source_scans or []
        if not int(((scan.get("source_ref") or {}).get("resource_binding_id") or 0))
        and str(scan.get("storage") or "").strip().lower() == "postgresql_view_v2"
    ]
    selected = [
        dict(scan)
        for scan in source_scans or []
        if int(((scan.get("source_ref") or {}).get("resource_binding_id") or 0)) in binding_ids
    ]
    if not selected:
        raise ValueError(
            f"ResourceBinding {sorted(binding_ids)} is not present in the published source snapshot"
        )
    window = sync.get("window") if isinstance(sync.get("window"), dict) else {}
    read_context = {
        "policy_id": int(sync.get("policy_id") or 0),
        "resource_binding_ids": sorted(binding_ids),
        "checkpoint_version": int(sync.get("checkpoint_version") or 0),
        "read_mode": str(sync.get("read_mode") or "incremental"),
        "lower_bound": window.get("lower_bound"),
        "upper_bound": window.get("upper_bound"),
        "committed_cursor": dict(window.get("committed_cursor") or {}),
    }
    for scan in selected:
        scan["read_context"] = read_context
    # 试同步只按选定 API 资源读取，不能顺带扫描完整派生表。
    return selected if sync.get('row_limit') is not None else [*derived_local_scans, *selected]


async def _ensure_grouped_api_source_scans(
    *,
    db,
    project_id: int,
    source_scans: list[dict[str, Any]],
    scope_config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Fill every binding selected by a grouped API policy into the plan.

    The mapping builder only emits scans referenced by executable mapping facts.
    Some governed classes use the same binding for multi-table enrichment and
    can therefore be absent from that initial scan list.  A grouped policy still
    needs every explicitly selected binding so the pipeline can read all five
    source tables in one run.
    """
    sync = scope_config.get("api_source_sync") if isinstance(scope_config, dict) else None
    if not isinstance(sync, dict):
        return list(source_scans or [])
    binding_ids = [
        int(value)
        for value in (
            sync.get("resource_binding_ids")
            or [sync.get("resource_binding_id")]
        )
        if value is not None and int(value) > 0
    ]
    existing_binding_ids = {
        int(((scan.get("source_ref") or {}).get("resource_binding_id") or 0))
        for scan in source_scans or []
    }
    missing_ids = [value for value in binding_ids if value not in existing_binding_ids]
    if not missing_ids:
        return list(source_scans or [])
    bindings = (await db.execute(
        select(ApiSourceResourceBinding).where(
            ApiSourceResourceBinding.project_id == int(project_id),
            ApiSourceResourceBinding.id.in_(missing_ids),
        )
    )).scalars().all()
    binding_by_id = {int(item.id): item for item in bindings}
    datasource_ids = {int(item.datasource_id) for item in bindings}
    datasources = (await db.execute(
        select(DataSource).where(DataSource.id.in_(datasource_ids))
    )).scalars().all()
    datasource_by_id = {int(item.id): item for item in datasources}
    completed = list(source_scans or [])
    for binding_id in missing_ids:
        binding = binding_by_id.get(binding_id)
        if binding is None:
            continue
        datasource = datasource_by_id.get(int(binding.datasource_id))
        if datasource is None:
            continue
        schema = binding.schema_snapshot if isinstance(binding.schema_snapshot, dict) else {}
        fields = [
            str(item.get("name") or item.get("source_key") or "").strip()
            for item in (schema.get("columns") or [])
            if isinstance(item, dict) and str(item.get("name") or item.get("source_key") or "").strip()
        ]
        completed.append({
            "scan_id": f"binding-{binding.id}",
            "datasource_id": int(binding.datasource_id),
            "datasource_type": str(binding.connector_key or datasource.type or ""),
            "table_name": str(binding.remote_resource_id),
            "table_ref": str(binding.resource_name or binding.remote_resource_id),
            "schema_name": None,
            "fields": fields,
            "row_count": None,
            "storage": "api_source",
            "cursor_field": "opaque",
            "partitioning": "provider_page",
            "source_ref": {
                "datasource_id": int(binding.datasource_id),
                "resource_binding_id": int(binding.id),
                "resource_id": str(binding.remote_resource_id),
                "connector_key": str(binding.connector_key or datasource.type or ""),
                "connector_version": str(binding.connector_version or ""),
                "provider_key": str(binding.provider_key or ""),
                "provider_version": str(binding.provider_version or ""),
            },
            "access_ref": {
                "datasource_id": int(binding.datasource_id),
                "resource_binding_id": int(binding.id),
                "remote_resource_id": str(binding.remote_resource_id),
                "connector_key": str(binding.connector_key or datasource.type or ""),
                "connector_version": str(binding.connector_version or ""),
                "provider_key": str(binding.provider_key or ""),
                "provider_version": str(binding.provider_version or ""),
            },
        })
    # 新补齐的显式绑定也必须使用同一不可变窗口，不能因追加扫描而默认全量读取。
    return _scope_api_source_scans(completed, scope_config)


def _classes_identity_blockers(
    ontology_snapshot: dict[str, Any] | None,
    *,
    ignored_waiver_tokens: Any = None,
) -> list[dict[str, Any]]:
    """纯函数：有来源表的对象缺少可执行身份规则时的阻断项。

    复用发布门禁的唯一判据（`services.ontology_identity_applicability` /
    `_missing_identity_rule_blockers`），避免数据同步跑到运行期才抛
    `MappingIRContractError`（2026-11-04 项目 268/626）。
    """

    from app.services.ontology_mapping.publishing import _missing_identity_rule_blockers

    classes = list((ontology_snapshot or {}).get("classes") or [])
    return _missing_identity_rule_blockers(
        {"classes": classes},
        ignored_waiver_tokens=ignored_waiver_tokens,
    )


def _identity_execution_skips(ontology_snapshot):
    return [
        {'level': 'class', 'class_name': item['target'], 'code': item['code'],
         'message': f"{item['reason']} 本次跳过该对象的实例写入，保留对象定义。"}
        for item in _classes_identity_blockers(ontology_snapshot) if item.get('target')
    ]


def _project_execution_skips(issues):
    scopes = {
        'entity': ('class', 'class_name', 'entity_key'),
        'relationship': ('relationship', 'relationship_key', 'relationship_key'),
        'mapping': ('attribute', 'mapping_definition_id', 'mapping_definition_id'),
    }
    skips = []
    for issue in issues or []:
        if not isinstance(issue, dict) or issue.get('scope_type') not in scopes:
            continue
        level, parameter, locator = scopes[issue['scope_type']]
        if issue.get(locator):
            skips.append({'level': level, parameter: issue[locator],
                          'code': issue.get('code'), 'message': issue.get('reason')})
    return skips


async def _assert_classes_identity_ready(
    db,
    ontology_snapshot: dict[str, Any] | None,
    *,
    project_id: int,
    publish_namespace: str | None,
    ignored_waiver_tokens: Any = None,
) -> None:
    """同步前置校验：有来源表的对象必须有可执行身份规则（D7）。"""

    from services.ontology_governance_dispositions import load_ignored_waiver_tokens

    if ignored_waiver_tokens is None:
        ignored_waiver_tokens = await load_ignored_waiver_tokens(db, project_id=int(project_id))
    blockers = _classes_identity_blockers(
        ontology_snapshot,
        ignored_waiver_tokens=ignored_waiver_tokens,
    )
    if not blockers:
        return
    names = "、".join(
        str(item.get("entity_key") or item.get("class_name") or item.get("target") or "")
        for item in blockers[:8]
    )
    raise MappingPublishBlockedError(
        project_id=int(project_id),
        publish_namespace=publish_namespace,
        message=f"存在缺少身份规则的对象，不能发起数据同步：{names}",
        blockers=[
            {
                **item,
                "severity": item.get("severity") or "high",
                "sync_handling": "hard_blocked",
                "sync_decision": "block",
            }
            for item in blockers
        ],
    )


def _execution_sources_for_dispatch_check(
    plan: dict[str, Any], scope_config: dict[str, Any],
) -> list[dict[str, Any]]:
    """只投影授权检查所需来源，不修改冻结计划或 checksum。

    普通范围遵循 resolve_pipeline_scope：空选择为全量；关系只从原始选择扩一层。
    额外保留关系与 lookup 的辅助读来源，不能用取消对象选择绕过辅助 API 授权。
    """
    from services.mapping_source_coherence import _SourceScans
    from services.relationship_validation_evidence import effective_relationship_materialization_status
    from services.relation_fetch_spec import parse_relation_conditions

    sources = [item for item in plan.get("sources") or [] if isinstance(item, dict)]
    selected = {str(item).strip() for item in scope_config.get("selected_classes") or [] if str(item or "").strip()}
    if not selected:
        return sources
    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    classes = [item for item in ontology.get("classes") or [] if isinstance(item, dict)]
    by_name = {str(item.get("class_name") or item.get("entity_key") or "").strip(): item for item in classes}
    unknown = selected - by_name.keys()
    if unknown:
        raise ValueError("选择的本体对象不存在于发布计划：" + "、".join(sorted(unknown)))
    catalog = _SourceScans(sources, classes)
    if len(catalog.scans) != len(sources):
        # 元数据不完整时无法证明 API 已排除，保持原检查的失败关闭行为。
        return sources
    needed: set[str] = set()

    def include(table: Any, reference: dict[str, Any] | None = None) -> None:
        reference = dict(reference or {})
        if reference.get("data_source_id"):
            reference.setdefault("datasource_id", reference["data_source_id"])
        needed.update(catalog.candidates(str(table or ""), reference))

    enabled = set(selected)
    relations = []
    waived = {str(token)[len("relationship:"):] for token in plan.get("waived_blocker_tokens") or []
              if str(token).startswith("relationship:")}
    for edge in ontology.get("relationships") or ontology.get("relations") or []:
        if not isinstance(edge, dict) or str(edge.get("materialization_mode") or "").strip().lower() == "semantic_only":
            continue
        endpoints = {str(edge.get("from_class") or ""), str(edge.get("to_class") or "")}
        if not selected.intersection(endpoints):
            continue
        if scope_config.get("include_related_classes") is False and not endpoints.issubset(selected):
            # 显式只同步所选对象：跨范围关系不执行，也不能由其端点扩大 API 读取范围。
            continue
        key = str(edge.get("relationship_key") or edge.get("edge_name") or "")
        if key in waived and effective_relationship_materialization_status(edge) != "validated":
            continue
        relations.append(edge)
        enabled.update(str(edge.get(key) or "") for key in ("from_class", "to_class"))
    for name in enabled:
        item = by_name.get(name) or {}
        identity = dict(item.get("identity_rule")) if isinstance(item.get("identity_rule"), dict) else {}
        if identity.get("data_source_id"):
            identity.setdefault("datasource_id", identity["data_source_id"])
        table = str(identity.get("primary_source_table") or "")
        if not table and item.get("source_refs"):
            # 缺身份主表不能证明该来源不读；身份门禁另行负责具体诊断。
            return sources
        candidates = catalog.identity_candidates(table, identity, item.get("source_refs")) if table else []
        if len(candidates) > 1:
            raise ValueError(f"对象 {name} 的来源扫描不唯一，请补充 datasource_id/schema_name 或 scan_id")
        if table and not candidates:
            raise ValueError(f"对象 {name} 的主来源表 {table} 没有可读的来源扫描")
        needed.update(candidates)
    for edge in relations:
        rule = edge.get("relationship_rule") if isinstance(edge.get("relationship_rule"), dict) else {}
        spec = edge.get("relation_fetch_spec") if isinstance(edge.get("relation_fetch_spec"), dict) else {}
        active_spec = spec.get("contract") == "relation_fetch_spec/v1"
        driver = {**(rule.get("materialization_driver") or {}), **(spec.get("driver") or {} if active_spec else {})}
        include(driver.get("table"), driver)
        conditions = spec if active_spec else parse_relation_conditions(rule)
        table_sources = conditions.get("table_sources") or rule.get("table_sources") or {}
        table_datasources = conditions.get("table_datasources") or rule.get("table_datasources") or {}
        for condition in [*(conditions.get("hops") or []), *(conditions.get("filters") or []),
                          *(conditions.get("not_null") or [])]:
            for key in ("left_table", "right_table", "table", "from_table", "to_table"):
                table = condition.get(key)
                if not table:
                    continue
                reference = dict(table_sources.get(table) or {})
                if table_datasources.get(table):
                    reference.setdefault("datasource_id", table_datasources[table])
                include(reference.get("table_name") or reference.get("table") or table, reference)
    mapping = plan.get("mapping") if isinstance(plan.get("mapping"), dict) else {}
    for rule in mapping.get("rules") or []:
        ir = rule.get("mapping_ir") if isinstance(rule, dict) and isinstance(rule.get("mapping_ir"), dict) else {}
        target = ir.get("target_ref") or {}
        if str(target.get("entity_key") or target.get("class_name") or "") not in enabled:
            continue
        for step in ir.get("execution_plan") or []:
            if str(step.get("type") or "") != "lookup_map":
                continue
            params = step.get("params") or {}
            table = params.get("table") or params.get("table_name")
            if table:
                include(table, params)
    return [item for item in sources if str(item.get("scan_id") or "") in needed]


def _assert_api_sources_dispatch_ready(
    plan: dict[str, Any] | None,
    scope_config: dict[str, Any] | None,
    *,
    project_id: int,
    publish_namespace: str | None,
) -> None:
    """API 数据源需从专用入口生成读取范围，再创建同步批次。

    运行期才报 `API source scan is missing its immutable dispatch contract` 太晚，
    这里在生成发布计划时直接给出可操作阻断。
    """

    # 专用 dispatch 的持久化授权校验仍由原通道负责；普通发布只检查实际执行范围。
    if str((scope_config or {}).get("api_source_dispatch_key") or "").strip():
        return
    sources = _execution_sources_for_dispatch_check(plan or {}, scope_config or {})
    api_sources = [
        item
        for item in (sources or [])
        if isinstance(item, dict) and str(item.get("storage") or "").strip().lower() == "api_source"
    ]
    if not api_sources:
        return
    raise MappingPublishBlockedError(
        project_id=int(project_id),
        publish_namespace=publish_namespace,
        message="这次同步包含 API 数据源，请从「API 数据源同步」入口发起。",
        blockers=[{
            "code": "api_source_dispatch_key_required",
            "severity": "high",
            "target_type": "api_source",
            "target": api_sources[0].get("datasource_id"),
            "reason": "系统还不知道这次要从 API 的哪里开始读取、读取哪一段数据，因此暂时不能开始同步。",
            "next_action": "打开「API 数据源同步」，选择或新建同步策略，确认要同步的 API 表和目标数据库后，点击「立即同步一次」。只同步这一次也可以，不需要开启定时同步。",
            "sync_handling": "hard_blocked",
            "sync_decision": "block",
        }],
    )


def _find_plugin(plugin_name: str) -> dict[str, Any] | None:
    manifest = plugin_manager.public_manifest()
    for plugin in manifest.get("plugins") or []:
        if plugin.get("name") == plugin_name and plugin.get("enabled") is not False:
            return plugin
    return None


@router.post("/{plugin_name}/projects/{project_id}", response_model=BaseResponse)
async def scoped_plugin_runtime_context(plugin_name: str, project_id: int, scope: dict[str, Any],
        runtime_mode: str = Query(default="preview"), scope_type: str = Query(default="full"),
        authorization: str = Header(default=""), x_data_sync_token: str = Header(default=""), db=Depends(get_db)):
    return await get_plugin_runtime_context(plugin_name, project_id, runtime_mode, scope_type,
                                            json.dumps(scope), authorization, x_data_sync_token, db)


@router.get("/{plugin_name}/projects/{project_id}", response_model=BaseResponse)
async def get_plugin_runtime_context(
    plugin_name: str,
    project_id: int,
    runtime_mode: str = Query(default="preview"),
    scope_type: str = Query(default="full"),
    scope_config_json: str | None = Query(default=None),
    authorization: str = Header(default=""),
    x_data_sync_token: str = Header(default=""),
    db=Depends(get_db),
):
    await _authorize_runtime_context_request(
        project_id=int(project_id),
        authorization=authorization,
        x_data_sync_token=x_data_sync_token,
        db=db,
    )
    if runtime_mode == "execution":
        await _lock_runtime_context_scope(db, int(project_id))
    plugin = _find_plugin(plugin_name)
    if not plugin:
        raise HTTPException(status_code=404, detail="插件不存在或未启用")

    context_contract = plugin_context_contract(plugin)
    scope_config: dict[str, Any] = {}
    if scope_config_json:
        try:
            parsed = json.loads(scope_config_json)
            if isinstance(parsed, dict):
                scope_config = parsed
        except json.JSONDecodeError:
            scope_config = {}
    try:
        resources = {} if runtime_mode == "semantics" else await _build_resources(
            project_id,
            context_contract["resources"],
            db,
            scope_type=scope_type,
            scope_config=scope_config,
            runtime_mode=runtime_mode,
        )
    except MappingPublishBlockedError as exc:
        detail = exc.to_detail()
        try:
            saved = await record_mapping_publish_failure(db, detail=detail)
            if saved:
                await refresh_project_quality_report_artifacts(db, project_id=project_id)
        except Exception:
            logger.exception(
                "failed to persist mapping publish quality findings for project=%s",
                project_id,
            )
        raise HTTPException(status_code=409, detail=detail) from exc
    if (
        runtime_mode == "execution"
        and "publication_plan" in set(context_contract.get("resources") or [])
    ):
        try:
            saved = await record_mapping_publish_success(
                db,
                project_id=project_id,
                datasource_ids=_mapping_publish_datasource_ids(resources),
                publish_namespace=_mapping_publish_namespace(resources) or scope_config.get("namespace"),
            )
            if saved:
                await refresh_project_quality_report_artifacts(db, project_id=project_id)
        except Exception:
            logger.exception(
                "failed to persist successful mapping publish preflight for project=%s",
                project_id,
            )
    if runtime_mode in {"lineage", "semantics", "semantic_plan"}:
        # 只提取已保存事实，不调用 AI 或发起建模/发布。语义快照不受列表页 500 条上限影响。
        from app.models import AnalyticsSemanticAsset
        from app.api.analytics_semantics import _asset_payload
        semantic_rows = (await db.execute(select(AnalyticsSemanticAsset).where(
            AnalyticsSemanticAsset.project_id == project_id,
            AnalyticsSemanticAsset.asset_type.in_(["term", "rule"])
        ).order_by(AnalyticsSemanticAsset.id))).scalars().all()
        resources["semantic_snapshot"] = {"contract": "data-sync-semantics/v1",
            "assets": [_asset_payload(row) for row in semantic_rows]}
    return BaseResponse.ok(
        data={
            "contract": context_contract["contract"],
            "plugin": plugin_name,
            "project_id": project_id,
            "resources": resources,
        }
    )


def _publication_plan(resources: dict[str, Any]) -> dict[str, Any]:
    value = resources.get("publication_plan")
    return value if isinstance(value, dict) else {}


def _positive_int_or_none(value: Any) -> int | None:
    try:
        parsed = int(value or 0)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _mapping_publish_datasource_ids(resources: dict[str, Any]) -> list[int]:
    plan = _publication_plan(resources)
    datasource_ids: set[int] = set()
    for source in plan.get("sources") or []:
        if not isinstance(source, dict):
            continue
        try:
            parsed = int(source.get("datasource_id") or 0)
        except (TypeError, ValueError):
            continue
        if parsed > 0:
            datasource_ids.add(parsed)
    return sorted(datasource_ids)


def _mapping_publish_namespace(resources: dict[str, Any]) -> str | None:
    plan = _publication_plan(resources)
    ontology = plan.get("ontology") if plan else None
    ontology = ontology if isinstance(ontology, dict) else {}
    value = ontology.get("publish_namespace") or ontology.get("namespace")
    return str(value).strip() if value else None


async def _build_resources(
    project_id: int,
    resource_names: list[str],
    db,
    scope_type: str = "full",
    scope_config: dict[str, Any] | None = None,
    runtime_mode: str = "preview",
) -> dict[str, Any]:
    requested = set(resource_names or [])
    unsupported = sorted(requested - {"publication_plan"})
    if unsupported:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "unsupported_runtime_context_resource",
                "message": "data-sync 运行时上下文只允许 publication_plan：" + ", ".join(unsupported),
                "resources": unsupported,
            },
        )
    if not requested:
        return {}
    effective_scope = scope_config or {}
    publication_plan = await _build_publication_plan(
        project_id=project_id,
        db=db,
        scope_type=scope_type,
        scope_config=effective_scope,
        runtime_mode=runtime_mode,
    )
    if (
        str(runtime_mode or "preview").lower() == "execution"
        and str(effective_scope.get("api_source_dispatch_key") or "").strip()
    ):
        await _bind_api_source_dispatch_plan_checksum(
            db=db,
            project_id=project_id,
            scope_config=effective_scope,
            plan_checksum=str(publication_plan.get("plan_checksum") or ""),
        )
    return {"publication_plan": publication_plan}


def _canonical_api_source_dispatch_scope(scope_config: dict[str, Any]) -> dict[str, Any]:
    sync = scope_config.get("api_source_sync") if isinstance(scope_config, dict) else None
    sync = sync if isinstance(sync, dict) else {}
    window = sync.get("window") if isinstance(sync.get("window"), dict) else {}
    return {
        "dispatch_key": str(scope_config.get("api_source_dispatch_key") or "").strip(),
        "policy_id": int(sync.get("policy_id") or 0),
        "resource_binding_id": int(sync.get("resource_binding_id") or 0),
        "resource_binding_ids": sorted({
            int(value)
            for value in (
                sync.get("resource_binding_ids")
                or [sync.get("resource_binding_id")]
            )
            if value is not None and int(value) > 0
        }),
        "checkpoint_version": int(sync.get("checkpoint_version") or 0),
        "read_mode": str(sync.get("read_mode") or "incremental").strip().lower(),
        **({'row_limit': sync['row_limit']} if sync.get('row_limit') is not None else {}),
        "window": {
            "lower_bound": window.get("lower_bound") or None,
            "upper_bound": window.get("upper_bound") or None,
            "committed_cursor": dict(window.get("committed_cursor") or {}),
        },
    }


async def _bind_api_source_dispatch_plan_checksum(
    *,
    db,
    project_id: int,
    scope_config: dict[str, Any],
    plan_checksum: str,
) -> None:
    requested = _canonical_api_source_dispatch_scope(scope_config)
    checksum = str(plan_checksum or "").strip().lower()
    if not requested["dispatch_key"] or requested["policy_id"] <= 0:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "api_source_dispatch_contract_invalid",
                "message": "API source execution scope 缺少 dispatch key 或 policy id。",
            },
        )
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "api_source_dispatch_plan_checksum_invalid",
                "message": "API source publication plan checksum 无效。",
            },
        )

    dispatch = await db.scalar(
        select(ApiSourceSyncDispatch)
        .where(
            ApiSourceSyncDispatch.project_id == int(project_id),
            ApiSourceSyncDispatch.policy_id == requested["policy_id"],
            ApiSourceSyncDispatch.release_payload["scope_config"][
                "api_source_dispatch_key"
            ].as_string() == requested["dispatch_key"],
        )
        .with_for_update()
    )
    if dispatch is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "api_source_dispatch_not_bound",
                "message": "API source execution plan 没有对应的 release batch dispatch。",
            },
        )
    if dispatch.release_batch_id is None:
        # 调度器先创建 dispatch（pending、release_batch_id 为空），再由
        # data-sync 的 create_release_batch 触发本运行时上下文构建。此时批次
        # 尚未创建、plan checksum 也还没生成，不能要求 release_batch_id 已绑定；
        # 将 checksum 绑定推迟到批次创建并 run 之后（dispatch 变为 queued/running）。
        return
    if str(dispatch.status or "").lower() not in {"queued", "running"}:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "api_source_dispatch_not_active",
                "message": f"API source dispatch 当前状态不允许绑定执行计划: {dispatch.status}",
            },
        )

    release_payload = dict(dispatch.release_payload or {})
    persisted_scope = release_payload.get("scope_config")
    persisted_scope = persisted_scope if isinstance(persisted_scope, dict) else {}
    persisted = _canonical_api_source_dispatch_scope(persisted_scope)
    persisted_window = dispatch.window if isinstance(dispatch.window, dict) else {}
    immutable_checks = {
        "dispatch key": persisted["dispatch_key"] == requested["dispatch_key"]
        and str(persisted_window.get("dispatch_key") or requested["dispatch_key"])
        == requested["dispatch_key"],
        "policy": int(dispatch.policy_id) == requested["policy_id"] == persisted["policy_id"],
        "resource binding": (
            requested["resource_binding_ids"] == persisted["resource_binding_ids"]
            == sorted({
                int(value)
                for value in (
                    persisted_window.get("resource_binding_ids")
                    or [persisted_window.get("resource_binding_id")]
                )
                if value is not None and int(value) > 0
            })
        ),
        "checkpoint version": (
            requested["checkpoint_version"]
            == persisted["checkpoint_version"]
            == int(persisted_window.get("checkpoint_version") or requested["checkpoint_version"])
        ),
        "read mode": requested["read_mode"] == persisted["read_mode"],
        "row limit": requested.get('row_limit') == persisted.get('row_limit'),
        "window": requested["window"] == persisted["window"],
        "release candidate": scope_config.get("release_candidate_id") == persisted_scope.get("release_candidate_id"),
        "release content": scope_config.get("release_content_hash") == persisted_scope.get("release_content_hash"),
    }
    failed = next((name for name, valid in immutable_checks.items() if not valid), None)
    if failed:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "api_source_dispatch_contract_conflict",
                "message": f"API source dispatch immutable {failed} 不一致。",
            },
        )

    bound_checksum = str(release_payload.get("plan_checksum") or "").strip().lower()
    if bound_checksum:
        if bound_checksum != checksum:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "api_source_dispatch_plan_checksum_conflict",
                    "message": "API source dispatch 已绑定不同的 publication plan checksum。",
                },
            )
        return

    release_payload["plan_checksum"] = checksum
    dispatch.release_payload = release_payload
    await db.commit()


async def _build_publication_plan(
    *,
    project_id: int,
    db,
    scope_type: str,
    scope_config: dict[str, Any],
    runtime_mode: str = "preview",
) -> dict[str, Any]:
    publish_namespace = await _resolve_publish_namespace(
        project_id=project_id,
        db=db,
        scope_config=scope_config,
    )
    ontology = await _latest_ontology(project_id=project_id, db=db)
    if ontology is None:
        raise MappingPublishBlockedError(
            project_id=project_id,
            publish_namespace=publish_namespace,
            message="当前项目尚未完成本体建模，无法生成数据同步或 MQL 导出计划。",
            blockers=[
                {
                    "code": "ontology_model_missing",
                    "severity": "high",
                    "target_type": "ontology",
                    "target": project_id,
                    "reason": "当前项目尚未完成本体建模，无法生成数据同步或 MQL 导出计划。",
                    "sync_handling": "hard_blocked",
                    "sync_decision": "block",
                }
            ],
        )
    if str(runtime_mode or "preview").lower() in {"execution", "semantic_plan"} or (
        runtime_mode == "lineage" and _positive_int_or_none(scope_config.get("release_candidate_id"))
    ):
        # 用户可在数据同步时显式选择本体版本（release_candidate_id）：
        # 未指定时沿用最新已发布版本，保持原有行为。
        requested_candidate_id = _positive_int_or_none(
            scope_config.get("release_candidate_id")
        )
        if requested_candidate_id:
            candidate = await db.scalar(
                select(OntologyReleaseCandidate).where(
                    OntologyReleaseCandidate.id == requested_candidate_id,
                    OntologyReleaseCandidate.project_id == project_id,
                )
            )
            if candidate is None:
                raise MappingPublishBlockedError(
                    project_id=project_id,
                    publish_namespace=publish_namespace,
                    message="所选本体版本不存在或不属于当前项目，不能生成同步计划。",
                    blockers=[{
                        "code": "release_candidate_not_found",
                        "severity": "high",
                        "target_type": "ontology_release_candidate",
                        "target": requested_candidate_id,
                        "reason": "所选发布候选不存在或不属于当前项目。",
                        "next_action": "重新选择本体版本或退回最新已发布版本。",
                        "sync_handling": "hard_blocked",
                        "sync_decision": "block",
                    }],
                )
            selected_model = await db.scalar(select(OntologyModel).where(
                OntologyModel.id == candidate.ontology_id, OntologyModel.project_id == project_id))
            if selected_model is None:
                raise ValueError('所选发布版本的本体模型不存在于当前项目')
            ontology = selected_model
            if not str(scope_config.get('namespace') or '').strip():
                publish_namespace = str(ontology.namespace or '').strip() or publish_namespace
            if str(candidate.status or "").strip().lower() not in {"published", "superseded"}:
                raise MappingPublishBlockedError(
                    project_id=project_id,
                    publish_namespace=publish_namespace,
                    message="所选本体版本尚未正式发布，不能用于数据同步。",
                    blockers=[{
                        "code": "release_candidate_not_published",
                        "severity": "high",
                        "target_type": "ontology_release_candidate",
                        "target": requested_candidate_id,
                        "reason": "所选候选当前状态不是已发布版本。",
                        "next_action": "先确认并发布该版本，或在数据同步中选择已发布版本。",
                        "sync_handling": "hard_blocked",
                        "sync_decision": "block",
                    }],
                )
        else:
            candidate = await _latest_published_release_candidate(
                db=db,
                project_id=project_id,
                ontology_id=ontology.id,
            )
        if candidate is None:
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=publish_namespace,
                message="当前工作稿尚未形成已发布版本，不能发起数据同步。",
                blockers=[
                    {
                        "code": "release_candidate_required",
                        "severity": "high",
                        "target_type": "ontology",
                        "target": ontology.id,
                        "reason": "当前项目没有已发布的本体版本候选。",
                        "next_action": "在工作台的治理管理中创建候选，检查通过后确认并发布版本。",
                        "sync_handling": "hard_blocked",
                        "sync_decision": "block",
                    }
                ],
            )
        candidate_plan = await _build_candidate_publication_plan(
            db=db,
            candidate=candidate,
            project_id=project_id,
            scope_type=scope_type,
            scope_config=scope_config,
            publish_namespace=publish_namespace,
            # 已发布版本的同步/导出：不因「当前工作范围变了」而阻断（见函数 docstring）。
            enforce_scope_binding=False,
        )
        # 结构及 ontomap 同步只消费冻结映射，不读取源数据；API 读取窗口仅在数据执行时校验。
        if runtime_mode in {"execution", "lineage"}:
            _assert_api_sources_dispatch_ready(
                candidate_plan,
                scope_config,
                project_id=project_id,
                publish_namespace=publish_namespace,
            )
        # 行范围不是本体结构（不进候选冻结快照），但决定"哪些行参与同步"：
        # 候选路径必须在这里注入，否则已发布版本同步会绕开行过滤。
        return candidate_plan

    # D3：数据同步执行走 lineage 计划时也必须绑定「最新已发布候选」；
    # 未发布工作稿不能直接发起同步（2026-11-04 项目 409 实测缺陷）。
    rebuild_release = None
    if runtime_mode == "lineage" and not scope_config.get("require_published_candidate"):
        from services.ontology_version_service import OntologyVersionService
        latest = await OntologyVersionService(db).get_latest_published_release(ontology_id=ontology.id)
        if latest and isinstance(latest.change_details, dict) and (
            latest.change_details.get("identity_rebuild_namespace") or latest.change_details.get("identity_transition")
        ):
            rebuild_release = latest.id
    if runtime_mode == "lineage" and (scope_config.get("require_published_candidate") or rebuild_release):
        candidate = await _latest_published_release_candidate(
            db=db,
            project_id=project_id,
            ontology_id=ontology.id,
        )
        if candidate is None or (rebuild_release and candidate.ontology_version_id != rebuild_release):
            raise MappingPublishBlockedError(
                project_id=project_id,
                publish_namespace=publish_namespace,
                message="当前工作稿尚未形成已发布版本，不能发起数据同步。",
                blockers=[{
                    "code": "release_candidate_required",
                    "severity": "high",
                    "target_type": "ontology",
                    "target": ontology.id,
                    "reason": "当前项目没有已发布的本体版本候选。",
                    "next_action": "在工作台的治理管理中创建候选，检查通过后确认并发布版本。",
                    "sync_handling": "hard_blocked",
                    "sync_decision": "block",
                }],
            )
        candidate_plan = await _build_candidate_publication_plan(
            db=db,
            candidate=candidate,
            project_id=project_id,
            scope_type=scope_type,
            scope_config=scope_config,
            publish_namespace=publish_namespace,
            enforce_scope_binding=False,
        )
        _assert_api_sources_dispatch_ready(
            candidate_plan,
            scope_config,
            project_id=project_id,
            publish_namespace=publish_namespace,
        )
        return candidate_plan

    ontology_snapshot = await _build_ontology_snapshot(
        project_id=project_id,
        db=db,
        ontology=ontology,
        publish_namespace=publish_namespace,
    )
    identity_skips = _identity_execution_skips(ontology_snapshot)
    mapping_plan = await ontology_mapping_service.build_publication_mapping_plan(
        db,
        project_id,
        publish_namespace=publish_namespace,
        ontology_snapshot=ontology_snapshot,
        compile_missing_simple_rules=runtime_mode != "lineage",
    )
    mapping_plan = mapping_plan if isinstance(mapping_plan, dict) else {}
    mapping_snapshot = dict(mapping_plan.get("mapping_snapshot") or {})
    source_scans = _scope_api_source_scans(
        list(mapping_plan.get("sources") or []),
        scope_config,
    )
    source_scans = await _ensure_grouped_api_source_scans(
        db=db,
        project_id=project_id,
        source_scans=source_scans,
        scope_config=scope_config,
    )
    if runtime_mode == "lineage":
        source_scans = await _refresh_source_scans_to_current_data_revision(db, project_id, source_scans)
        if scope_type == "incremental":
            versions = scope_config.get("source_revisions") or {}
            selected_scans = []
            for original_scan in source_scans:
                binding = versions.get(str(original_scan.get("datasource_id")))
                if not binding:
                    continue
                scan = dict(original_scan)
                if scan.get("storage") != "postgresql_view_v2":
                    raise ValueError("该来源没有可重放的行版本，不能按血缘增量执行")
                if binding.get('mode') != 'full':
                    scan.update({"incremental_data_revision_ids": list(binding["data_revision_ids"]),
                        "incremental_data_revision_id": int(binding["data_revision_id"])})
                if not (scan.get('prepared_extraction') or {}).get('data_revision_id'):
                    scan.update({"data_revision_id": int(binding["data_revision_id"]),
                        "data_fingerprint": str(binding["data_fingerprint"])})
                selected_scans.append(scan)
            if not selected_scans:
                raise ValueError("血缘增量没有可执行的来源扫描")
            source_scans = selected_scans
    semantic_revision_id = ontology_snapshot.get("semantic_revision_id")
    if semantic_revision_id and runtime_mode != "lineage":
        mapping_bundle = await build_mapping_bundle(
            db,
            project_id=project_id,
            ontology_id=ontology.id,
            semantic_revision_id=int(semantic_revision_id),
            manifest={"mapping_snapshot": mapping_snapshot},
            source_schema_refs=source_scans,
        )
        ontology_snapshot.update({
            "mapping_bundle_id": mapping_bundle.id,
            "mapping_bundle_no": mapping_bundle.bundle_no,
            "mapping_bundle_hash": mapping_bundle.content_hash,
        })
        await db.commit()
    quality_policy = dict(mapping_plan.get("quality_policy") or {}) if runtime_mode == "lineage" else await _build_publication_quality_policy(
        db=db,
        project_id=project_id,
        ontology=ontology,
        base_policy=dict(mapping_plan.get("quality_policy") or {}),
    )
    quality_policy['data_sync_skips'] = [
        *(quality_policy.get('data_sync_skips') or []), *identity_skips,
        *_project_execution_skips(mapping_plan.get('scope_skips')),
    ]
    release_scope = await _release_scope_with_source_change_window(
        db=db,
        project_id=project_id,
        scope_type=scope_type,
        scope_config=scope_config,
    )
    try:
        from services.ontology_governance_dispositions import load_ignored_waiver_tokens

        ignored_waiver_tokens = await load_ignored_waiver_tokens(db, project_id=int(project_id))
        # 列级字段取值契约优先于规则级（2026-10-23 闭环）：用户改完字段路径后，
        # 重新生成预览/执行计划立即生效，不要求回头重新保存关系。
        from services.field_value_binding_index import apply_column_bindings_to_ontology

        ontology_snapshot = await apply_column_bindings_to_ontology(
            db,
            project_id=int(project_id),
            ontology_snapshot=ontology_snapshot,
        )
        # 跨跳关系的可读性（2026-10-15）：链路数据面可读时 spec 不带错误的规则问题。
        from services.relation_context_capability import resolvable_relationship_rule_keys

        context_resolvable_keys = await resolvable_relationship_rule_keys(
            db,
            project_id=int(project_id),
            rules={
                str(
                    item.get("relationship_key") or item.get("edge_name") or ""
                ).strip(): item.get("relationship_rule")
                if isinstance(item.get("relationship_rule"), dict)
                else {}
                for item in (
                    ontology_snapshot.get("relationships")
                    or ontology_snapshot.get("relations")
                    or []
                )
                if isinstance(item, dict)
            },
        )
        from services.source_scan_display import enrich_source_scan_display
        source_scans = await enrich_source_scan_display(db, project_id, source_scans)
        from services.sync_source_revision_preflight import apply_managed_revision_preflight

        await apply_managed_revision_preflight(
            db, project_id=project_id, ontology=ontology_snapshot, mapping=mapping_snapshot,
            scans=source_scans, quality_policy=quality_policy,
        )
        plan = build_publication_plan(
            project_id=project_id,
            release_scope=release_scope,
            ontology_snapshot=ontology_snapshot,
            mapping_snapshot=mapping_snapshot,
            source_scans=source_scans,
            quality_policy=quality_policy,
            # 治理待办里被用户忽略的作用域：同步计划不再阻断（口径归一化，2026-09-21）。
            ignored_waiver_tokens=ignored_waiver_tokens,
            context_resolvable_relationship_keys=sorted(context_resolvable_keys),
        )
        plan = bind_lineage_execution(plan) if runtime_mode == "lineage" else plan
        _assert_api_sources_dispatch_ready(
            plan,
            scope_config,
            project_id=project_id,
            publish_namespace=publish_namespace,
        )
        return await _inject_row_scope_filters(plan, db=db, project_id=project_id)
    except MappingPublishBlockedError:
        # 预检阻断（缺身份/API 调度/未发布）保留原始 blocker 码，不再包装。
        raise
    except ValueError as exc:
        # Keep malformed persisted ontology facts as an actionable preflight
        # blocker. Do not leak a raw contract exception as HTTP 500.
        message = str(exc)
        raise MappingPublishBlockedError(
            project_id=project_id,
            publish_namespace=publish_namespace,
            message=f"发布计划校验未通过：{message}",
            blockers=exc.preflight_blockers() if isinstance(exc, (RelationshipPlanError, MappingSampleEvidenceError)) else [
                {
                    "code": "publication_plan_contract_invalid",
                    "severity": "high",
                    "target_type": "ontology",
                    "target": getattr(ontology, "id", None),
                    "reason": message,
                    "sync_handling": "hard_blocked",
                    "sync_decision": "block",
                }
            ],
        ) from exc


async def _inject_row_scope_filters(plan, *, db, project_id: int):
    """把数据源「行范围」编译进发布计划的来源扫描。

    行范围不属于本体结构（不进候选冻结快照），但决定"哪些行参与同步"；
    候选冻结路径与工作稿路径都必须注入，否则已发布版本的同步会绕开行过滤。
    注入后重算 plan checksum —— 行范围一变，在途批次/预检会自动失效。
    """
    if not isinstance(plan, dict):
        return plan
    sources = plan.get("sources")
    if not isinstance(sources, list) or not sources:
        return plan
    from sqlalchemy import select

    from app.models import DataSource
    from services.source_row_scope import build_keep_jsonb_sql, resolve_row_scope_from_config

    datasource_ids = sorted(
        {int(item.get("datasource_id") or 0) for item in sources if isinstance(item, dict)}
        - {0}
    )
    if not datasource_ids:
        return plan
    datasources = {
        int(item.id): item
        for item in (
            await db.execute(select(DataSource).where(DataSource.id.in_(datasource_ids), DataSource.project_id == project_id))
        )
        .scalars()
        .all()
    }
    injected = False
    for source in sources:
        if not isinstance(source, dict):
            continue
        storage = str(source.get("storage") or "").strip().lower()
        if storage not in {"postgresql_view_v2", "external_source"}:
            continue
        datasource = datasources.get(int(source.get("datasource_id") or 0))
        config = getattr(datasource, "config", None) if datasource is not None else None
        row_scope = resolve_row_scope_from_config(config if isinstance(config, dict) else None)
        import hashlib
        import json
        fingerprint = hashlib.sha256(json.dumps(row_scope, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
        if source.get("row_scope") != row_scope or source.get("row_scope_fingerprint") != fingerprint:
            source["row_scope"] = row_scope
            source["row_scope_fingerprint"] = fingerprint
            injected = True
        if not row_scope or storage != "postgresql_view_v2":
            if "row_filter_sql" in source:
                source.pop("row_filter_sql")
                injected = True
            continue
        row_filter_sql = build_keep_jsonb_sql(
            row_scope["exclusions"],
            match_mode=row_scope["match_mode"],
        )
        if not row_filter_sql:
            continue
        source["row_filter_sql"] = row_filter_sql
        injected = True
    if injected and ("plan_checksum" in plan or "publication_plan_checksum" in plan):
        from services.data_sync_publication_plan import (
            _recompute_publication_plan_checksum,
        )

        plan = _recompute_publication_plan_checksum(plan)
    return plan


async def _latest_published_release_candidate(
    *,
    db,
    project_id: int,
    ontology_id: int,
    before_candidate_id: int | None = None,
) -> OntologyReleaseCandidate | None:
    """最近已发布候选；``before_candidate_id`` 用于取"被同步版本的上一个版本"。

    同步预览必须传 ``before_candidate_id``：一键同步用的就是最近已发布候选，
    不排除它就会拿**自己的快照跟自己比**，「本体变更」恒为 0——用户会以为平台
    没看到他改的本体（真实缺陷，项目 217 删了类却显示 0）。
    """
    statement = select(OntologyReleaseCandidate).where(
        OntologyReleaseCandidate.project_id == project_id,
        OntologyReleaseCandidate.ontology_id == ontology_id,
    )
    if before_candidate_id is not None:
        # 历史版本在发布新版本时会被置为 superseded，取"上一个版本"必须把 superseded 算进来，
        # 否则会查不到基线、结构差异恒为 0（真实踩过：项目 217 的一版就是 superseded）。
        # 但 superseded 里混着**从未发布过**的候选：回退（rollback_to_snapshot）会把
        # validating/pending_confirmation/pending_review/approved 的候选一并置 superseded，
        # 它们 published_at 为空。用它们当基线会拿"从没成为正式版本的内容"去比结构差异，
        # 破坏性判定（object_removed/attribute_removed…）随之失真；而且这些候选的校验快照
        # 已随回退失效，喂给发布计划会变成消不掉的 release_validation_stale。
        # ⇒ 追加"确实发布过"的判据 `published_at IS NOT NULL`（与 release_candidates.
        # `_last_published_candidate_query` 同一口径）。published 分支不加此条件，语义不变。
        statement = statement.where(
            OntologyReleaseCandidate.status.in_(["published", "superseded"]),
            OntologyReleaseCandidate.published_at.is_not(None),
            OntologyReleaseCandidate.id < int(before_candidate_id),
        )
    else:
        statement = statement.where(OntologyReleaseCandidate.status == "published")
    return await db.scalar(
        statement.order_by(
            OntologyReleaseCandidate.published_at.desc(),
            OntologyReleaseCandidate.id.desc(),
        ).limit(1)
    )


async def _resolve_target_eligibility_from_control_plane(
    *,
    project_id: int,
    release_quality_status: str,
    user_consented: bool = False,
) -> dict[str, str] | None:
    """Evaluate per-target sync eligibility from the data-sync control plane.

    A frozen candidate plan declares no per-target eligibility.  Wildcarding
    it to ``ready`` without evidence is forbidden, so this reads the current
    publication targets of the project and promotes exactly the targets whose
    connection/protocol test succeeded (``last_test_status == "success"``)
    while the release itself passed validation.  When the user explicitly
    selected the ontology version (``user_consented``), the release quality
    status no longer gates eligibility — the platform reminds and the user
    decides, so targets that passed the connection test are promoted even for
    versions with known defects.  Returns ``None`` when the control plane is
    unavailable or the project has no targets, in which case the caller must
    keep the conservative ``{"*": "not_evaluated"}`` fallback.
    """

    try:
        from services.release_validation_service import resolve_current_target_context

        context = await resolve_current_target_context(None, project_id=int(project_id))
    except Exception as exc:
        logger.warning(
            "Unable to evaluate target eligibility from data-sync control plane: project_id=%s: %s",
            project_id,
            exc,
        )
        return None
    targets = context.get("targets") if isinstance(context, dict) else None
    if not isinstance(targets, list) or not targets:
        return None
    release_passed = str(release_quality_status or "").strip().lower() in {
        "passed", "released_with_waiver"
    }
    eligibility: dict[str, str] = {}
    for item in targets:
        if not isinstance(item, dict):
            continue
        target_type = str(item.get("target_type") or "").strip().lower()
        if target_type in {"onn", "m3"}:
            normalized_type = "m3"
        elif target_type in {"smart_qa", "smartqa"}:
            normalized_type = "smartqa"
        elif target_type == "platform" and project_id == settings.GEWU_NATIVE_PROJECT_ID:
            normalized_type = "platform"
        elif target_type in {"postgresql", "mysql", "dm", "dameng"}:
            # 数据库目标（含达梦）同样按「连接测试成功 + 发布校验通过」逐目标判定资格，
            # 否则永远停在 not_evaluated，数据同步发布批次会被 release_target_not_ready 阻断。
            normalized_type = "dm" if target_type in {"dm", "dameng"} else target_type
        else:
            continue
        target_id = item.get("id")
        if target_id is None:
            continue
        tested_ok = str(item.get("last_test_status") or "").strip().lower() == "success"
        eligibility[f"{normalized_type}:{target_id}"] = (
            "ready" if ((release_passed or user_consented) and tested_ok) else "not_evaluated"
        )
    return eligibility or None


async def _release_scope_with_source_change_window(
    *,
    db,
    project_id: int,
    scope_type: str,
    scope_config: dict[str, Any] | None,
) -> dict[str, Any]:
    """组装发布计划 release_scope，并附上源侧「数据变更窗口」事实。

    窗口只是给数据同步侧的「本次变更」预览提供源侧口径（水位字段、变更集每表
    增删改行数、删除策略），不参与同步决策；装配失败时降级为不带窗口，绝不让
    预览信息拖垮发布计划本身。
    """
    release_scope = {"scope_type": scope_type or "full", **dict(scope_config or {})}
    try:
        release_scope["source_change_window"] = await _build_source_change_window(
            db=db,
            project_id=int(project_id),
            scope_type=scope_type,
            scope_config=dict(scope_config or {}),
        )
    except Exception:
        logger.warning(
            "failed to build source change window for project=%s", project_id, exc_info=True
        )
    return release_scope


async def _build_source_change_window(
    *,
    db,
    project_id: int,
    scope_type: str,
    scope_config: dict[str, Any],
) -> dict[str, Any]:
    """读取源侧变更策略与变更集，产出确定性的「数据变更窗口」事实。

    发布计划的 checksum 覆盖 ``release_scope``：预检与执行两次装配必须逐字节一致，
    因此这里只放确定性事实（策略参数 + 变更集自带的行数/水位），**不写 now()**。
    「本次截止 = now - 安全延迟」属于展示口径，由数据同步侧渲染预览时自行推导。
    """
    from sqlalchemy import select

    from app.models import SourceDataChangeBatch
    from app.services.project_policy_service import get_project_policy
    from services.source_change_policy import resolve_source_change_policy

    scope = str(scope_type or "full").strip().lower()
    project_policy = await get_project_policy(db, int(project_id))
    policy, policy_revision = resolve_source_change_policy(project_policy, {})
    data_policy = dict(policy.get("data") or {})
    window: dict[str, Any] = {
        "available": False,
        "scope_type": scope,
        "policy_revision": policy_revision,
        "data_mode": str(data_policy.get("mode") or "disabled"),
        "watermark_field": data_policy.get("watermark_field"),
        "stable_key_fields": list(data_policy.get("stable_key_fields") or []),
        "overlap_seconds": int(data_policy.get("overlap_seconds") or 0),
        "safety_delay_seconds": int(data_policy.get("safety_delay_seconds") or 0),
        "delete_mode": str(data_policy.get("delete_mode") or "block"),
        "auto_approve": bool(data_policy.get("auto_approve")),
        "batch_id": None,
        "batch_status": None,
        "approval_status": None,
        "batch_created_at": None,
        "datasource_id": None,
        "origin": None,
        "watermark_value": None,
        "window_start": None,
        "delete_capability": None,
        "tables": [],
        "totals": {"insert": 0, "update": 0, "delete": 0, "events": 0},
        "notes": [],
    }
    if window["data_mode"] == "disabled":
        window["notes"].append(
            "源侧数据监测未启用（data.mode=disabled）：本次同步不绑定 CDC 变更集，"
            "写入范围由本体选择范围决定，没有水位窗口可对齐。"
        )

    batch_ids = [
        str(value).strip()
        for value in (
            scope_config.get("change_set_id"),
            scope_config.get("source_change_batch_id"),
            scope_config.get("source_data_batch_id"),
        )
        if str(value or "").strip()
    ]
    if not batch_ids:
        if window["data_mode"] != "disabled":
            window["notes"].append(
                "本次没有绑定变更集（全量范围）：即使目标结构没有任何变更，"
                "所选对象的数据也会整份重写。"
            )
        return window

    batch = await db.scalar(
        select(SourceDataChangeBatch)
        .where(
            SourceDataChangeBatch.project_id == int(project_id),
            SourceDataChangeBatch.batch_id.in_(batch_ids),
        )
        .order_by(SourceDataChangeBatch.created_at.desc())
        .limit(1)
    )
    if batch is None:
        window["notes"].append(
            "变更集 " + "、".join(batch_ids) + " 不在当前项目下，无法读取它的行级事实。"
        )
        return window

    summary = dict(batch.summary or {}) if isinstance(batch.summary, dict) else {}
    tables: list[dict[str, Any]] = []
    totals = {"insert": 0, "update": 0, "delete": 0, "events": 0}
    for item in summary.get("tables") or []:
        if not isinstance(item, dict):
            continue
        table_name = str(item.get("table_name") or item.get("table") or "").strip()
        if not table_name:
            continue
        counts = {
            "insert": int(item.get("insert_count") or 0),
            "update": int(item.get("update_count") or 0),
            "delete": int(item.get("delete_count") or 0),
        }
        tables.append({"table_name": table_name, **counts})
        for key in ("insert", "update", "delete"):
            totals[key] += counts[key]
    totals["events"] = len(
        [value for value in (summary.get("event_ids") or []) if str(value).strip()]
    )
    cursor = dict(summary.get("cursor") or {}) if isinstance(summary.get("cursor"), dict) else {}
    positions = [
        item for item in (summary.get("source_positions") or []) if isinstance(item, dict)
    ]
    watermark_value = cursor.get("watermark_value")
    if watermark_value is None and positions:
        watermark_value = positions[-1].get("watermark_value")
    previous = await db.scalar(
        select(SourceDataChangeBatch)
        .where(
            SourceDataChangeBatch.project_id == int(project_id),
            SourceDataChangeBatch.datasource_id == int(batch.datasource_id),
            SourceDataChangeBatch.created_at < batch.created_at,
        )
        .order_by(SourceDataChangeBatch.created_at.desc())
        .limit(1)
    )
    previous_cursor: dict[str, Any] = {}
    if previous is not None and isinstance(previous.summary, dict):
        raw_cursor = previous.summary.get("cursor")
        previous_cursor = dict(raw_cursor) if isinstance(raw_cursor, dict) else {}
    delete_mode = str(summary.get("delete_mode") or window["delete_mode"])
    delete_capability = bool(summary.get("delete_capability"))
    resolved_watermark_field = str(
        cursor.get("watermark_field") or window["watermark_field"] or ""
    ).strip()
    window.update({
        "available": True,
        "batch_id": str(batch.batch_id),
        "batch_status": str(batch.status or ""),
        "approval_status": str(batch.approval_status or ""),
        "batch_created_at": batch.created_at.isoformat() if batch.created_at else None,
        "datasource_id": int(batch.datasource_id),
        "origin": str(batch.origin or ""),
        "watermark_field": resolved_watermark_field or None,
        "watermark_value": watermark_value,
        "window_start": (
            previous_cursor.get("watermark_value")
            or (
                previous.created_at.isoformat()
                if previous is not None and previous.created_at
                else None
            )
        ),
        "delete_mode": delete_mode,
        "delete_capability": delete_capability,
        "tables": tables,
        "totals": totals,
    })
    if window["approval_status"] and window["approval_status"] != "approved":
        window["notes"].append(
            f"变更集当前审批状态为 {window['approval_status']}：未批准前不会进入同步范围。"
        )
    window["notes"].append(
        f"增量写入范围 = 变更集内的 {totals['insert'] + totals['update']} 行"
        f"（新增 {totals['insert']} / 更新 {totals['update']}），不是整表重写。"
    )
    if window["watermark_field"]:
        window["notes"].append(
            f"水位字段 {window['watermark_field']}：窗口自 {window['window_start'] or '（上一个变更集）'} 起，"
            f"回拨重叠 {window['overlap_seconds']} 秒，安全延迟 {window['safety_delay_seconds']} 秒内的变更默认不计入本次。"
        )
    # 「删除是否真的会下发」「窗口覆盖边界」这类用户可见口径由数据同步侧的
    # 渲染层统一生成（见 change_preview.source_change_window_preview），
    # 这里只提供事实，避免两处文案各自漂移。
    return window


async def _refresh_source_scans_to_current_data_revision(
    db,
    project_id: int,
    scans: list[dict[str, Any]],
    *, include_host_revision: bool = False,
) -> list[dict[str, Any]]:
    """将可变表对齐到宿主当前数据修订，冻结抽取表保留自己的修订和对应指纹。

    增量窗口可额外读取宿主修订来验证源变更区间。它与冻结表的实际行修订可以不同。
    """
    datasource_ids = sorted({
        int(str(scan.get("datasource_id")))
        for scan in scans
        if isinstance(scan, dict) and str(scan.get("datasource_id") or "").strip().isdigit()
    })
    if not datasource_ids:
        return scans
    rows = (await db.execute(
        select(DataSource.id, DataSource.current_data_revision_id).where(
            DataSource.id.in_(datasource_ids),
            DataSource.project_id == int(project_id),
        )
    )).all()
    current_revision_by_datasource = {
        int(datasource_id): int(revision_id)
        for datasource_id, revision_id in rows
        if revision_id is not None
    }
    revisions: dict[int, Any] = {}
    pinned_ids = {int(scan['prepared_extraction']['data_revision_id']) for scan in scans if isinstance(scan, dict)
                  and (scan.get('prepared_extraction') or {}).get('data_revision_id') is not None}
    revision_ids = sorted(set(current_revision_by_datasource.values()) | pinned_ids)
    if revision_ids:
        revision_rows = (await db.execute(
            select(SourceDataRevision).where(SourceDataRevision.id.in_(revision_ids), SourceDataRevision.project_id == int(project_id))
        )).scalars().all()
        revisions = {int(item.id): item for item in revision_rows}
    refreshed = 0
    for scan in scans:
        if not isinstance(scan, dict):
            continue
        raw_datasource_id = str(scan.get("datasource_id") or "").strip()
        if not raw_datasource_id.isdigit():
            continue
        revision_id = current_revision_by_datasource.get(int(raw_datasource_id))
        pinned_id = (scan.get('prepared_extraction') or {}).get('data_revision_id')
        if pinned_id is not None:
            if include_host_revision:
                scan['source_host_revision_id'] = revision_id
            revision_id = int(pinned_id)
            pinned = revisions.get(revision_id)
            if pinned is None or int(pinned.datasource_id) != int(raw_datasource_id):
                raise ValueError('已冻结抽取版本失去其来源数据修订')
        if revision_id is None:
            continue
        scan["data_revision_id"] = int(revision_id)
        revision = revisions.get(int(revision_id))
        fingerprint = str(getattr(revision, "content_fingerprint", "") or "").strip()
        if fingerprint:
            scan["data_fingerprint"] = fingerprint
        refreshed += 1
    if refreshed:
        logger.info(
            "发布计划已核对来源表读取修订：project_id=%s scans=%s/%s",
            project_id,
            refreshed,
            len(scans),
        )
    return scans


async def _build_candidate_publication_plan(
    *,
    db,
    candidate: OntologyReleaseCandidate,
    project_id: int,
    scope_type: str,
    scope_config: dict[str, Any],
    publish_namespace: str | None,
    enforce_scope_binding: bool = True,
) -> dict[str, Any]:
    """Rebuild an execution plan from candidate snapshots only.

    ``enforce_scope_binding``（2026-10-24 用户拍板）：**消费已发布版本**（同步/导出）时不再用
    「当前工作范围」去卡它——发布校验快照本身就是该版本的发布证据；用户随后改工作范围，
    不应该让一个已经发布的版本无法同步。发布新版本时仍按默认 True 严格校验。
    """
    from copy import deepcopy

    fixed_plan = deepcopy(candidate.publication_plan or {})
    ontology_snapshot = dict(
        fixed_plan.get("ontology_snapshot")
        or fixed_plan.get("ontology")
        or candidate.model_snapshot
        or {}
    )
    ontology_snapshot.pop("identity_rebuild_namespace", None)
    ontology_snapshot.pop("identity_alias_jobs", None)
    from services.identity_rekey import execution_identity_binding
    jobs, generation = await execution_identity_binding(
        db, project_id, candidate.ontology_id, candidate.semantic_revision_id, candidate.model_snapshot or ontology_snapshot, fixed_plan,
        getattr(candidate, "ontology_version_id", None))
    if generation:
        ontology_snapshot["identity_rebuild_namespace"] = generation
    if jobs:
        ontology_snapshot["identity_alias_jobs"] = list(jobs)
    # 历史冻结快照可能只有 source_field/技术名而没有顶层 field_name。
    # 与实时预览路径保持同一归一化口径：确定性推导规范 field_name。
    frozen_classes = [
        item for item in (ontology_snapshot.get("classes") or [])
        if isinstance(item, dict)
    ]
    if frozen_classes:
        ontology_snapshot["classes"] = [
            _normalize_ontology_class(item) for item in frozen_classes
        ]
    identity_skips = _identity_execution_skips(ontology_snapshot)
    frozen_relationships = [
        item
        for item in (
            ontology_snapshot.get("relationships")
            or ontology_snapshot.get("relations")
            or []
        )
        if isinstance(item, dict)
    ]
    if frozen_relationships:
        ontology_snapshot["relationships"] = [
            _normalize_ontology_relationship(item) for item in frozen_relationships
        ]
    mapping_snapshot = deepcopy(candidate.mapping_snapshot or {})
    active_snapshot_id = int(candidate.active_validation_snapshot_id or 0)
    snapshot = None
    if active_snapshot_id > 0:
        snapshot = await db.scalar(
            select(OntologyReleaseValidationSnapshot).where(
                OntologyReleaseValidationSnapshot.id == active_snapshot_id,
                OntologyReleaseValidationSnapshot.project_id == int(project_id),
                OntologyReleaseValidationSnapshot.candidate_id == int(candidate.id),
            )
        )
    snapshot_hash = str(getattr(snapshot, "snapshot_hash", "") or "").strip()
    snapshot_status = str(getattr(snapshot, "status", "") or "").strip().lower()
    snapshot_content_hash = str(
        getattr(snapshot, "release_content_hash", "") or ""
    ).strip()
    candidate_content_hash = str(candidate.release_content_hash or "").strip()
    requested_content_hash = str(scope_config.get("release_content_hash") or "").strip()
    if requested_content_hash and requested_content_hash != candidate_content_hash:
        raise MappingPublishBlockedError(project_id=int(project_id), publish_namespace=publish_namespace,
            message="派发固定版本的内容哈希不一致，拒绝切换版本。", blockers=[{
                "code": "published_release_content_mismatch", "severity": "high",
                "target_type": "ontology_release_candidate", "target": candidate.id,
                "reason": "派发固定内容与已发布候选不匹配。", "sync_decision": "block",
            }])
    if (
        snapshot is None
        or snapshot_status != "completed"
        or not snapshot_hash
        or not candidate_content_hash
        or snapshot_content_hash != candidate_content_hash
    ):
        raise MappingPublishBlockedError(
            project_id=int(project_id),
            publish_namespace=publish_namespace,
            message="正式版本缺少有效且未过期的发布校验快照，不能生成同步计划。",
            blockers=[{
                "code": "release_validation_stale",
                "severity": "high",
                "target_type": "release_validation_snapshot",
                "target": active_snapshot_id or None,
                "reason": "活动校验快照缺失、未完成或与正式版本内容哈希不一致。",
                "next_action": "返回本体治理重新执行发布校验。",
                "sync_handling": "hard_blocked",
                "sync_decision": "block",
            }],
        )
    # 发布准入和已发布版本消费是不同边界：消费只核发布事实及冻结内容完整性。
    if enforce_scope_binding:
        from services.ontology_modeling_scope import OntologyModelingScopeService
        from services.ontology_release_candidate_service import ensure_candidate_validation_binding

        current_scope = await OntologyModelingScopeService(db).resolve_project(int(project_id))
        ensure_candidate_validation_binding(candidate, snapshot,
            validation_snapshot_id=int(snapshot.id), validation_snapshot_hash=snapshot_hash,
            current_scope_hash=current_scope.scope_hash, current_scope_revision=current_scope.revision)
    elif (str(candidate.status) not in {"published", "superseded"}
          or not getattr(candidate, "published_at", None)
          or int(candidate.project_id) != int(project_id)):
        raise ValueError("published_release_required: 只能消费本项目实际发布过的版本")
    published_at = getattr(candidate, "published_at", None)
    published_at = published_at.isoformat() if published_at else None
    release_binding = {
        "contract": "published_release_binding/v1", "project_id": int(project_id),
        "candidate_id": int(candidate.id), "content_hash": candidate_content_hash,
        "snapshot_id": int(snapshot.id), "snapshot_hash": snapshot_hash,
        "published_at": published_at, "execution_contract": "legacy-published/v1",
    } if not enforce_scope_binding else None
    finding_rows = []
    if hasattr(db, "execute"):
        # AsyncSession.execute(...).scalars().all() is synchronous after the
        # awaited execute; using AsyncSession.scalars(...).all() here would
        # leave an un-awaited coroutine in the candidate normalization path.
        finding_rows = (
            await db.execute(
                select(OntologyReleaseValidationFinding).where(
                    OntologyReleaseValidationFinding.snapshot_id == int(snapshot.id)
                )
            )
        ).scalars().all()
    quality_policy = _normalize_completion_for_plan(
        dict(candidate.quality_policy or {}),
        validation_findings=[
            {
                "code": getattr(item, "check_key", None),
                "check_key": getattr(item, "check_key", None),
                "status": getattr(item, "status", None),
                "actual_result": getattr(item, "actual_result", None),
                "blocks_data_sync": getattr(item, "blocks_data_sync", None),
                "blocks_version_publish": getattr(item, "blocks_version_publish", None),
                "waivable": getattr(item, "waivable", None),
            }
            for item in finding_rows
        ],
    )
    mapping_bundle = (
        fixed_plan.get("mapping_bundle")
        if isinstance(fixed_plan.get("mapping_bundle"), dict)
        else {}
    )
    ontology_snapshot.update({
        "ontology_id": candidate.ontology_id,
        "ontology_version": candidate.version,
        "version": candidate.version,
        "semantic_revision_id": candidate.semantic_revision_id,
        "mapping_bundle_id": candidate.mapping_bundle_id,
        "release_candidate_id": candidate.id,
        "release_candidate_status": candidate.status,
        "release_candidate_hash": candidate.candidate_hash,
        "release_content_hash": candidate_content_hash,
        "validation_snapshot_id": int(snapshot.id),
        "validation_snapshot_hash": snapshot_hash,
        "published_at": published_at,
        **({"published_release_binding": release_binding} if release_binding else {}),
        "semantic_revision_hash": ontology_snapshot.get("semantic_revision_hash"),
        "mapping_bundle_hash": mapping_bundle.get("hash")
        or ontology_snapshot.get("mapping_bundle_hash"),
        "mapping_rule_version_ids": list(candidate.mapping_rule_version_ids or []),
        "publish_namespace": publish_namespace or ontology_snapshot.get("publish_namespace") or ontology_snapshot.get("namespace"),
    })
    if release_binding and ontology_snapshot.get("identity_attribute_contract"):
        release_binding["execution_contract"] = "published/v1"
    scoped_source_scans = _scope_api_source_scans(
        list(candidate.source_schema_refs or []),
        scope_config,
    )
    scoped_source_scans = await _ensure_grouped_api_source_scans(
        db=db,
        project_id=project_id,
        source_scans=scoped_source_scans,
        scope_config=scope_config,
    )
    from services.sync_scope_coverage import published_scope_coverage
    scoped_source_scans = [dict(scan) for scan in scoped_source_scans]
    await _inject_row_scope_filters({'sources': scoped_source_scans}, db=db, project_id=project_id)
    coverage = published_scope_coverage(scoped_source_scans, ontology_snapshot, mapping_snapshot, candidate_content_hash)
    for scan in scoped_source_scans:
        if scan.get('scan_id') in coverage:
            scan['scope_coverage'] = coverage[scan['scan_id']]
    versions = scope_config.get('source_revisions') or {}
    window = scope_config.get('target_source_window') or {}
    if versions and scope_type == 'incremental':
        scoped_source_scans = await _refresh_source_scans_to_current_data_revision(db, project_id, scoped_source_scans,
                                                                                  include_host_revision=True)
        selected = []
        for scan in scoped_source_scans:
            binding = versions.get(str(scan.get('datasource_id')))
            if not binding:
                continue
            host_revision = scan.pop('source_host_revision_id', scan.get('data_revision_id'))
            if scan.get('storage') != 'postgresql_view_v2' or host_revision != binding.get('data_revision_id'):
                raise ValueError('增量读取窗口的来源版本已变化，请重新预检')
            if binding.get('mode') != 'full':
                scan.update(incremental_data_revision_ids=binding['data_revision_ids'],
                            incremental_data_revision_id=binding['data_revision_id'])
            scan['incremental_change_set_id'] = scope_config.get('change_set_id')
            selected.append(scan)
        if not selected:
            raise ValueError('增量读取窗口没有匹配已发布来源')
        scoped_source_scans = selected
    elif str(scope_type or "full").strip().lower() == "incremental":
        affected_tables = {
            str(value).strip()
            for value in (scope_config.get("source_tables") or [])
            if str(value).strip()
        }
        if affected_tables:
            bound_source_id = (scope_config.get('source_revision') or {}).get('datasource_id')
            scoped_source_scans = [
                dict(scan)
                for scan in scoped_source_scans
                if str(scan.get("table_name") or scan.get("table_ref") or "").strip() in affected_tables
                and (not bound_source_id or str(scan.get('datasource_id')) == str(bound_source_id))
            ]
        if not scoped_source_scans:
            raise MappingPublishBlockedError(
                project_id=int(project_id),
                publish_namespace=publish_namespace,
                message="增量变更没有可执行的来源表扫描范围。",
                blockers=[{
                    "code": "incremental_source_scope_empty",
                    "severity": "high",
                    "target_type": "source_change_set",
                    "target": scope_config.get("change_set_id"),
                    "reason": "已批准变更未能映射到已发布版本的来源表扫描。",
                    "next_action": "重新发布包含该来源表和映射规则的本体版本。",
                    "sync_handling": "hard_blocked",
                    "sync_decision": "block",
                }],
            )
        source_revision = scope_config.get("source_revision") if isinstance(scope_config.get("source_revision"), dict) else {}
        change_set_id = str(scope_config.get("change_set_id") or "")
        for scan in scoped_source_scans:
            storage = str(scan.get("storage") or "").strip().lower()
            if storage in {"postgresql_view", "postgresql_view_v1", "postgresql_view_v2", ""}:
                scan["storage"] = "postgresql_view_v2"
            # 所有来源（含 external_source 关系型数据库：MySQL/DM/PostgreSQL 等）
            # 的增量读取都必须绑定变更集与 data_revision_id，供 data-sync-service
            # 增量 pipeline 定位「变更行」；此前只给 postgresql_view 绑定，导致
            # 关系型数据源的增量同步在 orchestration 阶段报「缺少可执行的
            # data_revision_id 来源范围」。
            if source_revision.get("data_revision_id") is not None:
                scan["incremental_data_revision_id"] = int(source_revision["data_revision_id"])
                if not (scan.get('prepared_extraction') or {}).get('data_revision_id'):
                    scan["data_revision_id"] = int(source_revision["data_revision_id"])
            if source_revision.get("data_fingerprint") and not (scan.get('prepared_extraction') or {}).get('data_revision_id'):
                scan["data_fingerprint"] = str(source_revision["data_fingerprint"])
            scan["incremental_change_set_id"] = change_set_id
    else:
        # 全量/重发用途：读的是**当前**数据，数据版本必须对齐数据源当前版本（见 helper 注释）。
        scoped_source_scans = await _refresh_source_scans_to_current_data_revision(
            db,
            int(project_id),
            scoped_source_scans,
        )
    # 归一化结构变更意图：对比上一个已发布候选的 model_snapshot，识别对象/属性/关系的增删改与重命名。
    from services.ontology_version_service import build_structure_change_intents
    last_published = await _latest_published_release_candidate(
        db=db,
        project_id=int(project_id),
        ontology_id=candidate.ontology_id,
        # 取"被同步版本的上一个已发布版本"作为基线：不排除本次候选就会拿自己跟自己比。
        before_candidate_id=int(candidate.id),
    )
    structure_changes: dict[str, Any] = {}
    structure_changes_baseline = ""
    if last_published is not None and isinstance(getattr(last_published, "model_snapshot", None), dict):
        structure_changes = build_structure_change_intents(
            ontology_snapshot, last_published.model_snapshot
        )
        # 本版相对上一版的版本区间标签：同步页要用它把"发布说明口径"的变更标清楚。
        structure_changes_baseline = f"{last_published.version} → {candidate.version}"

    # 「本体变更」展示口径（同步预览 TAB）：**工作稿相对本次同步版本**的差异。
    # 真机缺陷（2026-09-20，项目 226）：该 TAB 之前直接展示上面那份"执行口径"，
    # 于是"本版相对上一版"的变更会在之后每次同步里反复出现——用户本体已无新改动，
    # 却一直看到第二次发布删掉的那个对象的 30 项变更。执行口径不能改（它驱动
    # data-sync `structure_change_impact` 的数据收窄判定，掺入未发布改动会误判成
    # "纯删除 → 不写数据"），所以另算一份只用于展示。
    draft_changes: dict[str, Any] = {}
    # 消费已发布版本的执行计划不包含当前草稿差异，避免展示信息改变执行checksum。
    # 草稿差异由lineage/preview工作稿读面独立提供。
    if enforce_scope_binding:
        draft_snapshot = await _draft_ontology_snapshot(
            db=db, project_id=int(project_id), ontology_id=int(candidate.ontology_id),
        )
        if draft_snapshot:
            draft_changes = build_structure_change_intents(draft_snapshot, ontology_snapshot)

    ontology_snapshot["structure_changes"] = structure_changes
    ontology_snapshot["structure_changes_baseline"] = structure_changes_baseline
    ontology_snapshot["attribute_renames"] = structure_changes.get("attribute_renamed", {})
    ontology_snapshot["object_renames"] = structure_changes.get("object_renamed", {})
    ontology_snapshot["draft_structure_changes"] = draft_changes
    ontology_snapshot["draft_changes_baseline"] = str(candidate.version or "")
    scope_levels = {'entity': ('class', 'class_name', 'entity_key'),
                    'relationship': ('relationship', 'relationship_key', 'relationship_key')}
    for issue in fixed_plan.get('scope_skips') or []:
        if not isinstance(issue, dict):
            continue
        scope_type_key = issue.get('scope_type')
        if scope_type_key in scope_levels:
            level, parameter, locator = scope_levels[scope_type_key]
            if issue.get(locator):
                identity_skips.append({'level': level, parameter: issue[locator],
                                       'code': issue.get('code'), 'message': issue.get('reason')})
        elif scope_type_key == 'mapping' and issue.get('mapping_definition_id'):
            identity_skips.append({'level': 'attribute', 'mapping_definition_id': issue['mapping_definition_id'],
                                   'code': issue.get('code'), 'message': issue.get('reason')})
    quality_policy['data_sync_skips'] = [*(quality_policy.get('data_sync_skips') or []), *identity_skips]
    release_scope = await _release_scope_with_source_change_window(
        db=db,
        project_id=project_id,
        scope_type=scope_type,
        scope_config=scope_config,
    )
    # 治理待办里被用户忽略的作用域：**候选（正式版本）路径与工作稿路径同口径**。
    # 真机缺陷（2026-09-21，映射 map_ds1378_…_task_goal）：用户忽略了「样例试跑未通过」
    # 的阻断项后，数据同步模块仍报「…不能生成发布计划」——工作稿路径（`_build_publication_plan`）
    # 读了忽略作用域，这条重建候选计划的路径漏了读，同一件事两套口径。
    ignored_waiver_tokens = list(fixed_plan.get("ignored_waiver_tokens") or [])
    # 候选快照里的质量政策是**冻结**的（含当时算出的 blocking_issues）：忽略发生在冻结之后时，
    # 必须按当前忽略作用域再过滤一遍，否则又是"待办已忽略、同步仍拦住"。
    waived_policy_issues: list[dict[str, Any]] = []
    quality_policy = _drop_waived_quality_blockers(
        quality_policy, ignored_waiver_tokens, waived_out=waived_policy_issues
    )
    try:
        # 关系取值绑定来自冻结快照，不以当前列配置覆盖旧版本。
        # 跨跳关系的可读性（2026-10-15）：链路数据面可读时 spec 不带错误的规则问题。
        from services.relation_context_capability import resolvable_relationship_rule_keys

        context_resolvable_keys = await resolvable_relationship_rule_keys(
            db,
            project_id=int(project_id),
            rules={
                str(
                    item.get("relationship_key") or item.get("edge_name") or ""
                ).strip(): item.get("relationship_rule")
                if isinstance(item.get("relationship_rule"), dict)
                else {}
                for item in (
                    ontology_snapshot.get("relationships")
                    or ontology_snapshot.get("relations")
                    or []
                )
                if isinstance(item, dict)
            },
        )
        from services.source_scan_display import enrich_source_scan_display
        scoped_source_scans = await enrich_source_scan_display(db, project_id, scoped_source_scans)
        from services.sync_source_revision_preflight import apply_managed_revision_preflight

        await apply_managed_revision_preflight(
            db, project_id=project_id, ontology=ontology_snapshot, mapping=mapping_snapshot,
            scans=scoped_source_scans, quality_policy=quality_policy, target_window=window, source_revisions=versions,
        )
        plan = build_publication_plan(
            project_id=project_id,
            release_scope=release_scope,
            ontology_snapshot=ontology_snapshot,
            mapping_snapshot=mapping_snapshot,
            source_scans=scoped_source_scans,
            quality_policy=quality_policy,
            ignored_waiver_tokens=ignored_waiver_tokens,
            context_resolvable_relationship_keys=sorted(context_resolvable_keys),
        )
        # 因忽略而豁免的问题，其**作用域**也要带进计划：消费侧据此跳过被忽略的对象/关系
        # （`entity:<key>` → 跳过该类、`relationship:<key>` → 跳过该关系），与"忽略 = 不阻断、
        # 只留痕"同口径。真机缺陷（2026-09-21 ⑮）：只带 relationship token 时，被忽略的
        # "对象缺身份规则"仍会让数据步骤硬失败（对象无法物化）。
        if waived_policy_issues:
            from services.ontology_governance_dispositions import blocker_tokens

            waived_tokens = {
                str(item).strip()
                for item in (plan.get("waived_blocker_tokens") or [])
                if str(item).strip()
            }
            for waived_issue in waived_policy_issues:
                waived_tokens.update(blocker_tokens(waived_issue))
            plan["waived_blocker_tokens"] = sorted(waived_tokens)
        # 忽略处置里"对象无法物化"的类别（如缺身份规则）：即使这些问题在候选冻结时
        # 就已经不在策略里（创建前就忽略了），也要把 `entity:<key>` 带给消费侧去跳过并留痕。
        skip_scope_tokens = set(fixed_plan.get("waived_blocker_tokens") or [])
        if skip_scope_tokens:
            plan["waived_blocker_tokens"] = sorted(set(plan.get("waived_blocker_tokens") or []) | skip_scope_tokens)
    except ValueError as exc:
        # 剩下的阻断（未忽略、或本来就是规则/契约错误）必须给出结构化阻断项：裸 ValueError
        # 会从数据同步模块的上下文接口漏出去，用户只看到一句话、拿不到可操作信息。
        message = str(exc)
        raise MappingPublishBlockedError(
            project_id=int(project_id),
            publish_namespace=publish_namespace,
            message=f"发布计划校验未通过：{message}",
            blockers=exc.preflight_blockers(candidate.id) if isinstance(exc, (RelationshipPlanError, MappingSampleEvidenceError)) else [
                {
                    "code": "publication_plan_contract_invalid",
                    "severity": "high",
                    "target_type": "ontology",
                    "target": getattr(candidate, "ontology_id", None),
                    "reason": message,
                    "sync_handling": "hard_blocked",
                    "sync_decision": "block",
                }
            ],
        ) from exc
    declared_eligibility = fixed_plan.get("target_eligibility")
    if not isinstance(declared_eligibility, dict) or not declared_eligibility:
        # 冻结计划未声明逐目标资格：读取数据同步控制面当前的目标连接/协议测试依据
        # 逐目标评估，只有“发布校验通过 + 目标测试成功”的目标才标记 ready；
        # 控制面不可用或无成功测试依据时保持 not_evaluated，由数据同步侧
        # require_target_ready 明确阻断，避免带缺陷或未评估的版本被默认允许同步。
        declared_eligibility = (
            await _resolve_target_eligibility_from_control_plane(
                project_id=int(project_id),
                release_quality_status=str(
                    candidate.release_quality_status or ""
                ).strip().lower(),
                user_consented=bool(
                    scope_config.get("user_selected_release_candidate")
                ),
            )
            or {"*": "not_evaluated"}
        )
    return apply_release_validation_binding(
        plan,
        release_content_hash=candidate_content_hash,
        validation_snapshot_id=int(snapshot.id),
        validation_snapshot_hash=snapshot_hash,
        release_quality_status=str(candidate.release_quality_status or "").strip().lower(),
        target_eligibility={
            str(key): str(value)
            for key, value in declared_eligibility.items()
        },
    )


# 会让对象**无法物化**的忽略类别：这类问题被用户忽略后，正确语义是"跳过该对象并留痕"，
# 而不是让整条数据同步失败（真机 2026-09-21 ⑮：对象 customer 缺身份规则 → run failed）。
# ⚠️ 绝不能把其它 entity 级忽略也翻成跳过：像 `unassigned_entities`（缺业务域）这种问题
# 被忽略后，对象其实**可以正常同步**，跳过它等于静默丢数据。
_UNMATERIALIZABLE_WAIVED_ISSUE_KINDS = frozenset({
    "missing_identity_rule",
    "non_deterministic_identity_rule",
    "invalid_identity_source_key_mappings",
    "identity_source_schema_not_found",
    "identity_source_schema_ambiguous",
    "identity_source_schema_unavailable",
    "identity_source_field_not_found",
    "identity_expression_field_not_found",
    "identity_source_data_unavailable",
    "empty_materialized_identity",
    "conflicting_materialized_identity",
    "constant_materialized_identity",
    "identity_field_mapping_out_of_sync",
    # 治理待办里身份类问题的聚合项 kind
    "entity_identity_source_issues",
})


async def _load_waived_skip_scope_tokens(db, *, project_id: int) -> set[str]:
    """从忽略处置记录里取出"必须跳过"的实体作用域（`entity:<对象key>`）。

    只认 `_UNMATERIALIZABLE_WAIVED_ISSUE_KINDS` 这些"对象没法物化"的类别：
    它们被忽略后，计划里带上 `entity:<key>`，消费侧据此跳过该对象并留痕。
    """

    from services.ontology_governance_dispositions import load_dispositions

    tokens: set[str] = set()
    try:
        dispositions = await load_dispositions(db, project_id=int(project_id))
    except Exception:  # noqa: BLE001 - 读不到按"没有豁免"处理，保持原有阻断行为
        return tokens
    for item in (dispositions or {}).values():
        if not isinstance(item, dict):
            continue
        kind = str(item.get("issue_kind") or "").strip()
        if kind not in _UNMATERIALIZABLE_WAIVED_ISSUE_KINDS:
            continue
        for token in item.get("waiver_tokens") or []:
            text = str(token or "").strip()
            if text.startswith("entity:"):
                tokens.add(text)
    return tokens


async def _load_ignored_waiver_tokens_for_plan(db, *, project_id: int) -> set[str]:
    """读项目上的治理待办忽略作用域（发布/同步计划的豁免依据）。

    读不到就按「没有忽略」处理（保守：该阻断的继续阻断），一次配置读取失败绝不能把
    发布或同步静默放行。
    """

    from services.ontology_governance_dispositions import load_ignored_waiver_tokens

    try:
        return set(await load_ignored_waiver_tokens(db, project_id=int(project_id)))
    except Exception as exc:  # noqa: BLE001 - 豁免是可选增强
        logger.warning(
            "读取治理待办忽略作用域失败，按未忽略处理：project=%s: %s",
            project_id,
            str(exc)[:200],
        )
        return set()


def _drop_waived_quality_blockers(
    quality_policy: dict[str, Any],
    ignored_waiver_tokens: Any,
    *,
    waived_out: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """按**当前**忽略作用域过滤冻结的质量政策（候选/正式版本路径）。

    候选快照里的 `quality_policy` 是发布时算出来的：用户在冻结之后才忽略某个问题（样例试跑未通过、源字段覆盖缺口、身份/关系问题…）时，这里必须把命中的阻断项降级为提示，
    否则治理待办已经放过、数据同步又被同一件事拦住（2026-09-21 口径归一化）。
    """

    from services.ontology_governance_dispositions import partition_by_waiver

    policy = dict(quality_policy or {})
    completion = dict(policy.get("ontology_completion") or {})
    waived_issues: list[dict[str, Any]] = []
    for key in ("blocking_issues",):
        items = [item for item in (completion.get(key) or []) if isinstance(item, dict)]
        if not items:
            continue
        blocking, waived = partition_by_waiver(items, ignored_waiver_tokens)
        completion[key] = blocking
        waived_issues.extend(item for item in waived if isinstance(item, dict))
    top_items = [item for item in (policy.get("blocking_issues") or []) if isinstance(item, dict)]
    if top_items:
        blocking, waived = partition_by_waiver(top_items, ignored_waiver_tokens)
        policy["blocking_issues"] = blocking
        waived_issues.extend(item for item in waived if isinstance(item, dict))
    if not waived_issues:
        return policy
    if waived_out is not None:
        # 调用方据此把**实体级/关系级作用域**也带进计划（`waived_blocker_tokens`），
        # 让消费侧能"跳过被忽略的对象/关系"而不是让整条同步失败（2026-09-21 ⑮）。
        waived_out.extend(waived_issues)
    warnings = [
        item
        for item in (
            list(completion.get("warnings") or []) + list(policy.get("warnings") or [])
        )
        if isinstance(item, dict)
    ]
    warnings.extend(
        {
            **issue,
            "severity": "warning",
            "waived_by_governance_ignore": True,
            "message": (
                f"{str(issue.get('message') or '').strip()}"
                "（该问题已在治理待办里被你忽略，只提示、不再阻断同步。）"
            ),
        }
        for issue in waived_issues
    )
    completion["warnings"] = warnings
    policy["warnings"] = warnings
    completion["sync_stage_ready"] = not completion.get("blocking_issues")
    policy["ontology_completion"] = completion
    if policy.get("release_readiness") == "blocked" and not completion.get("blocking_issues"):
        policy["release_readiness"] = "ready"
    return policy


def _normalize_completion_for_plan(
    quality_policy: dict[str, Any],
    *,
    validation_findings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把 quality_policy.ontology_completion 归一化为同步分层口径（P2-9 共享实现）。

    blocking_issues 只保留同步子集（split_completion_blocking_for_sync），
    本体发布阶段项进入 publish_stage_issues + warnings；release_readiness 只由
    同步子集驱动，避免数据同步预检被“建模报告/问题验证/孤立对象”等非同步问题拦住。
    """
    policy = dict(quality_policy or {})
    from services.tools.adapters.ontology import split_completion_blocking_for_sync
    completion = dict(policy.get("ontology_completion") or {})
    if not completion:
        legacy_blocking = list(policy.get("blocking_issues") or [])
        if legacy_blocking:
            evidence = {}
            for finding in validation_findings or []:
                if not isinstance(finding, dict):
                    continue
                actual = finding.get("actual_result")
                candidates = [
                    finding.get("code"), finding.get("check_key"),
                    actual.get("code") if isinstance(actual, dict) else None,
                    ((actual.get("details") or {}).get("code")
                     if isinstance(actual, dict) and isinstance(actual.get("details"), dict)
                     else None),
                ]
                for code in candidates:
                    code = str(code or "").strip()
                    if code:
                        evidence[code] = finding
            projected = []
            publish_only = []
            for issue in legacy_blocking:
                code = str(issue.get("code") or "").strip() if isinstance(issue, dict) else ""
                finding = evidence.get(code)
                if finding is not None and finding.get("blocks_data_sync") is False:
                    publish_only.append(issue)
                else:
                    projected.append(issue)
            completion = {
                "blocking_issues": projected,
                "publish_stage_issues": publish_only,
            }
        else:
            return policy
    completion.setdefault("blocking_issues", [])
    sync_blocking, publish_blocking = split_completion_blocking_for_sync(
        list(completion.get("blocking_issues") or [])
    )
    publish_blocking = [
        *list(completion.get("publish_stage_issues") or []),
        *publish_blocking,
    ]
    completion["blocking_issues"] = sync_blocking
    completion["publish_stage_issues"] = publish_blocking
    completion["sync_stage_ready"] = not sync_blocking
    completion.setdefault("warnings", [])
    if publish_blocking:
        warnings = list(completion.get("warnings") or [])
        known_warning_keys = {
            (
                str(item.get("code") or "").strip(),
                str(item.get("target_type") or "").strip(),
                str(item.get("target_object") or "").strip(),
                str(item.get("target_field") or "").strip(),
            )
            for item in warnings
            if isinstance(item, dict)
        }
        for issue in publish_blocking:
            warning = {**issue, "severity": "warning", "stage": "ontology_publish"}
            warning_key = (
                str(warning.get("code") or "").strip(),
                str(warning.get("target_type") or "").strip(),
                str(warning.get("target_object") or "").strip(),
                str(warning.get("target_field") or "").strip(),
            )
            if warning_key not in known_warning_keys:
                warnings.append(warning)
                known_warning_keys.add(warning_key)
        completion["warnings"] = warnings
    policy["ontology_completion"] = completion
    policy["blocking_issues"] = sync_blocking
    policy["warnings"] = list(completion.get("warnings") or [])
    if publish_blocking:
        policy["publish_stage_issues"] = publish_blocking
    if policy.get("release_readiness") == "blocked" and not sync_blocking:
        policy["release_readiness"] = "ready"
    return policy


async def _build_publication_quality_policy(
    *,
    db,
    project_id: int,
    ontology: OntologyModel | None,
    base_policy: dict[str, Any],
) -> dict[str, Any]:
    policy = dict(base_policy or {})
    if ontology is None:
        return policy

    try:
        # P0-1：同步计划构建走只读轻量预检（只算同步子集，不跑完整完成校验，
        # 不触发知识引用对齐等写入），避免“预检=重计算+副作用”。
        from services.tools.adapters.ontology import build_ontology_sync_preflight

        result = await build_ontology_sync_preflight(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology.id),
        )
        status, success = "completed", True
    except Exception as exc:
        logger.exception(
            "failed to validate ontology sync preflight for publication plan project=%s ontology=%s",
            project_id,
            getattr(ontology, "id", None),
        )
        result = {
            "passed": False,
            "validation_scope": "sync",
            "blocking_issues": [
                {
                    "code": "ontology_completion_validation_failed",
                    "severity": "error",
                    "message": f"发布前本体完成校验执行失败：{exc}",
                    "target_type": "ontology",
                    "target": getattr(ontology, "id", None),
                }
            ],
            "warnings": [],
            "metrics": {},
            "next_required_actions": ["修复本体完成校验异常后重新发起同步或导出。"],
        }
        status = "failed"
        success = False

    completion = {
        "passed": bool(result.get("passed")) if isinstance(result, dict) else False,
        "status": status,
        "success": bool(success),
        "validation_scope": (
            str(result.get("validation_scope") or "sync")
            if isinstance(result, dict)
            else "sync"
        ),
        "blocking_issues": list(result.get("blocking_issues") or [])
        if isinstance(result, dict)
        else [],
        "warnings": list(result.get("warnings") or []) if isinstance(result, dict) else [],
        "metrics": dict(result.get("metrics") or {}) if isinstance(result, dict) else {},
        "next_required_actions": list(result.get("next_required_actions") or [])
        if isinstance(result, dict)
        else [],
    }
    policy["ontology_completion"] = completion
    # 归一化：只保留同步子集为硬阻断，本体发布阶段项转提示（P2-9 共享实现）
    policy = _normalize_completion_for_plan(policy)
    sync_blocking = list(
        policy.get("ontology_completion", {}).get("blocking_issues") or []
    )
    if sync_blocking:
        policy["release_readiness"] = "blocked"
    elif not str(policy.get("release_readiness") or "").strip():
        policy["release_readiness"] = "ready"
    return policy
async def _latest_ontology(*, project_id: int, db) -> OntologyModel | None:
    from services.active_ontology import resolve_active_ontology
    return await resolve_active_ontology(db, project_id)


async def _resolve_publish_namespace(*, project_id: int, db, scope_config: dict[str, Any]) -> str | None:
    namespace = str((scope_config or {}).get("namespace") or "").strip()
    if namespace:
        return namespace
    ontology = await _latest_ontology(project_id=project_id, db=db)
    return str(ontology.namespace).strip() if ontology and ontology.namespace else None


async def _draft_ontology_snapshot(
    *,
    db,
    project_id: int,
    ontology_id: int,
) -> dict[str, Any]:
    """只读导出「工作稿」快照，供同步预览的「本体变更」展示口径使用。

    与冻结候选快照走同一套归一化（``_normalize_ontology_class`` / ``_normalize_ontology_relationship``），
    否则两侧形状差异会被 diff 读成结构变更。读不到时返回空字典，调用方保持"无对比"。
    """

    try:
        snapshot = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
            project_id=int(project_id),
            ontology_id=int(ontology_id),
        )
    except Exception:  # noqa: BLE001 - 展示层拿不到工作稿不应阻断发布计划
        return {}
    if not isinstance(snapshot, dict) or not snapshot:
        return {}
    normalized = dict(snapshot)
    classes = [item for item in (normalized.get("classes") or []) if isinstance(item, dict)]
    if classes:
        normalized["classes"] = [_normalize_ontology_class(item) for item in classes]
    relationships = [
        item
        for item in (normalized.get("relationships") or normalized.get("relations") or [])
        if isinstance(item, dict)
    ]
    if relationships:
        normalized["relationships"] = [
            _normalize_ontology_relationship(item) for item in relationships
        ]
    return normalized


async def _build_ontology_snapshot(
    *,
    project_id: int,
    db,
    ontology: OntologyModel | None,
    publish_namespace: str | None,
) -> dict[str, Any]:
    if ontology is None:
        return {
            "ontology_id": None,
            "ontology_version": None,
            "version": None,
            "ontology_status": None,
            "ontology_version_id": None,
            "namespace": publish_namespace,
            "publish_namespace": publish_namespace,
            "classes": [],
            "relationships": [],
            "class_count": 0,
            "relationship_count": 0,
            "knowledge_summary": {},
        }
    model_json = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
        project_id=project_id,
        ontology_id=ontology.id,
    )
    metadata = dict(model_json.get("metadata") or {})
    release_package = metadata.get("release_package") or {}
    classes = [_normalize_ontology_class(item) for item in (model_json.get("classes") or []) if isinstance(item, dict)]
    relationships = [
        _normalize_ontology_relationship(item)
        for item in (model_json.get("relationships") or model_json.get("relations") or [])
        if isinstance(item, dict)
    ]
    revision = await ensure_revision_for_snapshot(
        db,
        project_id=project_id,
        ontology_id=ontology.id,
        snapshot=model_json,
    )
    return {
        "ontology_id": ontology.id,
        "ontology_version": ontology.version,
        "version": ontology.version,
        "ontology_status": ontology.status,
        "ontology_version_id": ontology.version,
        "namespace": ontology.namespace,
        "publish_namespace": publish_namespace,
        "release_package_ref": {
            "contract_name": release_package.get("contract_name"),
            "contract_version": release_package.get("contract_version"),
            "package_uri": release_package.get("package_uri"),
            "artifacts": release_package.get("artifacts") or [],
        },
        "formal_outputs": metadata.get("formal_outputs") or {},
        "classes": classes,
        "relationships": relationships,
        "class_count": len(classes),
        "relationship_count": len(relationships),
        "knowledge_summary": {
            "described_class_count": len([item for item in classes if item.get("description")]),
            "described_attribute_count": sum(
                1 for item in classes for attr in (item.get("attributes") or []) if attr.get("description")
            ),
            "described_relationship_count": len([item for item in relationships if item.get("description")]),
        },
        "semantic_revision_id": revision.id if revision else None,
        "semantic_revision_no": revision.revision_no if revision else None,
        "semantic_revision_hash": revision.content_hash if revision else None,
        "mapping_bundle_id": None,
        "mapping_bundle_no": None,
        "mapping_bundle_hash": None,
    }


def _normalize_ontology_class(item: dict[str, Any]) -> dict[str, Any]:
    payload = dict(item or {})
    payload["class_name"] = payload.get("class_name") or payload.get("name") or payload.get("name_en") or ""
    payload["class_alias"] = (
        payload.get("class_alias")
        or payload.get("label")
        or payload.get("alias")
        or payload.get("name_zh")
        or payload.get("class_name")
    )
    attributes = []
    for item in (
        payload.get("attributes")
        or payload.get("properties")
        or payload.get("attrs")
        or []
    ):
        if not isinstance(item, dict):
            continue
        attribute = dict(item)
        # L0/L2 契约：属性物理字段名的唯一来源是技术键 attr_key（合法键原样
        # 保留，样式归一化属于 M3 目标投影）；name_en 仅在无任何技术键时作为
        # 确定性遗留回退，绝不优先于 attr_key。
        field_name = publication_attribute_field_name(attribute)
        if not field_name:
            raise ValueError(
                f"本体对象 {payload['class_name']} 包含缺少技术字段名的属性"
            )
        attribute["field_name"] = field_name
        attributes.append(attribute)
    payload["attributes"] = attributes
    payload.pop("properties", None)
    payload.pop("attrs", None)
    return payload


def _normalize_ontology_relationship(item: dict[str, Any]) -> dict[str, Any]:
    payload = dict(item or {})
    raw_edge_name = (
        payload.get("edge_name")
        or payload.get("relation_name")
        or payload.get("name")
        or payload.get("predicate")
        or payload.get("relation_type")
        or ""
    )
    # edge_name 是发布计划的英文**技术名**（`^[A-Za-z_][A-Za-z0-9_]*$`），但历史
    # 冻结候选快照可能直接存了带空格的业务谓词（如 1:1 直映声明的 "chaired by"）。
    # export_snapshot 已对 live 路径做折回，这里对 frozen 路径同口径折回空格/连字符，
    # 否则执行态回读旧冻结快照会被 `_validate_relationship_edge_names` 拒绝成 500。
    payload["edge_name"] = re.sub(
        r"[\s\-]+", "_", str(raw_edge_name or "").strip()
    ).strip("_")
    payload["edge_alias"] = (
        payload.get("edge_alias")
        or payload.get("relation_alias")
        or payload.get("showName")
        or payload.get("display_name")
        or payload.get("label")
        or payload.get("edge_name")
    )
    if payload.get("source_object") and not payload.get("from_class"):
        payload["from_class"] = payload.get("source_object")
    if payload.get("target_object") and not payload.get("to_class"):
        payload["to_class"] = payload.get("target_object")
    payload["relationship_rule"] = _normalize_relationship_rule(
        payload.get("relationship_rule")
        if isinstance(payload.get("relationship_rule"), dict)
        else payload.get("rule")
    )
    return payload


def _normalize_relationship_rule(value: Any) -> dict[str, Any]:
    """Make persisted relationship joins executable without inventing fields.

    Older ontology writes may keep a structured ``field_eq`` join with only
    ``from_field``/``to_field``.  The endpoint identity expressions are the
    authoritative source for the two physical tables, so qualify only the
    missing table names from those expressions.  Existing table-qualified
    joins are preserved verbatim.
    """

    rule = dict(value) if isinstance(value, dict) else {}
    join_condition = rule.get("join_condition")
    if not isinstance(join_condition, (dict, list)):
        return rule

    def expression_table(expression: Any) -> str:
        match = re.search(r"\{([^{}]+)\}", str(expression or ""))
        if not match:
            return ""
        token = match.group(1).strip()
        return token.split(".", 1)[0].strip() if "." in token else ""

    from_table = expression_table(rule.get("from_id_expression"))
    to_table = expression_table(rule.get("to_id_expression"))

    def qualify(item: Any) -> Any:
        if not isinstance(item, dict):
            return item
        normalized = dict(item)
        operator = str(normalized.get("operator") or normalized.get("type") or "field_eq").strip().lower()
        if operator not in {"field_eq", "eq", "equals"}:
            return normalized
        if not str(normalized.get("from_table") or normalized.get("left_table") or "").strip() and from_table:
            normalized["from_table"] = from_table
        if not str(normalized.get("to_table") or normalized.get("right_table") or "").strip() and to_table:
            normalized["to_table"] = to_table
        return normalized

    rule["join_condition"] = (
        [qualify(item) for item in join_condition]
        if isinstance(join_condition, list)
        else qualify(join_condition)
    )
    return rule
