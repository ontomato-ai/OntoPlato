"""Scope-filtered evidence and write guards for ontology modeling."""

from __future__ import annotations

import asyncio
import copy
import difflib
import logging
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from services.ontology_modeling_scope import (
    ModelingScopeError,
    OntologyModelingScopeService,
    ResolvedProjectScope,
)

logger = logging.getLogger(__name__)

# 文档/文件/分片/知识库证据类引用：它们是文档证据，不是数据库来源契约。
# 用户 2026-11-02：这些引用混进数据源范围校验时，文档概念对象会被误判成
# "来源无法唯一定位"而写不进本体 —— `collect_source_refs` 必须整棵子树跳过。
DOCUMENT_EVIDENCE_SOURCE_TYPES = frozenset(
    {"document", "document_source", "knowledge_document", "file", "document_chunk", "knowledge_source"}
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _column_name(column: Mapping[str, Any]) -> str:
    source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
    return _text(
        column.get("name")
        or column.get("field_name")
        or column.get("column_name")
        or source_ref.get("original_name")
    )


def _foreign_key_fields(foreign_key: Mapping[str, Any]) -> set[str]:
    values: list[Any] = []
    for key in (
        "column",
        "column_name",
        "source_column",
        "source_field",
        "from_column",
        "local_column",
        "columns",
        "source_columns",
    ):
        value = foreign_key.get(key)
        values.extend(value if isinstance(value, list) else [value])
    return {_text(value) for value in values if _text(value)}


def _foreign_key_target(foreign_key: Mapping[str, Any]) -> tuple[str, set[str]]:
    table_name = _text(
        foreign_key.get("referenced_table")
        or foreign_key.get("target_table")
        or foreign_key.get("to_table")
        or foreign_key.get("foreign_table")
    )
    values: list[Any] = []
    for key in (
        "referenced_column",
        "referenced_columns",
        "target_column",
        "target_columns",
        "to_column",
        "to_columns",
    ):
        value = foreign_key.get(key)
        values.extend(value if isinstance(value, list) else [value])
    return table_name, {_text(value) for value in values if _text(value)}


def _allowed_fields_by_table(
    scope: ResolvedProjectScope,
    *,
    datasource_id: int,
) -> tuple[dict[str, set[str]], int]:
    allowed: dict[str, set[str]] = {}
    excluded_count = 0
    for item in scope.inventory:
        if item.target_type != "field" or item.datasource_id != int(datasource_id):
            continue
        effective = scope.by_resource_key[item.resource_key]
        table_aliases = {
            _text(item.table_name),
            _text(item.table_ref),
        } - {""}
        if effective.effective_state == "exclude":
            excluded_count += 1
            continue
        for table_alias in table_aliases:
            allowed.setdefault(table_alias, set()).add(_text(item.field_name))
    return allowed, excluded_count


def _included_table_and_field_counts(
    scope: ResolvedProjectScope,
    *,
    datasource_id: int,
) -> tuple[int, int]:
    """按权威资源键去重统计纳入的表与字段数。

    字段项同时携带 table_name 与 table_ref 两个别名，`_allowed_fields_by_table`
    会为两个别名各建一个键（用于按物理名/展示名都能查字段）。若直接
    `len(allowed)` 统计表数，当物理表名 != 展示名（table_ref）时会翻倍，
    字段数也会因同一字段挂到两个别名键下而翻倍（48 vs 24 表计数翻倍问题）。
    这里改用表的 parent_key（表资源键，每张表唯一）与字段 resource_key 去重。
    """
    included_tables: set[str] = set()
    included_fields: set[str] = set()
    for item in scope.inventory:
        if item.target_type != "field" or item.datasource_id != int(datasource_id):
            continue
        effective = scope.by_resource_key[item.resource_key]
        if effective.effective_state == "exclude":
            continue
        table_identity = _text(item.parent_key) or _text(item.table_name) or _text(item.table_ref)
        if table_identity:
            included_tables.add(table_identity)
        included_fields.add(item.resource_key)
    return len(included_tables), len(included_fields)


def allowed_modeling_fields(
    scope: ResolvedProjectScope,
    *,
    datasource_id: int,
    table_name: str,
) -> set[str]:
    allowed, _excluded_count = _allowed_fields_by_table(scope, datasource_id=datasource_id)
    return set(allowed.get(_text(table_name), set()))


def filter_modeling_evidence_payload(
    payload: Mapping[str, Any],
    scope: ResolvedProjectScope,
    *,
    datasource_id: int,
) -> dict[str, Any]:
    """Remove excluded tables, fields and values from one datasource payload."""

    result = copy.deepcopy(dict(payload))
    allowed, excluded_count = _allowed_fields_by_table(scope, datasource_id=datasource_id)
    datasource_item = next(
        (
            item
            for item in scope.inventory
            if item.target_type == "datasource" and item.datasource_id == int(datasource_id)
        ),
        None,
    )
    datasource_excluded = bool(
        datasource_item
        and scope.by_resource_key[datasource_item.resource_key].effective_state == "exclude"
        and scope.by_resource_key[datasource_item.resource_key].descendant_state != "mixed"
    )
    if datasource_excluded:
        result.pop("document_evidence", None)

    filtered_schemas = []
    for schema in result.get("schemas") or []:
        if not isinstance(schema, dict):
            continue
        table_name = _text(schema.get("table_name") or schema.get("table_ref") or schema.get("name"))
        table_fields = allowed.get(table_name)
        if not table_fields:
            continue
        next_schema = dict(schema)
        has_column_details = isinstance(schema.get("columns"), list)
        has_fields_directory = isinstance(schema.get("fields"), list)
        if has_column_details:
            next_schema["columns"] = [
                column
                for column in schema.get("columns") or []
                if isinstance(column, dict) and _column_name(column) in table_fields
            ]
        elif has_fields_directory:
            # detail=fields 的字段名目录同样要剔除范围排除字段
            next_schema["fields"] = [
                entry
                for entry in schema.get("fields") or []
                if isinstance(entry, dict) and _column_name(entry) in table_fields
            ]
            next_schema["field_count"] = len(next_schema["fields"])
        else:
            original_field_count = max(int(schema.get("field_count") or 0), len(table_fields))
            next_schema["field_count"] = len(table_fields)
            next_schema["excluded_field_count"] = max(
                original_field_count - len(table_fields),
                0,
            )
        filtered_foreign_keys = [
            foreign_key
            for foreign_key in schema.get("foreign_keys") or []
            if isinstance(foreign_key, dict)
            and (
                not _foreign_key_fields(foreign_key)
                or _foreign_key_fields(foreign_key) <= table_fields
            )
            and (
                not _foreign_key_target(foreign_key)[0]
                or (
                    bool(allowed.get(_foreign_key_target(foreign_key)[0]))
                    and (
                        not _foreign_key_target(foreign_key)[1]
                        or _foreign_key_target(foreign_key)[1]
                        <= allowed.get(_foreign_key_target(foreign_key)[0], set())
                    )
                )
            )
        ]
        if has_column_details:
            next_schema["foreign_keys"] = filtered_foreign_keys
        elif isinstance(schema.get("foreign_keys"), list):
            next_schema["foreign_key_count"] = len(filtered_foreign_keys)
            if filtered_foreign_keys:
                next_schema["foreign_keys"] = filtered_foreign_keys
            else:
                next_schema.pop("foreign_keys", None)
        else:
            next_schema.pop("foreign_key_count", None)
            next_schema.pop("foreign_keys", None)
        if has_column_details and not next_schema["columns"]:
            continue
        if has_column_details or next_schema.get("field_count"):
            filtered_schemas.append(next_schema)
    result["schemas"] = filtered_schemas
    for unsafe_relationship_key in (
        "relationship_evidence",
        "schema_relationships",
        "shared_fields",
    ):
        result.pop(unsafe_relationship_key, None)

    for samples_key in ("source_samples", "samples"):
        raw_samples = result.get(samples_key)
        if not isinstance(raw_samples, list):
            continue
        if samples_key == "samples" and all(isinstance(row, dict) and "rows" not in row for row in raw_samples):
            primary_table = _text(result.get("table_name") or result.get("table_ref"))
            primary_fields = allowed.get(primary_table, set())
            result["samples"] = [
                {key: value for key, value in row.items() if key in primary_fields}
                for row in raw_samples
                if isinstance(row, dict)
            ] if primary_fields else []
            continue
        filtered_samples = []
        for sample in raw_samples:
            if not isinstance(sample, dict):
                continue
            table_name = _text(sample.get("table_name") or sample.get("table_ref"))
            table_fields = allowed.get(table_name)
            if not table_fields:
                continue
            next_sample = dict(sample)
            rows = sample.get("rows")
            if isinstance(rows, list):
                next_sample["rows"] = [
                    {key: value for key, value in row.items() if key in table_fields}
                    for row in rows
                    if isinstance(row, dict)
                ]
            next_sample["columns"] = [
                column for column in sample.get("columns") or [] if _text(column) in table_fields
            ]
            filtered_samples.append(next_sample)
        result[samples_key] = filtered_samples

    raw_samples_by_table = result.get("samples_by_table")
    if isinstance(raw_samples_by_table, dict):
        result["samples_by_table"] = {
            table_name: [
                {key: value for key, value in row.items() if key in table_fields}
                for row in rows
                if isinstance(row, dict)
            ]
            for table_name, rows in raw_samples_by_table.items()
            if (table_fields := allowed.get(_text(table_name)))
            and isinstance(rows, list)
        }
    raw_columns_by_table = result.get("columns_by_table")
    if isinstance(raw_columns_by_table, dict):
        result["columns_by_table"] = {
            table_name: [column for column in columns if _text(column) in table_fields]
            for table_name, columns in raw_columns_by_table.items()
            if (table_fields := allowed.get(_text(table_name)))
            and isinstance(columns, list)
        }
    if isinstance(result.get("columns"), list):
        primary_table = _text(result.get("table_name") or result.get("table_ref"))
        primary_fields = allowed.get(primary_table, set())
        result["columns"] = [
            column for column in result["columns"] if _text(column) in primary_fields
        ]

    # scope_hash 是本轮结构化来源快照的契约标识：后续所有来源可归因写入
    # （对象/属性/关系/字段映射/写入前依据分析）都要原样携带它。必须放在结果最前面，
    # 而不是大 schema/samples 之后——否则超大结果被 offload/截断时 scope_hash 会被
    # 截掉，Agent 只能反复读文件末尾或 grep 找回，陷入空转（见 conv_cabad1a80b6c）。
    included_table_count, included_field_count = _included_table_and_field_counts(
        scope, datasource_id=datasource_id
    )
    scope_summary = {
        "included_table_count": included_table_count,
        "included_field_count": included_field_count,
        "excluded_field_count": excluded_count,
        "datasource_excluded": datasource_excluded,
    }
    scope_fields = {
        "scope_revision": scope.revision,
        "scope_hash": scope.scope_hash,
        "scope_summary": scope_summary,
        "modeling_scope_applied": True,
        # summary 是 ToolResult 的短摘要，网关会把 payload.summary 直接展示给模型，
        # 无论大结果是否被 offload/压缩都可见：让 Agent 一眼拿到 scope_hash 与范围口径。
        "summary": (
            f"已读取建模来源依据：范围版本 {scope.revision}，"
            f"纳入 {scope_summary['included_table_count']} 张表 / "
            f"{scope_summary['included_field_count']} 个字段，"
            f"排除 {scope_summary['excluded_field_count']} 个字段；"
            f"scope_hash={scope.scope_hash}"
        ),
    }
    return {**scope_fields, **result}


async def apply_modeling_scope_projection_if_needed(
    db: AsyncSession,
    *,
    payload: Mapping[str, Any],
    result: Mapping[str, Any],
    datasource_id: int,
) -> dict[str, Any]:
    """Project read tools when the caller asks for modeling-scope filtering.

    触发条件（满足其一即投影）：
    - payload.scope_filter == "included"（显式要求范围过滤，如 fetch_schemas 的
      scope_filter=included，替代原 get_ontology_modeling_source_evidence 工具）；
    - payload.module == "ontology_modeling"（建模流程里对旧读工具的兼容投影）。
    """
    explicit_scope_filter = (
        _text(payload.get("scope_filter")).casefold() == "included"
    )
    if not explicit_scope_filter and _text(payload.get("module")).casefold() != "ontology_modeling":
        return dict(result)
    project_id = int(payload.get("project_id") or 0)
    if not project_id:
        return dict(result)
    scope = await OntologyModelingScopeService(db).resolve_project(project_id)
    return filter_modeling_evidence_payload(
        result,
        scope,
        datasource_id=int(datasource_id),
    )


def collect_source_refs(value: Any) -> list[dict[str, Any]]:
    """Extract canonical source references from nested ontology tool payloads.

    文档/文件/分片/知识库证据引用（``DOCUMENT_EVIDENCE_SOURCE_TYPES``）是文档证据，
    没有物理表/列可定位：整棵子树跳过，不参与数据源范围校验（否则文档概念对象会被
    误判为"来源无法唯一定位"而写不进本体，用户 2026-11-02）。
    """

    refs: list[dict[str, Any]] = []

    def visit(item: Any, inherited_datasource_id: Any = None) -> None:
        if isinstance(item, list):
            for child in item:
                visit(child, inherited_datasource_id)
            return
        if not isinstance(item, dict):
            return
        # 文档/文件/分片/知识库证据引用不是数据库来源契约：整棵子树跳过
        if _text(item.get("source_type")).casefold() in DOCUMENT_EVIDENCE_SOURCE_TYPES:
            return
        datasource_id = item.get("datasource_id") or item.get("datasourceId") or inherited_datasource_id
        explicit_source_table = item.get("source_table")
        explicit_source_field = item.get("source_field")
        table_name = item.get("table_name") or item.get("tableName") or explicit_source_table
        field_name = (
            item.get("field_name")
            or item.get("fieldName")
            or explicit_source_field
            or item.get("column_name")
        )
        if datasource_id and table_name and field_name:
            refs.append(
                {
                    "datasource_id": int(datasource_id),
                    "table_name": _text(table_name),
                    "field_name": _text(field_name),
                }
            )
        elif datasource_id and table_name:
            refs.append(
                {
                    "datasource_id": int(datasource_id),
                    "table_name": _text(table_name),
                }
            )
        elif datasource_id:
            refs.append({"datasource_id": int(datasource_id)})
        elif explicit_source_table and explicit_source_field:
            refs.append(
                {
                    "table_name": _text(explicit_source_table),
                    "field_name": _text(explicit_source_field),
                }
            )
        identity_rule = item.get("identity_rule")
        if isinstance(identity_rule, dict):
            identity_datasource_id = identity_rule.get("datasource_id") or datasource_id
            identity_table = identity_rule.get("primary_source_table") or table_name
            for identity_field in identity_rule.get("source_key_fields") or []:
                if identity_datasource_id and identity_table and _text(identity_field):
                    refs.append(
                        {
                            "datasource_id": int(identity_datasource_id),
                            "table_name": _text(identity_table),
                            "field_name": _text(identity_field),
                        }
                    )
            for mapping in identity_rule.get("source_key_mappings") or []:
                if not isinstance(mapping, dict):
                    continue
                mapping_datasource_id = mapping.get("datasource_id") or identity_datasource_id
                mapping_table = mapping.get("table_name")
                for identity_field in mapping.get("source_key_fields") or []:
                    if mapping_datasource_id and mapping_table and _text(identity_field):
                        refs.append(
                            {
                                "datasource_id": int(mapping_datasource_id),
                                "table_name": _text(mapping_table),
                                "field_name": _text(identity_field),
                            }
                        )
        relationship_mapping = item.get("relationship_mapping")
        if isinstance(relationship_mapping, dict) and relationship_mapping.get("kind") == "junction":
            bridge_id = relationship_mapping.get("datasource_id")
            bridge_table = relationship_mapping.get("table_ref") or relationship_mapping.get("table_name")
            for side in ("source", "target"):
                for condition in relationship_mapping.get(side + "_conditions") or []:
                    if isinstance(condition, dict) and bridge_id and bridge_table and condition.get("relationship_field"):
                        refs.append({"datasource_id": int(bridge_id), "table_name": _text(bridge_table),
                                     "field_name": _text(condition["relationship_field"])})
        relationship_rule = item.get("relationship_rule")
        if isinstance(relationship_rule, dict):
            driver = relationship_rule.get("materialization_driver")
            driver = driver if isinstance(driver, dict) else {}
            from services.relationship_source_roles import relationship_table_sources

            driver_table = driver.get("table")
            binding = relationship_table_sources(relationship_rule).get(_text(driver_table), {})
            driver_datasource_id = driver.get("datasource_id") or binding.get("datasource_id") or datasource_id
            driver_table = binding.get("table_name") or driver_table
            if driver_datasource_id and driver_table:
                refs.append(
                    {
                        "datasource_id": int(driver_datasource_id),
                        "table_name": _text(driver_table),
                    }
                )
        for child in item.values():
            if child is not item and isinstance(child, (dict, list)):
                visit(child, datasource_id)

    visit(value)
    unique = {
        (
            item.get("datasource_id"),
            item.get("table_name"),
            item.get("field_name"),
        ): item
        for item in refs
    }
    return list(unique.values())


class OntologyModelingScopeGuard:
    """Reject stale runs and source references outside the current scope."""

    def __init__(
        self,
        db: AsyncSession | None,
        *,
        scope_service: OntologyModelingScopeService | Any | None = None,
    ):
        self.db = db
        self.scope_service = scope_service or OntologyModelingScopeService(db)

    async def validate_refs(
        self,
        *,
        project_id: int,
        refs: Sequence[Mapping[str, Any]],
        expected_scope_hash: str | None = None,
        read_only: bool = False,
    ) -> ResolvedProjectScope:
        # 2026-10-23（用户拍板）：**范围版本不再由调用方（Harness Agent）搬运。**
        # 旧口径是「哈希缺失 / 与当前不一致 ⇒ 拒绝写入」，于是用户只要改过一次建模范围
        # （revision 100→103），所有写入都会被一张旧档案长期挡住，Agent 必须重新读依据、
        # 再存一次档案才能继续——这就是「建模依据档案总是挡路」的来源。
        # 现在这里只解析**当前**范围并逐条校验 ref 是否在范围内（真正的安全边界）；
        # expected_scope_hash 保留为可选诊断入参：不一致只记日志，不阻断写入。
        requested_scope_hash = _text(expected_scope_hash)
        if not read_only:
            await self.scope_service.get_state(int(project_id), for_update=True)
        scope = await self.scope_service.resolve_project(int(project_id))
        if requested_scope_hash and requested_scope_hash != scope.scope_hash:
            logger.info(
                "modeling scope hash mismatch ignored: project=%s requested=%s current=%s revision=%s",
                project_id,
                requested_scope_hash,
                scope.scope_hash,
                scope.revision,
            )
        excluded = []
        unresolved = []
        datasource_items = [item for item in scope.inventory if item.target_type == "datasource"]
        table_items = [item for item in scope.inventory if item.target_type == "table"]
        field_items = [item for item in scope.inventory if item.target_type == "field"]
        for ref in refs:
            try:
                datasource_id = int(ref.get("datasource_id") or 0)
            except (TypeError, ValueError):
                datasource_id = 0
            table_name = _text(ref.get("table_name"))
            field_name = _text(ref.get("field_name"))
            if field_name:
                matches = [
                    item
                    for item in field_items
                    if (not datasource_id or item.datasource_id == datasource_id)
                    and table_name in {_text(item.table_name), _text(item.table_ref)}
                    and field_name == _text(item.field_name)
                ]
            elif table_name:
                matches = [
                    item
                    for item in table_items
                    if (not datasource_id or item.datasource_id == datasource_id)
                    and table_name in {_text(item.table_name), _text(item.table_ref)}
                ]
            else:
                matches = [item for item in datasource_items if item.datasource_id == datasource_id]
            if len(matches) != 1:
                entry = {
                    "datasource_id": datasource_id or None,
                    "table_name": table_name or None,
                    "field_name": field_name or None,
                    "match_count": len(matches),
                    "reason": "not_found" if not matches else "ambiguous",
                }
                # 确定性反馈：告诉 AI 这张表实际有哪些字段/相似字段，
                # 而不是只回“找不到”让它继续用行业模板猜。
                if field_name and table_name:
                    actual_fields = sorted({
                        _text(item.field_name)
                        for item in field_items
                        if (not datasource_id or item.datasource_id == datasource_id)
                        and table_name in {_text(item.table_name), _text(item.table_ref)}
                        and _text(item.field_name)
                    })
                    entry["valid_field_count"] = len(actual_fields)
                    entry["suggested_fields"] = difflib.get_close_matches(
                        field_name, actual_fields, n=5, cutoff=0.35
                    )
                if not matches and field_name:
                    # 字段不在当前范围时，先用数据库里已有的 Schema 事实反查它属于哪个
                    # 数据源/表（对数据库、API、文件型一视同仁），把归属直接回给调用方。
                    try:
                        from services.source_field_ownership import find_field_owners

                        entry["field_owners"] = await find_field_owners(
                            self.db,
                            project_id=int(project_id),
                            table_name=table_name or None,
                            field_name=field_name,
                        )
                    except Exception as exc:  # noqa: BLE001 - 归属说明是增强项，不能改变门禁结论
                        logger.warning(
                            "field ownership lookup failed for %s.%s: %s",
                            table_name,
                            field_name,
                            str(exc)[:200],
                        )
                elif table_name:
                    actual_tables = sorted({
                        _text(item.table_name)
                        for item in table_items
                        if (not datasource_id or item.datasource_id == datasource_id)
                        and _text(item.table_name)
                    })
                    entry["valid_table_count"] = len(actual_tables)
                    entry["suggested_tables"] = difflib.get_close_matches(
                        table_name, actual_tables, n=5, cutoff=0.35
                    )
                unresolved.append(entry)
                continue
            item = matches[0]
            effective = scope.by_resource_key[item.resource_key]
            if effective.effective_state == "exclude":
                excluded.append(
                    {
                        "resource_key": item.resource_key,
                        "datasource_id": item.datasource_id,
                        "table_name": item.table_name,
                        "field_name": item.field_name,
                        "reason": effective.reason,
                    }
                )
        if unresolved:
            # 把无法定位的引用直接写进错误文案，Agent 才能对症修正，
            # 而不是反复重试同一次写入
            ref_labels = []
            for item in unresolved[:8]:
                label = ".".join(
                    str(item.get(key) or "")
                    for key in ("table_name", "field_name")
                    if str(item.get(key) or "")
                )
                label = label or f"数据源 {item.get('datasource_id') or '未知'}"
                label += "（在建模范围中找不到）" if item.get("reason") == "not_found" else "（匹配到多个来源，有歧义）"
                suggestions = item.get("suggested_fields") or item.get("suggested_tables") or []
                if suggestions:
                    label += "；相近：" + "、".join(str(value) for value in suggestions[:5])
                owners = item.get("field_owners") or []
                if owners:
                    from services.source_field_ownership import describe_field_owners

                    owner_hint = describe_field_owners(
                        owners,
                        referenced_datasource_id=item.get("datasource_id"),
                    )
                    if owner_hint:
                        label += "；" + owner_hint
                ref_labels.append(label)
            message = "本体写入引用的来源无法在当前项目建模范围中唯一定位。"
            if ref_labels:
                message += "涉及：" + "、".join(ref_labels) + ("等。" if len(unresolved) > 8 else "。")
            raise ModelingScopeError(
                "scope_target_stale",
                message,
                details={
                    "unresolved_refs": unresolved,
                    "scope_hash": scope.scope_hash,
                    "scope_revision": scope.revision,
                },
            )
        if excluded:
            raise ModelingScopeError(
                "source_out_of_modeling_scope",
                "本体写入引用了不参与建模的来源字段。",
                details={"excluded_refs": excluded, "scope_hash": scope.scope_hash},
            )
        return scope


def _scope_ref_state(
    scope: ResolvedProjectScope,
    ref: Mapping[str, Any],
) -> str | None:
    datasource_id = int(ref.get("datasource_id") or 0)
    table_name = _text(ref.get("table_name"))
    field_name = _text(ref.get("field_name"))
    candidates = []
    for item in scope.inventory:
        if datasource_id and item.datasource_id != datasource_id:
            continue
        if field_name:
            if (
                item.target_type == "field"
                and table_name in {_text(item.table_name), _text(item.table_ref)}
                and field_name == _text(item.field_name)
            ):
                candidates.append(item)
        elif table_name:
            if (
                item.target_type == "table"
                and table_name in {_text(item.table_name), _text(item.table_ref)}
            ):
                candidates.append(item)
        elif item.target_type == "datasource":
            candidates.append(item)
    if len(candidates) != 1:
        return None
    return scope.by_resource_key[candidates[0].resource_key].effective_state


def scope_ref_is_excluded(
    scope: ResolvedProjectScope,
    ref: Mapping[str, Any],
) -> bool:
    return _scope_ref_state(scope, ref) == "exclude"


async def knowledge_adoption_scope_conflicts(
    db: AsyncSession,
    *,
    project_id: int,
    analysis: Mapping[str, Any],
    scope: ResolvedProjectScope | None = None,
) -> list[dict[str, Any]]:
    """Block only knowledge whose every attributable provenance is excluded."""

    from app.models.knowledge_v2 import KnowledgeEvidence, KnowledgeSource

    matrix = [
        item
        for item in analysis.get("knowledge_adoption_matrix") or []
        if isinstance(item, dict)
        and _text(item.get("outcome")).casefold() == "use"
        and item.get("knowledge_id") is not None
    ]
    if not matrix:
        return []
    resolved_scope = scope or await OntologyModelingScopeService(db).resolve_project(project_id)
    scope_has_datasources = any(
        item.target_type == "datasource" for item in resolved_scope.inventory
    )
    requested_types = {_text(item.get("knowledge_type")).casefold() for item in matrix}
    evidence_rows = (
        await db.execute(
            select(KnowledgeEvidence).where(
                KnowledgeEvidence.project_id == int(project_id),
                KnowledgeEvidence.knowledge_type.in_(sorted(requested_types)),
            )
        )
    ).scalars().all()
    requested_pairs = {
        (_text(item.get("knowledge_type")).casefold(), int(item["knowledge_id"]))
        for item in matrix
    }
    evidence_rows = [
        row
        for row in evidence_rows
        if (_text(row.knowledge_type).casefold(), int(row.knowledge_id)) in requested_pairs
    ]
    source_ids = {int(row.source_id) for row in evidence_rows if row.source_id is not None}
    sources = (
        await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.id.in_(source_ids),
            )
        )
    ).scalars().all() if source_ids else []
    source_by_id = {int(row.id): row for row in sources}
    evidence_by_pair: dict[tuple[str, int], list[Any]] = {}
    for row in evidence_rows:
        evidence_by_pair.setdefault(
            (_text(row.knowledge_type).casefold(), int(row.knowledge_id)),
            [],
        ).append(row)

    conflicts = []
    for item in matrix:
        pair = (_text(item.get("knowledge_type")).casefold(), int(item["knowledge_id"]))
        rows = evidence_by_pair.get(pair, [])
        has_included_provenance = False
        provenance_refs: list[dict[str, Any]] = []
        for evidence in rows:
            source = source_by_id.get(int(evidence.source_id)) if evidence.source_id is not None else None
            # Document knowledge is project-scoped semantic evidence.  It does
            # not need a relational datasource binding merely because the same
            # project also contains structured sources.
            if (
                source is not None
                and _text(source.source_kind).casefold()
                in DOCUMENT_EVIDENCE_SOURCE_TYPES
                and source.datasource_id is None
            ):
                has_included_provenance = True
            source_metadata = dict(source.metadata_json or {}) if source is not None and isinstance(source.metadata_json, dict) else {}
            evidence_payload = {
                **source_metadata,
                **(dict(evidence.locator_json or {}) if isinstance(evidence.locator_json, dict) else {}),
                **(
                    dict(evidence.structured_payload_json or {})
                    if isinstance(evidence.structured_payload_json, dict)
                    else {}
                ),
            }
            if source is not None and source.datasource_id is not None:
                evidence_payload.setdefault("datasource_id", int(source.datasource_id))
            refs = collect_source_refs(evidence_payload)
            provenance_refs.extend(refs)
            if any(_scope_ref_state(resolved_scope, ref) == "include" for ref in refs):
                has_included_provenance = True
        if not has_included_provenance and scope_has_datasources:
            conflicts.append(
                {
                    "kind": "knowledge_evidence",
                    "severity": "blocking",
                    "knowledge_type": pair[0],
                    "knowledge_id": pair[1],
                    "ontology_id": None,
                    "message": "拟采纳知识缺少可证明参与范围的来源，或全部可定位来源均不参与本体建模。",
                    "provenance_refs": provenance_refs,
                }
            )
    return conflicts


def build_explore_hint(
    filtered: dict[str, Any],
    *,
    detail: str,
    datasource_id: int,
) -> str:
    """生成「下一步该拿什么」的按需取数提示（不替 Agent 决定分簇，只给事实）。

    模块级纯函数：读表结构（fetch_schemas）与旧的建模依据服务共用同一口径，
    避免两处各写一份慢慢漂移。
    """
    schemas = filtered.get("schemas") if isinstance(filtered.get("schemas"), list) else []
    returned = len(schemas)
    available = filtered.get("available_table_count")
    try:
        available_int = int(available) if available is not None else None
    except (TypeError, ValueError):
        available_int = None
    parts: list[str] = []
    if available_int is not None and available_int > returned:
        parts.append(f"当前结果含 {returned} 张表，数据源共 {available_int} 张表，还有 {available_int - returned} 张未在结果中")
    elif returned:
        parts.append(f"当前结果含 {returned} 张表")
    if detail in ("summary", "fields"):
        parts.append(
            "当前是表/字段目录级；需要对象边界、身份或值域判断时，用 table_names + "
            "detail=full + field_offset 按簇分页读取，不要一次全量展开"
        )
    else:
        parts.append("单表字段过多时用 table_name + field_offset 分页读完，不要整表一次塞进上下文")
    return "；".join(parts) + "。" if parts else ""


class OntologyModelingSourceEvidenceService:
    """Load existing governed evidence and apply the modeling-scope projection."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def load(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_names: Sequence[str] | None = None,
        detail: str = "auto",
        include_samples: bool = True,
        sample_size: int = 30,
        field_names: Sequence[str] | None = None,
        field_offset: int = 0,
        field_limit: int | None = None,
        conversation: Any = None,
        session_id: str = "",
    ) -> tuple[dict[str, Any], str, bool]:
        from app.models import DataSource

        owned_datasource_id = (
            await self.db.execute(
                select(DataSource.id).where(
                    DataSource.id == int(datasource_id),
                    DataSource.project_id == int(project_id),
                )
            )
        ).scalar_one_or_none()
        if owned_datasource_id is None:
            return {
                "schemas": [],
                "error": f"数据源 {datasource_id} 不存在或不属于当前项目 {project_id}。",
                "error_code": "datasource_not_found",
            }, "datasource_not_found", False

        from services.tools.adapters.data_access import adapter_fetch_schemas
        from services.tools.adapters.knowledge import adapter_sample_records

        scope = await OntologyModelingScopeService(self.db).resolve_project(project_id)
        schema_payload, schema_status, schema_success = await adapter_fetch_schemas(
            self.db,
            payload={
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
                "table_names": list(table_names or []),
                "detail": detail,
                "field_offset": field_offset,
                "field_limit": field_limit,
            },
            conversation=conversation,
            session_id=session_id,
        )
        if not schema_success:
            return schema_payload, schema_status, False
        combined = dict(schema_payload)
        if include_samples and combined.get("schemas"):
            sample_payload, _sample_status, sample_success = await adapter_sample_records(
                self.db,
                payload={
                    "project_id": int(project_id),
                    "datasource_id": int(datasource_id),
                    "table_names": list(table_names or []),
                    "field_names": list(field_names or []),
                    "sample_size": sample_size,
                },
                conversation=conversation,
                session_id=session_id,
            )
            if sample_success:
                combined["samples"] = list(sample_payload.get("samples") or [])
                combined["samples_by_table"] = dict(sample_payload.get("samples_by_table") or {})
                # samples 是「主表行列表」而非「{table,rows} 样本包」，filter 靠顶层
                # table_name 确定主表来做范围过滤；fetch_schemas 返回的是表列表、没有
                # 顶层 table_name，必须把 sample_records 解析出的主表名透传，否则
                # filter_modeling_evidence_payload 会把 samples 判成空主表而清空。
                combined["table_name"] = sample_payload.get("table_name") or (
                    list(combined.get("samples_by_table") or {})[0]
                    if combined.get("samples_by_table")
                    else None
                )
        filtered = filter_modeling_evidence_payload(
            combined,
            scope,
            datasource_id=int(datasource_id),
        )
        # 「按需取数」信号：让 Agent 拿到的每个结果都自带「下一步该拿什么」的线索，
        # 减少对 SKILL 写死固定分页顺序的依赖——大 Schema 下 Agent 自主按簇分页，
        # 不一次全量展开（对齐 DSH 的工具即按需取数抓手）。
        # 重要信息前置：必须放在 schemas 之前，否则超大结果被 offload 截断时
        # explore_hint 会被截掉（同 scope_hash 的前置原因）。
        explore_hint = self._build_explore_hint(
            filtered, detail=detail, datasource_id=int(datasource_id)
        )
        if explore_hint:
            filtered = {"explore_hint": explore_hint, **filtered}
        # 建模阶段下发「文本结构化候选」确定性提示：把数据源里长自由文本字段
        # （recommended_type=text + over_255_ratio 高）连同已生成的字段建模建议
        # 一并暴露给 Agent，弥补「结构语义分析/字段建模建议」未运行时缺少的信号。
        candidates = await self._collect_text_structuring_candidates(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
        )
        if candidates:
            filtered["text_structuring_candidates"] = candidates
        # 对尚无字段建模建议的长文本字段，异步调度建议生成（尽力而为，不阻断读依据）。
        try:
            from services.field_modeling_advice import (
                schedule_field_modeling_advice_for_long_text_fields,
            )

            asyncio.create_task(
                schedule_field_modeling_advice_for_long_text_fields(
                    project_id=int(project_id),
                    datasource_id=int(datasource_id),
                )
            )
        except Exception:  # pragma: no cover - 调度失败不影响建模依据读取
            pass
        return filtered, "completed", True

    @staticmethod
    def _build_explore_hint(
        filtered: dict[str, Any],
        *,
        detail: str,
        datasource_id: int,
    ) -> str:
        """兼容入口：实现已抽到模块级 ``build_explore_hint``（读表结构路径复用同一口径）。"""
        return build_explore_hint(filtered, detail=detail, datasource_id=datasource_id)

    async def _collect_text_structuring_candidates(
        self,
        *,
        project_id: int,
        datasource_id: int,
    ) -> list[dict[str, Any]]:
        from app.models import TableSchema

        from services.field_modeling_advice import (
            list_field_advice_for_datasource,
            long_text_field_refs_from_schema,
        )

        schemas = (
            (
                await self.db.execute(
                    select(TableSchema).where(
                        TableSchema.data_source_id == int(datasource_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        advice_map = await list_field_advice_for_datasource(
            self.db,
            project_id=project_id,
            datasource_id=datasource_id,
        )
        candidates: list[dict[str, Any]] = []
        for schema in schemas:
            for ref in long_text_field_refs_from_schema(schema):
                table_name = ref["table_name"]
                field_name = ref["field_name"]
                candidate: dict[str, Any] = {
                    "datasource_id": int(datasource_id),
                    "table_name": table_name,
                    "field_name": field_name,
                    "recommended_type": "text",
                    "over_255_ratio": ref["over_255_ratio"],
                    "avg_length": ref["avg_length"],
                    "sample_values": list(ref["sample_values"] or []),
                }
                advice = advice_map.get(
                    (table_name.lower(), field_name.lower())
                )
                if advice:
                    candidate["field_advice"] = advice
                else:
                    candidate["text_structuring_eligible"] = True
                candidates.append(candidate)
        return candidates


__all__ = [
    "OntologyModelingScopeGuard",
    "OntologyModelingSourceEvidenceService",
    "allowed_modeling_fields",
    "apply_modeling_scope_projection_if_needed",
    "collect_source_refs",
    "filter_modeling_evidence_payload",
    "knowledge_adoption_scope_conflicts",
    "scope_ref_is_excluded",
]
