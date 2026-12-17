"""类型契约自愈（默认开）：把「属性类型 ≠ 已确认的源字段类型依据」在门禁前自动修好。

用户 2026-10-11 拍板：
- 这类冲突是**纯技术性**不一致（不涉及业务语义、字段名、关系、身份规则），与其记成阻断
  让用户逐条改，不如**按源字段类型依据自动对齐**后继续；
- **默认开**、只对 `type_evidence.status == confirmed` 的列生效、每轮有上限、每次改动写
  审计（`AuditLog`，可回滚），并把同因的历史留痕**收口**（避免"改了也不消失"）；
- 修不了（证据不足 / 目标端结构不允许 / 超出上限）就**如实退回阻断**，不静默放过。

调用点：映射规则编译前的确定性修复段（与 `repair_mapping_source_refs` 同层），
发布候选收集与同步预检复用同一函数即可。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Mapping

from sqlalchemy import select

from app.models import AuditLog, GovernanceQualityFinding, OntologyAttribute, TableSchema
from app.time_utils import local_now
from services.generated_identity_attribute_contract import is_generated_identity_attribute
from services.source_type_adjudication import (
    adjudicate_column_type,
    semantic_family,
    types_are_compatible,
)

logger = logging.getLogger(__name__)

# 每次调用最多自愈多少条（防"一次改动风暴"）；超限的部分退回阻断，由调用方如实报出。
DEFAULT_MAX_HEALS = 200

# 每次"按实时事实收口留痕"最多重算多少条（读路径上也会调用，必须有界）。
DEFAULT_MAX_RECONCILE_FINDINGS = 200

# 只自愈"类型族不兼容"这一类（Excel 文本存储需要显式转换的那类不能靠改类型解决）。
HEALABLE_ISSUE_CODES = frozenset({"direct_mapping_type_mismatch"})

_CLOSED_STATUSES = {"resolved", "closed", "passed", "completed", "ignored"}
_TYPE_CONTRACT_ISSUE_CODES = frozenset({
    "direct_mapping_type_mismatch",
    "mapping_type_does_not_resolve_type_mismatch",
    "source_type_evidence_conflict",
    "declared_type_conflicts_with_values",
    "physical_type_conflicts_with_values",
})


def _text(value: Any) -> str:
    return str(value or "").strip()


def _mapping_source_refs(mapping: Any) -> list[dict[str, Any]]:
    # 注意：`mapping_rule_canvas_service` 是**单例实例**（模块里 `class MappingRuleCanvasService`
    # 的实例），不是模块本身——编译侧也是这么用的（`from ... import mapping_rule_canvas_service`）。
    from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service

    refs: list[dict[str, Any]] = []
    for source in mapping_rule_canvas_service._mapping_source_fields(mapping) or []:
        if not isinstance(source, Mapping):
            continue
        try:
            datasource_id = int(source.get("datasource_id") or 0)
        except (TypeError, ValueError):
            continue
        table_name = _text(source.get("table_name"))
        field_name = _text(source.get("field_name"))
        if datasource_id and table_name and field_name:
            refs.append({
                "datasource_id": datasource_id,
                "table_name": table_name,
                "field_name": field_name,
            })
    return refs


def _find_column(
    *,
    schemas_by_alias: Mapping[tuple[int, str], Iterable[Any]],
    datasource_id: int,
    table_name: str,
    field_name: str,
    column_cache: dict | None = None,
) -> tuple[Any, int, dict[str, Any]] | None:
    from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service

    wanted_table = table_name.strip().casefold()
    wanted_field = field_name.strip().casefold()
    for schema in schemas_by_alias.get((datasource_id, wanted_table), []) or []:
        if column_cache is not None:
            aliases = column_cache.get(id(schema))
            if aliases is None:
                aliases = {}
                for index, column in enumerate(schema.columns or []):
                    if isinstance(column, dict):
                        for alias in mapping_rule_canvas_service._column_aliases(column):
                            if alias:
                                aliases.setdefault(str(alias).strip().casefold(), (schema, index, column))
                column_cache[id(schema)] = aliases
            if wanted_field in aliases:
                return aliases[wanted_field]
            continue
        columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
        for index, column in enumerate(columns):
            aliases = {
                str(alias).strip().casefold()
                for alias in mapping_rule_canvas_service._column_aliases(column)
                if str(alias or "").strip()
            }
            if wanted_field in aliases:
                return schema, index, column
    return None


def _mapping_type(mapping: Any) -> str:
    raw_payload = getattr(mapping, "raw_payload", None)
    payload = raw_payload if isinstance(raw_payload, Mapping) else {}
    semantic = payload.get("semantic_mapping")
    semantic = semantic if isinstance(semantic, Mapping) else {}
    return _text(semantic.get("mapping_type") or payload.get("mapping_type")).lower() or "direct"


async def heal_type_contract_mismatches(
    db: Any,
    *,
    project_id: int,
    ontology_id: int | None,
    mappings: Iterable[Any],
    attributes_by_id: Mapping[int, Any] | None = None,
    schemas_by_alias: Mapping[tuple[int, str], Iterable[Any]] | None = None,
    datasource_types: Mapping[int, str] | None = None,
    max_heals: int = DEFAULT_MAX_HEALS,
) -> dict[str, Any]:
    """自愈入口：返回 `{healed: [...], healed_count, skipped_count, exhausted}`。"""

    from services.file_table_curation import _cascade_column_type_to_ontology

    attributes = dict(attributes_by_id or {})
    alias_index = dict(schemas_by_alias or {})
    healed: list[dict[str, Any]] = []
    skipped = 0

    for mapping in list(mappings or []):
        if len(healed) >= max_heals:
            return {
                "healed": healed,
                "healed_count": len(healed),
                "skipped_count": skipped,
                "exhausted": True,
            }
        if _mapping_type(mapping) != "direct":
            continue
        attribute_id = getattr(mapping, "attribute_id", None)
        attribute = attributes.get(int(attribute_id)) if attribute_id else None
        if attribute is None:
            continue
        if is_generated_identity_attribute(attribute):
            continue  # A rendered RID is not the scalar type of its scan anchor.
        source_refs = _mapping_source_refs(mapping)
        if len(source_refs) != 1:
            # 直接映射只应有单一来源；多来源由编译侧的既有判据处理，这里不碰
            continue
        source = source_refs[0]
        if not alias_index:
            skipped += 1
            continue
        found = _find_column(
            schemas_by_alias=alias_index,
            datasource_id=int(source["datasource_id"]),
            table_name=str(source["table_name"]),
            field_name=str(source["field_name"]),
        )
        if found is None:
            continue
        schema, column_index, column = found
        from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY

        if (getattr(schema, 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY) is True:
            skipped += 1
            continue
        evidence = column.get("type_evidence")
        evidence = evidence if isinstance(evidence, Mapping) else {}
        if evidence.get("observation_only_refresh") or _text(evidence.get("status")).lower() != "confirmed":
            # 证据不足/冲突：不猜，交给阻断与 AI 复核
            skipped += 1
            continue

        decision = adjudicate_column_type(
            declared_type=column.get("type") or column.get("data_type") or "",
            physical_type=column.get("physical_type") or "",
            evidence=evidence,
            semantics=column.get("type_semantics"),
        )
        column_type = _text(decision.get("final_type")) or _text(evidence.get("recommended_type"))
        if not column_type:
            skipped += 1
            continue
        attribute_type = _text(getattr(attribute, "data_type", ""))
        if types_are_compatible(attribute_type, column_type):
            continue  # 已经相容，无需自愈

        now = local_now()
        changes: dict[str, Any] = {}
        # ① 列本身若与画像不一致（遗留数据：导入时还没做裁决），先把列修对
        current_column_type = _text(column.get("type") or column.get("data_type"))
        if _text(current_column_type).lower() != column_type.lower():
            columns = [dict(item) for item in (schema.columns or []) if isinstance(item, dict)]
            updated = dict(column)
            updated["type"] = column_type
            updated["data_type"] = column_type
            updated["type_adjudication"] = {
                "decision_source": decision.get("decision_source"),
                "family": decision.get("family") or semantic_family(column_type),
                "decided_at": now.isoformat(),
                "reason": "编译前类型契约自愈：按声明/值域画像定稿",
            }
            columns[column_index] = updated
            schema.columns = columns
            cascade = await _cascade_column_type_to_ontology(
                db,
                project_id=int(project_id),
                datasource_id=int(source["datasource_id"]),
                table_name=str(schema.table_name or source["table_name"]),
                field_name=str(source["field_name"]),
                new_data_type=column_type,
            )
            changes["column"] = {
                "table_name": str(schema.table_name or source["table_name"]),
                "field_name": str(source["field_name"]),
                "from": current_column_type,
                "to": column_type,
                "cascade": cascade,
            }
            # 列级改动也要留审计（类型就绪摘要要标"系统自动对齐过"，回滚也要有依据）
            db.add(AuditLog(
                user_id=None,
                action="type_adjudication",
                module="data_access",
                resource_type="table_column",
                resource_id=int(source["datasource_id"]),
                old_value={"data_type": current_column_type},
                new_value={
                    "data_type": column_type,
                    "reason": "编译前类型契约自愈：按声明/值域画像定稿",
                    "datasource_id": int(source["datasource_id"]),
                    "table_name": str(schema.table_name or source["table_name"]),
                    "field_name": str(source["field_name"]),
                    "decision_source": decision.get("decision_source"),
                },
                created_at=now,
            ))
            await db.flush()

        # ② 属性类型对齐（列修对后仍不相容时；例如属性的 source_field_refs 与映射引用不同源）
        constraints = getattr(attribute, "constraint_spec", None) or {}
        if not (constraints.get("enum") or constraints.get("enum_dictionary")) and not types_are_compatible(
            _text(getattr(attribute, "data_type", "")), column_type
        ):
            previous = _text(getattr(attribute, "data_type", ""))
            attribute.data_type = column_type
            changes["attribute"] = {
                "attribute_id": int(getattr(attribute, "id", 0) or 0),
                "name_en": _text(getattr(attribute, "name_en", "")),
                "from": previous,
                "to": column_type,
            }
            db.add(AuditLog(
                user_id=None,
                action="type_contract_self_heal",
                module="ontology",
                resource_type="ontology_attribute",
                resource_id=int(getattr(attribute, "id", 0) or 0) or None,
                old_value={"data_type": previous},
                new_value={
                    "data_type": column_type,
                    "reason": "直接映射的源字段类型依据与属性类型不相容，按源字段类型自动对齐",
                    "mapping_definition_id": _text(getattr(mapping, "mapping_key", "")),
                    "datasource_id": int(source["datasource_id"]),
                    "table_name": str(source["table_name"]),
                    "field_name": str(source["field_name"]),
                    "source_evidence": {
                        "recommended_type": evidence.get("recommended_type"),
                        "status": evidence.get("status"),
                    },
                },
                created_at=now,
            ))
            await db.flush()

        if not changes:
            continue
        healed.append({
            "mapping_definition_id": _text(getattr(mapping, "mapping_key", "")),
            "datasource_id": int(source["datasource_id"]),
            "table_name": str(source["table_name"]),
            "field_name": str(source["field_name"]),
            "column_type": column_type,
            "changes": changes,
        })

    reconciled = await reconcile_type_contract_findings(
        db,
        project_id=int(project_id),
        mapping_keys=[item["mapping_definition_id"] for item in healed if item["mapping_definition_id"]],
    )
    if healed:
        logger.info(
            "[TypeSelfHeal] 项目 %s 自愈 %s 条类型契约（按实时事实收口留痕 %s 条）",
            project_id,
            len(healed),
            reconciled,
        )
    return {
        "healed": healed,
        "healed_count": len(healed),
        "skipped_count": skipped,
        "retired_finding_count": reconciled,
        "exhausted": False,
    }


async def reconcile_type_contract_findings(
    db: Any,
    *,
    project_id: int,
    mapping_keys: Iterable[str] | None = None,
    max_findings: int = DEFAULT_MAX_RECONCILE_FINDINGS,
) -> int:
    """**按实时事实**收口类型契约留痕（不依赖"下次跑同一道门且成功"）。

    2026-10-11（用户现场）：留痕的收口此前只在"同一条链路下次成功"时发生，于是
    「属性类型已经改对/自愈过，发布检查里那条 `open` 还挂着」（项目 196 实测就是这种历史遗留）。
    这里改成**重算判据**：留痕上记的映射现在是否仍然"属性类型与源字段类型依据不相容"？
    - 映射已删除 / 来源字段已不存在 ⇒ 留痕失效，收口；
    - 实时属性类型与列类型依据已相容 ⇒ 收口；
    - 仍然不相容 ⇒ **保持 open**（真问题不能因为重算就消失）。
    覆盖**所有 detected_stage**（含 `release_candidate_collection` / `sync_preflight`）。
    """

    rows = (
        await db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == int(project_id),
            )
        )
    ).scalars().all()
    wanted_keys = {_text(key) for key in (mapping_keys or []) if _text(key)}
    candidates: list[tuple[Any, str]] = []
    for row in rows:
        if _text(getattr(row, "status", "")).lower() in _CLOSED_STATUSES:
            continue
        source_ref = row.source_ref if isinstance(row.source_ref, Mapping) else {}
        issue_code = _text(
            source_ref.get("issue_code") or source_ref.get("issue_kind") or source_ref.get("code")
        )
        if issue_code not in _TYPE_CONTRACT_ISSUE_CODES:
            continue
        mapping_key = _text(source_ref.get("mapping_definition_id") or source_ref.get("mapping_key"))
        if wanted_keys and mapping_key not in wanted_keys:
            continue
        candidates.append((row, mapping_key))
        if len(candidates) >= max_findings:
            break
    if not candidates:
        return 0

    keys = sorted({key for _row, key in candidates if key})
    mappings: dict[str, Any] = {}
    mappings_by_field: dict[tuple[int, str, str], Any] = {}
    if keys:
        from app.models import OntologyAttribute, OntologyFieldMapping

        mapping_rows = (
            await db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.mapping_key.in_(keys),
                )
            )
        ).scalars().all()
    else:
        from app.models import OntologyAttribute, OntologyFieldMapping

        mapping_rows = []
    # 留痕里 `mapping_definition_id` 可能为空（发布候选收集类留痕就是 null，本机项目 196 实测），
    # 这时**不能**直接判成"映射已删除"——要按 (数据源, 表, 字段) 回查是否还有映射引用它。
    field_mapping_rows = (
        await db.execute(
            select(OntologyFieldMapping).where(OntologyFieldMapping.project_id == int(project_id))
        )
    ).scalars().all()
    seen_mappings: dict[int, Any] = {}
    for row in [*mapping_rows, *field_mapping_rows]:
        if getattr(row, "id", None):
            seen_mappings[int(row.id)] = row
    for row in seen_mappings.values():
        key = _text(getattr(row, "mapping_key", ""))
        if key:
            mappings.setdefault(key, row)
        table_name = _text(getattr(row, "table_name", "")).casefold()
        field_name = _text(getattr(row, "field_name", "")).casefold()
        datasource_id = int(getattr(row, "datasource_id", 0) or 0)
        if datasource_id and table_name and field_name:
            mappings_by_field.setdefault((datasource_id, table_name, field_name), row)
    if seen_mappings:
        from app.models import OntologyAttribute

        attribute_ids = {
            int(row.attribute_id) for row in seen_mappings.values() if getattr(row, "attribute_id", None)
        }
        if attribute_ids:
            attribute_rows = (
                await db.execute(
                    select(OntologyAttribute).where(OntologyAttribute.id.in_(sorted(attribute_ids)))
                )
            ).scalars().all()
            attributes = {int(row.id): row for row in attribute_rows if getattr(row, "id", None)}

    schema_index = await load_schema_alias_index(
        db,
        datasource_ids={
            int(getattr(row, "datasource_id", 0) or 0)
            for row in mappings.values()
            if getattr(row, "datasource_id", None)
        },
    )

    now = local_now()
    changed = 0
    for row, mapping_key in candidates:
        mapping = mappings.get(mapping_key) if mapping_key else None
        if mapping is None:
            # 留痕没带映射键（发布侧常见）⇒ 按留痕自带的 (数据源, 表, 字段) 回查是否还有映射引用
            mapping = mappings_by_field.get((
                int(getattr(row, "datasource_id", 0) or 0),
                _text(getattr(row, "table_name", "")).casefold(),
                _text(getattr(row, "field_name", "")).casefold(),
            ))
        reason = ""
        if mapping is None and mapping_key:
            reason = "mapping_removed"
        elif mapping is None:
            # 既没有映射键、也回查不到任何引用该字段的映射：主体已不存在，不能再当"真问题"挂着
            reason = "no_mapping_references_field"
        else:
            attribute = attributes.get(int(getattr(mapping, "attribute_id", 0) or 0))
            live_type = _text(getattr(attribute, "data_type", ""))
            source_refs = _mapping_source_refs(mapping)
            if not source_refs:
                reason = "mapping_source_removed"
            else:
                source = source_refs[0]
                found = _find_column(
                    schemas_by_alias=schema_index,
                    datasource_id=int(source["datasource_id"]),
                    table_name=str(source["table_name"]),
                    field_name=str(source["field_name"]),
                )
                if found is None:
                    reason = "source_field_removed"
                else:
                    _schema, _index, column = found
                    evidence = column.get("type_evidence")
                    evidence = evidence if isinstance(evidence, Mapping) else {}
                    recommended = _text(evidence.get("recommended_type")) or _text(
                        column.get("data_type") or column.get("type")
                    )
                    if not live_type or not recommended:
                        continue
                    if types_are_compatible(live_type, recommended):
                        reason = "live_fact_compatible"
        if not reason:
            continue
        source_ref = row.source_ref if isinstance(row.source_ref, Mapping) else {}
        row.source_ref = {**source_ref, "resolved_by": "live_fact_reconciliation", "resolved_reason": reason}
        row.status = "resolved"
        row.blocking = False
        row.resolved_at = now
        row.updated_at = now
        changed += 1
    if changed:
        await db.flush()
    return changed


async def align_mapped_attributes_with_columns(
    db: Any,
    *,
    datasource: Any,
    schema: Any,
) -> dict[str, Any]:
    """导入/重识别结构收尾：把该表**已确认的列类型**对齐到引用这些列的**本体属性类型**。

    为什么需要（用户 2026-10-11）：列类型依据会在导入/重识别时刷新，但此前**从不回写本体属性**
    （只有手工改列类型才级联）⇒ 两边一旦错开就永久错开，直到发布预检把它拦下来。
    这里在导入收尾做一次批量对齐：只改类型（不动字段名/语义/关系/身份），写审计，可回滚。

    实现要点：**一次查询**取该项目全部属性（与 `_cascade_column_type_to_ontology` 同口径），
    避免按列调用造成的 N×M 查询。
    """

    from app.models import OntologyEntity

    columns = [item for item in (schema.columns or []) if isinstance(item, Mapping)]
    confirmed: dict[str, str] = {}
    for column in columns:
        evidence = column.get("type_evidence")
        evidence = evidence if isinstance(evidence, Mapping) else {}
        if evidence.get("observation_only_refresh") or _text(evidence.get("status")).lower() != "confirmed":
            continue
        decision = adjudicate_column_type(
            declared_type=column.get("type") or column.get("data_type") or "",
            physical_type=column.get("physical_type") or "",
            evidence=evidence,
            semantics=column.get("type_semantics"),
        )
        final_type = _text(decision.get("final_type"))
        name = _text(column.get("name") or column.get("field_name") or column.get("column_name"))
        if final_type and name:
            confirmed[name.casefold()] = final_type
    if not confirmed:
        return {"aligned_attribute_count": 0, "cascade_updated_field_count": 0, "column_count": 0}

    table_key = _text(getattr(schema, "table_name", "")).casefold()
    datasource_id = int(getattr(datasource, "id", 0) or 0)
    attributes = (
        await db.execute(
            select(OntologyAttribute)
            .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
            .where(OntologyEntity.project_id == int(getattr(datasource, "project_id", 0) or 0))
        )
    ).scalars().all()

    now = local_now()
    aligned: list[dict[str, Any]] = []
    updated_field_count = 0
    for attribute in attributes:
        if is_generated_identity_attribute(attribute):
            continue
        refs = getattr(attribute, "source_field_refs", None)
        if not isinstance(refs, dict):
            continue
        fields = refs.get("fields")
        if not isinstance(fields, list):
            continue
        matched_type: str | None = None
        for entry in fields:
            if not isinstance(entry, dict):
                continue
            if int(entry.get("datasource_id") or 0) != datasource_id:
                continue
            if _text(entry.get("table_name")).casefold() != table_key:
                continue
            column_type = confirmed.get(_text(entry.get("field_name")).casefold())
            if not column_type:
                continue
            if _text(entry.get("field_type")) != column_type:
                entry["field_type"] = column_type
                updated_field_count += 1
            matched_type = matched_type or column_type
        if not matched_type:
            continue
        attribute.source_field_refs = refs
        constraints = getattr(attribute, "constraint_spec", None) or {}
        if constraints.get("enum") or constraints.get("enum_dictionary") or types_are_compatible(
            _text(getattr(attribute, "data_type", "")), matched_type
        ):
            continue
        previous = _text(getattr(attribute, "data_type", ""))
        attribute.data_type = matched_type
        aligned.append({
            "attribute_id": int(getattr(attribute, "id", 0) or 0),
            "name_en": _text(getattr(attribute, "name_en", "")),
            "from": previous,
            "to": matched_type,
        })
        db.add(AuditLog(
            user_id=None,
            action="type_adjudication_cascade",
            module="ontology",
            resource_type="ontology_attribute",
            resource_id=int(getattr(attribute, "id", 0) or 0) or None,
            old_value={"data_type": previous},
            new_value={
                "data_type": matched_type,
                "reason": "导入/重新识别结构后，按源字段类型依据对齐属性类型",
                "datasource_id": datasource_id,
                "table_name": _text(getattr(schema, "table_name", "")),
            },
            created_at=now,
        ))
    if aligned or updated_field_count:
        await db.flush()
    if aligned:
        logger.info(
            "[TypeAdjudication] 数据源 %s 表 %s 导入收尾对齐 %s 个属性类型",
            datasource_id,
            _text(getattr(schema, "table_name", "")),
            len(aligned),
        )
    return {
        "column_count": len(confirmed),
        "aligned_attribute_count": len(aligned),
        "aligned": aligned,
        "cascade_updated_field_count": updated_field_count,
    }


async def load_schema_alias_index(db: Any, *, datasource_ids: Iterable[int]) -> dict[tuple[int, str], list[Any]]:
    """按数据源加载 `(datasource_id, 表别名) → [TableSchema]` 索引（与编译侧同口径）。"""

    from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service

    ids = {int(item) for item in datasource_ids if int(item or 0)}
    if not ids:
        return {}
    schemas = (
        await db.execute(select(TableSchema).where(TableSchema.data_source_id.in_(sorted(ids))))
    ).scalars().all()
    index: dict[tuple[int, str], list[Any]] = {}
    for schema in schemas:
        datasource_id = int(schema.data_source_id or 0)
        for alias in mapping_rule_canvas_service._schema_aliases(schema):
            index.setdefault((datasource_id, alias), []).append(schema)
    return index
