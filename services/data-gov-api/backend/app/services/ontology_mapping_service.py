
"""统一映射服务。

字段映射事实源是结构化 ontology_field_mappings 表。JSON mapping_definition
只作为 API 展示/导入导出的序列化格式，不再写入 ontology_models.model_json。
"""

import copy
import hashlib
import json
import logging
import uuid
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OntologyFieldMapping, OntologyModel, TableSchema
from app.services.mapping_value_executor import canonical_type
from services.mapping_operator_contract import normalize_operator_params
from app.schemas.field_mapping import (
    MappingDefinition,
    MappingMeta,
    mapping_definition_is_inactive,
    mapping_disposition,
)
from services.field_type_contract import (
    SOURCE_FIELD_RETIRED_CODE,
    TYPE_EVIDENCE_CONTRACT,
    canonical_governance_type,
    identity_string_cast_eligible,
    recommended_simple_mapping_type,
    source_field_contract_issue,
)

logger = logging.getLogger(__name__)

_SIMPLE_MAPPING_TYPES = frozenset({
    "direct",
    "identity",
    "type_cast",
    "date_format",
    "null_normalize",
})
_SIMPLE_TRANSFORM_TYPES = frozenset({"type_cast", "date_format", "null_normalize"})

# 确定性编译器可直接生成的复杂映射类型：结构化参数已在上游字段映射阶段落盘，
# 规则生成阶段无需 LLM 再推理参数。node 子类型与 mapping_type 一一对应（除
# reference_enrich→lookup_map、compute→expression 两个别名）。
_STRUCTURED_TRANSFORM_TYPES = frozenset({
    "enum_map",
    "lookup_map",
    "reference_enrich",
    "expression",
    "compute",
    "regex_extract",
    "json_extract",
    "classify",
    "split",
    "concat",
    "merge",
    "coalesce",
})

# mapping_type → 可执行转换节点子类型（executor apply_mapping_step 的操作码）。
_STRUCTURED_NODE_SUBTYPE = {
    "enum_map": "enum_map",
    "lookup_map": "lookup_map",
    "reference_enrich": "lookup_map",
    "expression": "expression",
    "compute": "expression",
    "regex_extract": "regex_extract",
    "json_extract": "json_extract",
    "classify": "classify",
    "split": "split",
    "concat": "concat",
    "merge": "concat",
    "coalesce": "coalesce",
}

_DEFAULT_TRANSFORM_TITLES = {
    "type_cast": ("类型转换", "根据目标本体属性的规范类型生成。"),
    "date_format": ("日期时间转换", "按源值实际格式解析，并按目标日期或时间类型输出。"),
    "null_normalize": ("空值归一", "将常见文件空值标记归一为空值。"),
    "enum_map": ("枚举转换", "按结构化枚举映射表转换源值为目标业务值。"),
    "lookup_map": ("查表映射", "按结构化参考表进行确定性查表。"),
    "expression": ("表达式计算", "按结构化表达式计算目标值。"),
    "regex_extract": ("正则提取", "按结构化正则提取目标值。"),
    # 2026-10-31：json_extract 在 _STRUCTURED_TRANSFORM_TYPES / _STRUCTURED_NODE_SUBTYPE /
    # _deterministic_transform_params 里都登记了，只有这张标题表漏了 → 编译器拿不到标题就返回
    # None，规则退化成 input → output 的 direct，mapping_type 也被回写成 direct——看上去
    # executable=true，实际执行时不按 json_path 取值（真 BUG，见 docs/lessons/bugs.md）。
    "json_extract": ("JSON 取值", "按结构化 JSON 路径取值。"),
    "classify": ("条件分级", "按明确类型和区间边界将源值分级。"),
    "split": ("字段拆分", "按结构化分隔符拆分并取指定位置。"),
    "concat": ("字段拼接", "按结构化字段顺序与分隔符拼接。"),
    "coalesce": ("取值优先级", "按结构化字段优先级取第一个非空值。"),
    "llm_structuring": ("文本结构化", "按已保存的语义抽取画像结构化文本。"),
}

# 面向用户的规则覆盖提示：该字段已有非编译器生成（人工/复杂）的规则时，
# 确定性规则编译器不会自动覆盖。待办中心对历史留痕中的旧话术也按此文案回译。
EXISTING_CUSTOM_COMPLEX_RULE_MESSAGE = (
    "该字段已配置人工规则或复杂规则；确定性规则编译器不会覆盖已有规则，请直接在规则画布中维护该规则。"
)
EXISTING_CUSTOM_COMPLEX_RULE_RECOMMENDATION = (
    "该字段已配置人工规则或复杂规则，确定性规则编译器不会自动覆盖；请在规则画布中直接检查并调整该规则。"
)

from app.services.ontology_mapping.publishing import OntologyMappingPublishingMixin


class OntologyMappingService(OntologyMappingPublishingMixin):
    """本体映射统一服务。"""

    # ==================== 读取 ====================

    async def get_model_json(
        self,
        db: AsyncSession,
        project_id: int,
        ontology_id: Optional[int] = None,
    ) -> Tuple[Optional[OntologyModel], Dict]:
        """获取指定或最新本体模型及其 model_json。"""
        stmt = select(OntologyModel).where(OntologyModel.project_id == project_id)
        if ontology_id is not None:
            stmt = stmt.where(OntologyModel.id == ontology_id)
        else:
            from services.active_ontology import resolve_active_ontology
            ontology = await resolve_active_ontology(db, project_id)
            return (ontology, ontology.model_json or {}) if ontology else (None, {})
        result = await db.execute(stmt.limit(1))
        ontology = result.scalar_one_or_none()
        if not ontology:
            return None, {}
        return ontology, ontology.model_json or {}

    async def list_mapping_definitions(
        self,
        db: AsyncSession,
        project_id: int,
        ontology_id: Optional[int] = None,
    ) -> List[MappingDefinition]:
        """获取所有映射定义，来源为结构化映射表。"""
        from services.ontology_repository import OntologyRepository

        data = await OntologyRepository(db).list_field_mappings(
            project_id=project_id,
            ontology_id=ontology_id,
        )
        return [
            MappingDefinition.model_validate(item)
            for item in (data.get("mapping_definitions") or [])
        ]

    async def get_mapping_definition(
        self,
        db: AsyncSession,
        project_id: int,
        mapping_id: str,
        ontology_id: Optional[int] = None,
    ) -> Optional[MappingDefinition]:
        """获取单条映射定义"""
        defs = await self.list_mapping_definitions(db, project_id, ontology_id)
        for d in defs:
            if d.id == mapping_id:
                return d
        return None

    async def get_mapping_meta(
        self,
        db: AsyncSession,
        project_id: int,
        ontology_id: Optional[int] = None,
    ) -> MappingMeta:
        """获取映射元信息并按统一四态口径重新计算覆盖率。

        已忽略/待确认是已处置状态，不计入 unmapped（缺口）；
        coverage_rate 为已处理率 = (mapped + ignored + unresolved) / total。
        """
        from services.ontology_repository import OntologyRepository

        data = await OntologyRepository(db).list_field_mappings(project_id=project_id, ontology_id=ontology_id)
        definitions = [
            item
            for item in (data.get("mapping_definitions") or [])
            if isinstance(item, dict)
        ]
        ignored_count = sum(
            1 for item in definitions
            if mapping_disposition(item.get("status")) == "ignored"
        )
        unresolved_count = sum(
            1 for item in definitions
            if mapping_disposition(item.get("status")) == "unresolved"
        )
        active_count = sum(
            1 for item in definitions
            if not mapping_definition_is_inactive(item)
        )
        total = len(definitions)
        handled = active_count + ignored_count + unresolved_count
        return MappingMeta(
            total_source_fields=total,
            mapped_fields=active_count,
            ignored_fields=ignored_count,
            unresolved_fields=unresolved_count,
            handled_fields=handled,
            unmapped_fields=max(total - handled, 0),
            coverage_rate=round(handled / total * 100, 1) if total else 0.0,
            version=int((data.get("mapping_meta") or {}).get("version") or 1),
        )

    # ==================== 写入 ====================

    async def save_mapping_definitions(
        self,
        db: AsyncSession,
        project_id: int,
        definitions: List[MappingDefinition],
        updated_by: Optional[str] = None,
        ontology_id: Optional[int] = None,
        *,
        commit_at_end: bool = True,
    ) -> List[MappingDefinition]:
        """批量保存字段映射事实；规则执行语义只保存在可执行映射规则中。"""
        from services.ontology_repository import FieldMappingContractError, OntologyRepository

        raw_list = [item.model_dump(exclude_none=True) for item in definitions]
        # 归一化「中文表名/table_ref → 物理表名」必须在保存这一层做，覆盖所有
        # 写入入口（Harness 工具、规则画布 profile、HTTP upsert），而不是只做在
        # 某个工具适配器里——否则换一个入口又落回中文表名（conv_76a944f58a34 的
        # 7 条 llm_structuring 正是从建模期 semantic profile 入口写入的）。
        raw_list = await self._normalize_mapping_source_tables(
            db, project_id, raw_list
        )
        try:
            result = await OntologyRepository(db).save_field_mappings(
                project_id=project_id,
                ontology_id=ontology_id,
                definitions=raw_list,
                updated_by=updated_by,
            )
        except FieldMappingContractError as exc:
            from services.mapping_write_feedback import mapping_write_issues

            raise FieldMappingContractError(mapping_write_issues(exc.issues, raw_list)) from exc
        resolved_ontology_id = result.get("ontology_id") or ontology_id
        changed_mapping_ids = set(
            self._changed_mapping_definition_ids(
                result.get("previous_mapping_definitions") or [],
                result.get("mapping_definitions") or raw_list,
            )
        )
        changed_mapping_ids.update(result.get("replaced_mapping_keys") or [])
        invalidated = 0
        if resolved_ontology_id and changed_mapping_ids:
            invalidated = await self._retire_executable_rule_versions_batch(
                db,
                project_id=project_id,
                ontology_id=int(resolved_ontology_id),
                mapping_definition_ids=changed_mapping_ids,
                reason="字段映射的来源、目标或语义已变化，需要重新生成并验证可执行映射规则。",
                reason_code="mapping_definition_changed",
                commit=False,
            )
        if not commit_at_end:
            return [MappingDefinition.model_validate(item) for item in (result.get("mapping_definitions") or raw_list)]
        await db.commit()
        try:
            from services.quality_governance_chain import record_field_mapping_contract_success
            from services.quality_report_artifacts import refresh_project_quality_report_artifacts

            await record_field_mapping_contract_success(
                db,
                project_id=project_id,
                definitions=raw_list,
            )
            await refresh_project_quality_report_artifacts(db, project_id=project_id)
        except Exception:
            await db.rollback()
            logger.exception(
                "Failed to refresh quality reports after field mapping save for project %s",
                project_id,
            )
        logger.info(
            "Saved %s field mappings to project %s; invalidated %s rule versions",
            result.get("saved", 0),
            project_id,
            invalidated,
        )
        return [
            MappingDefinition.model_validate(item)
            for item in (result.get("mapping_definitions") or raw_list)
        ]

    async def replace_mapping_definitions(
        self, db: AsyncSession, project_id: int, ontology_id: int,
        definitions: List[MappingDefinition], remove_keys: List[str], *,
        reason: str = "", updated_by: Optional[str] = None,
        commit_at_end: bool = True,
    ) -> Dict[str, Any]:
        """将选中映射的解绑、替换和规则编译放在同一事务中。"""
        from services.modeling_operation_feedback import lock_modeling_write

        try:
            await lock_modeling_write(db, project_id, ontology_id)
            removals = sorted(set(remove_keys) - {item.id for item in definitions})
            deleted = {}
            if removals:
                deleted = await self.delete_mapping_definitions(
                    db, project_id, ontology_id, removals,
                    reason=reason, updated_by=updated_by, commit_at_end=False,
                )
                if deleted["missing_mapping_keys"]:
                    raise ValueError("部分映射已变化，请刷新后重新选择。")
            saved = await self.save_mapping_definitions(
                db, project_id, definitions, updated_by=updated_by, ontology_id=ontology_id,
                commit_at_end=False,
            ) if definitions else []
            active = [item.model_dump(exclude_none=True) for item in saved if not mapping_definition_is_inactive(item)]
            compiled = await self.compile_selected_rule_canvases(
                db, project_id=project_id, ontology_id=ontology_id, definitions=active,
                updated_by=updated_by, commit_at_end=False,
            ) if active else {}
            if rejected := compiled.get("rejected_items"):
                reasons = [str(item.get("message") or item.get("mapping_definition_id")) for item in rejected]
                raise ValueError("映射规则未通过编译：" + "；".join(reasons[:5]))
            if commit_at_end:
                await db.commit()
        except Exception:
            if commit_at_end:
                await db.rollback()
            raise
        return {**deleted, "mapping_definitions": saved, "compile": compiled}

    async def delete_mapping_definitions(
        self,
        db: AsyncSession,
        project_id: int,
        ontology_id: int,
        mapping_keys: List[str],
        *,
        reason: str = "",
        updated_by: Optional[str] = None,
        commit_at_end: bool = True,
    ) -> Dict[str, Any]:
        """删除指定的字段映射事实（按稳定 ``mapping_key``），并 retire 对应可执行规则版本。

        2026-11-07（真机项目 64）：平台此前**没有任何删除映射的能力**——AI 想撤销一条
        错误映射，只能把它覆盖成 `ignored`（语义变成"这个源字段不建模"）或直接删属性
        （破坏性），于是试错无法回滚、报告与事实不符。这里补上唯一的删除入口：
        - 只删**映射事实**，不动源字段、不动本体属性/关系；
        - 同事务 retire 该映射的可执行规则版本（否则会留下指向已删映射的孤儿规则）；
        - 写一条 `ontology_field_mappings.delete` 审计，保留被删快照，可追溯。
        """

        from app.models import AuditLog, OntologyFieldMapping
        from app.time_utils import utc_now

        normalized_keys = sorted({str(item or "").strip() for item in (mapping_keys or []) if str(item or "").strip()})
        if not normalized_keys:
            raise ValueError("mapping_keys 不能为空")

        rows = (
            await db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.ontology_id == int(ontology_id),
                    OntologyFieldMapping.mapping_key.in_(normalized_keys),
                )
            )
        ).scalars().all()
        removed_keys = [str(row.mapping_key or "").strip() for row in rows if row.mapping_key]
        snapshots = [
            {
                "mapping_key": str(row.mapping_key or "").strip(),
                "datasource_id": int(row.datasource_id) if row.datasource_id else None,
                "table_name": str(row.table_name or ""),
                "field_name": str(row.field_name or ""),
                "entity_id": int(row.entity_id) if row.entity_id else None,
                "attribute_id": int(row.attribute_id) if row.attribute_id else None,
                "mapping_type": str(row.mapping_type or ""),
                "status": str(row.status or ""),
            }
            for row in rows
        ]
        for row in rows:
            await db.delete(row)
        await db.flush()

        retired = 0
        if removed_keys:
            retired = await self._retire_executable_rule_versions_batch(
                db,
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                mapping_definition_ids=removed_keys,
                reason=reason or "字段映射已被删除，对应的可执行规则一并失效。",
                reason_code="mapping_definition_deleted",
                commit=False,
            )
        now = utc_now()
        db.add(
            AuditLog(
                action="ontology_field_mappings.delete",
                module="ontology",
                resource_type="ontology_field_mapping",
                resource_id=int(ontology_id),
                old_value={"removed": snapshots},
                new_value={
                    "removed_count": len(snapshots),
                    "retired_rule_versions": retired,
                    "reason": reason,
                    "updated_by": updated_by or "",
                    "deleted_at": now.isoformat(),
                },
            )
        )
        from services.object_relationship_service import refresh_object_relationship_bindings
        from services.ontology_repository import OntologyRepository
        await refresh_object_relationship_bindings(db, project_id=project_id, ontology_id=ontology_id, repository=OntologyRepository(db))
        if commit_at_end:
            await db.commit()
        missing = [key for key in normalized_keys if key not in set(removed_keys)]
        return {
            "removed_count": len(snapshots),
            "removed_mapping_keys": removed_keys,
            "removed": snapshots,
            "missing_mapping_keys": missing,
            "retired_rule_versions": retired,
        }

    async def _normalize_mapping_source_tables(
        self,
        db: AsyncSession,
        project_id: int,
        raw_list: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """把字段映射 ``source.table_name``/``source_fields[].table_name`` 中文别名
        归一化到物理表名（与 ``_executors._normalize_source_table`` 同口径）。

        放在保存层（而非工具适配器层）是为了覆盖所有写入入口：Harness 工具、
        ``save_semantic_extraction_profiles``、HTTP ``upsert_mapping_definitions``。
        无物理索引或解析失败时静默跳过，绝不阻断保存（身份契约校验会兜底报错）。
        """
        if not raw_list:
            return raw_list
        try:
            from services.tools.adapters.ontology import (
                _build_physical_table_index,
                _project_schema_field_index,
                _resolve_physical_table,
            )

            physical_index = _build_physical_table_index(
                await _project_schema_field_index(db, project_id=int(project_id))
            )
        except Exception:
            return raw_list
        if not physical_index:
            return raw_list

        def _resolve(datasource_id: Any, table_name: Any) -> str:
            text = str(table_name or "").strip()
            if not text:
                return text
            physical, _ = _resolve_physical_table(text, physical_index, datasource_id)
            return physical or text

        normalized: List[Dict[str, Any]] = []
        for item in raw_list:
            if not isinstance(item, dict):
                normalized.append(item)
                continue
            changed = False
            result = dict(item)
            source = item.get("source") if isinstance(item.get("source"), dict) else None
            if source:
                source_table = str(source.get("table_name") or "").strip()
                if source_table:
                    physical = _resolve(source.get("datasource_id"), source_table)
                    if physical and physical != source_table:
                        result["source"] = {**source, "table_name": physical}
                        changed = True
            source_fields = item.get("source_fields")
            if isinstance(source_fields, list):
                updated_fields: List[Any] = []
                for field in source_fields:
                    if not isinstance(field, dict):
                        updated_fields.append(field)
                        continue
                    field_table = str(field.get("table_name") or "").strip()
                    if not field_table:
                        updated_fields.append(field)
                        continue
                    field_ds = field.get("datasource_id") or (source or {}).get("datasource_id")
                    physical = _resolve(field_ds, field_table)
                    if physical and physical != field_table:
                        updated_fields.append({**field, "table_name": physical})
                        changed = True
                    else:
                        updated_fields.append(field)
                if changed:
                    result["source_fields"] = updated_fields
            normalized.append(result if changed else item)
        return normalized

    @classmethod
    def _changed_mapping_definition_ids(
        cls,
        previous: List[Any],
        current: List[Any],
    ) -> List[str]:
        previous_by_id = cls._mapping_definition_fingerprints(previous)
        current_by_id = cls._mapping_definition_fingerprints(current)
        return sorted(
            mapping_id
            for mapping_id in set(previous_by_id) | set(current_by_id)
            if previous_by_id.get(mapping_id) != current_by_id.get(mapping_id)
        )

    @classmethod
    def _mapping_definition_fingerprints(cls, definitions: List[Any]) -> Dict[str, str]:
        fingerprints: Dict[str, str] = {}
        for definition in definitions or []:
            if hasattr(definition, "model_dump"):
                raw = definition.model_dump(exclude_none=True)
            elif isinstance(definition, dict):
                raw = dict(definition)
            else:
                continue
            mapping_id = str(raw.get("id") or raw.get("mapping_key") or "").strip()
            if not mapping_id:
                continue
            semantic = raw.get("semantic_mapping") if isinstance(raw.get("semantic_mapping"), dict) else {}
            source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
            target = raw.get("target") if isinstance(raw.get("target"), dict) else {}
            source_fields = raw.get("source_fields") if isinstance(raw.get("source_fields"), list) else []
            fact_payload = {
                "disposition": mapping_disposition(raw.get("status")),
                "scope_suppressed": bool(raw.get("scope_suppressed", False)),
                "source": cls._mapping_source_identity(source),
                "source_fields": [
                    cls._mapping_source_identity(item)
                    for item in source_fields
                    if isinstance(item, dict)
                ],
                "target": {
                    "class_name": str(target.get("class_name") or "").strip(),
                    "attribute_name": str(target.get("attribute_name") or "").strip(),
                    "target_type": str(
                        target.get("target_type_final")
                        or target.get("target_type_draft")
                        or ""
                    ).strip(),
                },
                "mapping_type": str(semantic.get("mapping_type") or "direct").strip().lower(),
                "semantic_extraction_profile": (
                    raw.get("semantic_extraction_profile")
                    if isinstance(raw.get("semantic_extraction_profile"), dict)
                    else {}
                ),
            }
            encoded = json.dumps(
                fact_payload,
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ).encode("utf-8")
            fingerprints[mapping_id] = hashlib.sha256(encoded).hexdigest()
        return fingerprints

    @staticmethod
    def _mapping_source_identity(source: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "datasource_id": source.get("datasource_id"),
            "datasource_type": str(source.get("datasource_type") or "").strip().lower(),
            "table_name": str(source.get("table_name") or source.get("table") or "").strip(),
            "field_name": str(source.get("field_name") or source.get("field") or "").strip(),
        }

    async def ensure_default_rule_canvases(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: Optional[int],

        definitions: List[Dict[str, Any]],
        updated_by: Optional[str] = None,
        commit: bool = True,
    ) -> int:
        """为已保存的简单字段映射维护可执行映射规则。"""
        if not ontology_id:
            return 0
        from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
        from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service
        from app.models import OntologyAttribute
        from services.generated_identity_attribute_contract import is_generated_identity_attribute

        definition_ids = sorted({
            str(item.get("id") or item.get("mapping_key") or "").strip()
            for item in definitions
            if isinstance(item, dict)
            and str(item.get("id") or item.get("mapping_key") or "").strip()
        })
        persisted_mappings = {
            str(item.mapping_key or "").strip(): item
            for item in (
                await db.execute(
                    select(OntologyFieldMapping).where(
                        OntologyFieldMapping.project_id == project_id,
                        OntologyFieldMapping.ontology_id == int(ontology_id),
                        OntologyFieldMapping.mapping_key.in_(definition_ids),
                    )
                )
            ).scalars().all()
        } if definition_ids else {}
        created = 0
        for item in definitions:
            if not isinstance(item, dict):
                continue
            mapping_id = str(item.get("id") or item.get("mapping_key") or "").strip()
            persisted_mapping = persisted_mappings.get(mapping_id)
            if (
                mapping_definition_is_inactive(item)
                or mapping_definition_is_inactive(persisted_mapping)
            ):
                continue
            attribute = await db.get(OntologyAttribute, persisted_mapping.attribute_id) if persisted_mapping and persisted_mapping.attribute_id else None
            generated_identity_target = None
            if is_generated_identity_attribute(attribute):
                generated_identity_target = await mapping_rule_canvas_service._compile_target_ref(
                    db, SimpleNamespace(project_id=project_id, ontology_id=int(ontology_id), mapping_definition_id=mapping_id), [],
                )
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            target = item.get("target") if isinstance(item.get("target"), dict) else {}
            semantic = item.get("semantic_mapping") if isinstance(item.get("semantic_mapping"), dict) else {}
            semantic_extraction_profile = item.get("semantic_extraction_profile") if isinstance(item.get("semantic_extraction_profile"), dict) else {}
            mapping_type = str(semantic.get("mapping_type") or "direct").strip().lower()
            if generated_identity_target:
                mapping_type = "identity"
            if not mapping_id or not source.get("field_name") or not target.get("attribute_name"):
                continue
            if mapping_type not in _SIMPLE_MAPPING_TYPES or semantic_extraction_profile:
                continue
            mapping_type = self._normalize_rule_mapping_for_target(
                mapping_type=mapping_type,
                target=target,
            )
            if not self._mapping_definition_has_complete_source_target(source=source, target=target):
                retired = await self._retire_executable_rule_versions(
                    db,
                    project_id=project_id,
                    ontology_id=int(ontology_id),
                    mapping_definition_id=mapping_id,
                    reason="字段映射定义尚未确认或来源/目标不完整，不能作为数据同步可执行规则。",
                    commit=commit,
                )
                created += retired
                continue
            identity_string_cast_required = False if generated_identity_target else await self._identity_string_cast_required(
                db,
                definition=item,
                target=target,
            )
            payload = self._default_rule_canvas_payload_for_mapping(
                mapping_id=mapping_id,
                mapping_type=mapping_type,
                source=source,
                target=target,
                transform_mapping_type=(
                    "type_cast" if identity_string_cast_required else None
                ),
            )
            if str(payload.get("status") or "").strip().lower() == "draft":
                retired = await self._retire_executable_rule_versions(
                    db,
                    project_id=project_id,
                    ontology_id=int(ontology_id),
                    mapping_definition_id=mapping_id,
                    reason=str(
                        (payload.get("validation_summary") if isinstance(payload.get("validation_summary"), dict) else {}).get("issue")
                        or "映射规则缺少必要执行参数，不能作为数据同步可执行规则。"
                    ),
                    commit=commit,
                )
                if retired:
                    created += retired
                    await mapping_rule_canvas_service.save_rule_canvas(
                        db,
                        project_id=project_id,
                        ontology_id=int(ontology_id),
                        mapping_definition_id=mapping_id,
                        payload=payload,
                        updated_by=updated_by or "mapping_compiler",
                        commit=commit,
                    )
                continue
            existing = (
                await db.execute(
                    select(OntologyMappingRuleVersion).where(
                        OntologyMappingRuleVersion.project_id == project_id,
                        OntologyMappingRuleVersion.ontology_id == int(ontology_id),
                        OntologyMappingRuleVersion.mapping_definition_id == mapping_id,
                        OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                    )
                    .order_by(OntologyMappingRuleVersion.version_no.desc(), OntologyMappingRuleVersion.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if not generated_identity_target and await self._has_custom_ready_rule_canvas(
                db,
                project_id=project_id,
                ontology_id=int(ontology_id),
                mapping_definition_id=mapping_id,
                requested_mapping_type=mapping_type,
            ):
                continue
            if existing and not self._rule_canvas_needs_refresh(
                existing,
                mapping_type=mapping_type,
                target=target,
                identity_string_cast_required=identity_string_cast_required,
                expected_field_name=(generated_identity_target or {}).get("field_name", ""),
                expected_identity_target=generated_identity_target,
            ):
                continue
            await mapping_rule_canvas_service.save_rule_canvas(
                db,
                project_id=project_id,
                ontology_id=int(ontology_id),
                mapping_definition_id=mapping_id,
                payload=payload,
                updated_by=updated_by or "mapping_compiler",
                commit=commit,
            )
            created += 1
        return created

    def _normalize_rule_mapping_for_target(
        self,
        *,
        mapping_type: str,
        target: Dict[str, Any],
    ) -> str:
        del target
        normalized_type = str(mapping_type or "direct").strip().lower()
        return normalized_type

    @staticmethod
    def _target_canonical_type(target: Dict[str, Any]) -> str:
        return canonical_type(
            target.get("target_type_final")
            or target.get("target_type_draft")
            or target.get("canonical_type")
        )

    async def compile_mapping_rule_canvases_for_keys(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_keys: Any,
        updated_by: Optional[str] = None,
        commit_at_end: bool = True,
    ) -> Dict[str, Any]:
        """按 mapping_key 直接确定性编译规则（definition 由服务自己从落库行构建）。

        与 `batch_compile_mapping_rules` 工具的差别：工具侧的 definition 由适配器带
        会话上下文构建；这里是平台内部收尾路径（例如身份规则变更后必须重新生成
        identity 的可执行映射产物），只认落库事实，不依赖调用方拼 definition。
        """

        keys = sorted(
            {
                str(item or "").strip()
                for item in (mapping_keys or [])
                if str(item or "").strip()
            }
        )
        if not keys:
            return {
                "generated_count": 0,
                "unchanged_count": 0,
                "rejected_count": 0,
                "rejected_items": [],
                "generated_items": [],
                "unchanged_items": [],
            }
        from app.models import OntologyAttribute, OntologyEntity

        rows = (
            await db.execute(
                select(OntologyFieldMapping, OntologyEntity, OntologyAttribute)
                .outerjoin(OntologyEntity, OntologyEntity.id == OntologyFieldMapping.entity_id)
                .outerjoin(OntologyAttribute, OntologyAttribute.id == OntologyFieldMapping.attribute_id)
                .where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.ontology_id == int(ontology_id),
                    OntologyFieldMapping.mapping_key.in_(keys),
                )
            )
        ).all()
        definitions: List[Dict[str, Any]] = []
        for mapping, entity, attribute in rows:
            mapping_id = str(mapping.mapping_key or "").strip()
            if not mapping_id:
                continue
            raw = mapping.raw_payload if isinstance(mapping.raw_payload, dict) else {}
            source = dict(raw.get("source") or {}) if isinstance(raw.get("source"), dict) else {}
            source.update(
                {
                    "datasource_id": source.get("datasource_id") or mapping.datasource_id,
                    "table_name": source.get("table_name") or mapping.table_name,
                    "field_name": source.get("field_name") or mapping.field_name,
                }
            )
            target = dict(raw.get("target") or {}) if isinstance(raw.get("target"), dict) else {}
            if entity is not None:
                target["class_name"] = target.get("class_name") or entity.entity_key or entity.name_en
                target["class_alias"] = target.get("class_alias") or entity.name_zh
            if attribute is not None:
                target["attribute_name"] = (
                    target.get("attribute_name") or attribute.attr_key or attribute.name_en
                )
                target["attribute_alias"] = target.get("attribute_alias") or attribute.name_zh
                target["target_type_final"] = attribute.data_type or target.get("target_type_final")
            semantic = dict(raw.get("semantic_mapping") or {}) if isinstance(raw.get("semantic_mapping"), dict) else {}
            semantic["mapping_type"] = str(
                mapping.mapping_type or semantic.get("mapping_type") or "direct"
            ).strip().lower()
            source_fields = [
                dict(item) for item in (raw.get("source_fields") or []) if isinstance(item, dict)
            ] or [dict(source)]
            definitions.append(
                {
                    "id": mapping_id,
                    "status": mapping.status or raw.get("status") or "draft",
                    "source": source,
                    "source_fields": source_fields,
                    "target": target,
                    "semantic_mapping": semantic,
                    "semantic_extraction_profile": raw.get("semantic_extraction_profile") or {},
                    "review": raw.get("review") or {},
                }
            )
        if not definitions:
            return {
                "generated_count": 0,
                "unchanged_count": 0,
                "rejected_count": 0,
                "rejected_items": [],
                "generated_items": [],
                "unchanged_items": [],
            }
        return await self.compile_selected_rule_canvases(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            definitions=definitions,
            updated_by=updated_by,
            commit_at_end=commit_at_end,
        )

    async def compile_selected_rule_canvases(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        definitions: List[Dict[str, Any]],
        updated_by: Optional[str] = None,
        commit_at_end: bool = True,
    ) -> Dict[str, Any]:
        """确定性编译选中字段映射的规则画布（全类型：simple / 结构化复杂 / llm_structuring），单批原子提交。"""
        from sqlalchemy import func

        from app.models import DataSource, OntologyAttribute, OntologyEntity
        from app.models.mapping_rule_canvas import (
            OntologyMappingRuleEdge,
            OntologyMappingRuleNode,
            OntologyMappingRuleValidationRun,
            OntologyMappingRuleVersion,
        )
        from app.services.mapping_rule_canvas_service import (
            MappingRuleCanvasContractError,
            attach_modeling_scope_to_ir,
            mapping_rule_canvas_service,
        )
        from app.time_utils import utc_now
        from services.data_sync_publication_plan import publication_attribute_field_name
        from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
        from services.field_type_contract import validate_mapping_type_contract
        from services.mapping_rule_validation_contract import mapping_ir_requires_dry_run
        from services.generated_identity_attribute_contract import is_generated_identity_attribute
        from services.ontology_modeling_scope import OntologyModelingScopeService
        from services.ontology_workbench_coverage import build_coverage_scope_index

        modeling_scope = await OntologyModelingScopeService(db).resolve_project(
            int(project_id)
        )
        scope_inventory = build_coverage_scope_index(modeling_scope)["source_inventory"]

        generated_items: List[Dict[str, Any]] = []
        unchanged_items: List[Dict[str, Any]] = []
        rejected_items: List[Dict[str, Any]] = []
        definition_by_id = {
            str(item.get("id") or item.get("mapping_key") or "").strip(): item
            for item in definitions
            if isinstance(item, dict)
            and str(item.get("id") or item.get("mapping_key") or "").strip()
        }
        mapping_ids = list(definition_by_id)
        if mapping_ids:
            bind = db.get_bind()
            if getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
                await db.execute(select(func.pg_advisory_xact_lock(70125, int(ontology_id))))

        mapping_rows = (
            await db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.ontology_id == ontology_id,
                    OntologyFieldMapping.mapping_key.in_(mapping_ids),
                )
            )
        ).scalars().all() if mapping_ids else []
        mappings_by_id = {
            str(item.mapping_key or "").strip(): item for item in mapping_rows
        }

        attribute_ids = {int(item.attribute_id) for item in mapping_rows if item.attribute_id}
        entity_ids = {int(item.entity_id) for item in mapping_rows if item.entity_id}
        attributes_by_id = {
            int(item.id): item
            for item in (
                await db.execute(select(OntologyAttribute).where(OntologyAttribute.id.in_(attribute_ids)))
            ).scalars().all()
        } if attribute_ids else {}
        entities_by_id = {
            int(item.id): item
            for item in (
                await db.execute(select(OntologyEntity).where(OntologyEntity.id.in_(entity_ids)))
            ).scalars().all()
        } if entity_ids else {}
        generated_identity_targets: Dict[str, Dict[str, Any]] = {}
        generated_identity_target_errors: Dict[str, Dict[str, Any]] = {}
        for mapping in mapping_rows:
            if mapping_definition_is_inactive(mapping):
                continue
            attribute = attributes_by_id.get(int(mapping.attribute_id or 0))
            if not is_generated_identity_attribute(attribute):
                continue
            try:
                generated_identity_targets[mapping.mapping_key] = await mapping_rule_canvas_service._compile_target_ref(
                    db, SimpleNamespace(project_id=project_id, ontology_id=ontology_id,
                                        mapping_definition_id=mapping.mapping_key), [],
                )
            except MappingRuleCanvasContractError as error:
                generated_identity_target_errors[mapping.mapping_key] = {
                    "reason_code": "generated_identity_target_invalid", "message": str(error),
                }

        from services.mapping_source_coherence import mapping_source_write_issues
        from services.ontology_repository import OntologyRepository

        repository = OntologyRepository(db)
        source_classes = [{
            "entity_key": entity.entity_key,
            "identity_rule": repository._bound_entity_identity_rule(entity),
            "source_refs": entity.source_refs,
        } for entity in entities_by_id.values()]
        project_schemas = (await db.execute(select(TableSchema).join(
            DataSource, DataSource.id == TableSchema.data_source_id,
        ).where(DataSource.project_id == project_id))).scalars().all() if source_classes else []
        datasource_ids = {
            int(item.datasource_id) for item in mapping_rows if item.datasource_id
        }
        schema_rows = (
            await db.execute(select(TableSchema).where(TableSchema.data_source_id.in_(datasource_ids)))
        ).scalars().all() if datasource_ids else []
        datasource_types = {
            int(datasource_id): str(datasource_type or "").strip().lower()
            for datasource_id, datasource_type in (
                await db.execute(
                    select(DataSource.id, DataSource.type).where(DataSource.id.in_(datasource_ids))
                )
            ).all()
        } if datasource_ids else {}
        schemas_by_alias: Dict[tuple[int, str], List[TableSchema]] = {}
        for schema in schema_rows:
            datasource_id = int(schema.data_source_id or 0)
            for alias in mapping_rule_canvas_service._schema_aliases(schema):
                schemas_by_alias.setdefault((datasource_id, alias), []).append(schema)

        # 编译前的确定性来源修复（2026-09-17 用户口径：解决失败，而不是把失败记成阻断）：
        # 字段名风格不一致 → 同表改绑；字段在**同一数据源**的另一张表里唯一命中 → 跨表改绑；
        # 字段在该数据源里完全不存在 → 这条映射已失效，标记 unresolved（待确认、非阻断），
        # 编译按设计跳过；字段在但缺类型依据 → 从已物化行回填依据。跨数据源不猜。
        from services.mapping_source_repair import repair_mapping_source_refs

        source_repairs = await repair_mapping_source_refs(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            mappings=mapping_rows,
        )
        if source_repairs:
            # 修复已写库：让规范定义与本地缓存同步（否则校验仍按旧引用判失败）。
            for mapping_id, repair in source_repairs.items():
                if repair.get("action") != "rebound":
                    continue
                definition = definition_by_id.get(mapping_id)
                if isinstance(definition, dict) and isinstance(definition.get("source"), dict):
                    definition["source"] = {
                        **definition["source"],
                        "table_name": repair.get("table_name"),
                        "field_name": repair.get("field_name"),
                    }
            await db.flush()

        source_issues_by_mapping = {
            issue["mapping_definition_id"]: issue
            for issue in mapping_source_write_issues({"classes": source_classes}, {"rules": [
                {
                    "mapping_definition_id": row.mapping_key,
                    "mapping_ir": {
                        "target_ref": {"entity_key": entities_by_id[row.entity_id].entity_key,
                                       "attribute_key": getattr(attributes_by_id.get(row.attribute_id), "attr_key", "")},
                        "source_refs": [{**((row.raw_payload or {}).get("source") or {}),
                                         "datasource_id": row.datasource_id, "table_name": row.table_name}],
                    },
                }
                for row in mapping_rows
                if row.entity_id in entities_by_id and not mapping_definition_is_inactive(row)
                and row.mapping_key not in generated_identity_targets
            ]}, project_schemas)
        }

        # 编译前的**类型契约自愈**（2026-10-11 用户拍板，默认开）：
        # 「属性类型 ≠ 已确认的源字段类型依据」是纯技术性不一致（不涉及业务语义/字段名/关系/身份），
        # 与其记成阻断再让用户逐条改，不如按源字段类型依据把列/属性类型对齐后继续编译；
        # 每次自愈写审计（可回滚），并把同因的历史留痕收口（避免"改了也不消失"）。
        # 依据不 confirmed 的列**不猜**：留给阻断与 AI 复核（函数内部自己跳过并计数）。
        from services.type_contract_self_heal import heal_type_contract_mismatches

        type_heals = await heal_type_contract_mismatches(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id) if ontology_id else None,
            mappings=mapping_rows,
            attributes_by_id=attributes_by_id,
            schemas_by_alias=schemas_by_alias,
            datasource_types=datasource_types,
        )
        if type_heals.get("healed_count"):
            await db.flush()

        # 在类型自愈之后刷新观测证据，不借画像重算修改属性类型。
        from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY, ensure_local_source_type_profiles_for_refs

        profile_refs = set()
        for mapping in mapping_rows:
            if mapping_definition_is_inactive(mapping):
                continue
            for source in mapping_rule_canvas_service._mapping_source_fields(mapping):
                source_id = int(source.get('datasource_id') or 0)
                table_alias = str(source.get('table_name') or '').strip().casefold()
                matches = schemas_by_alias.get((source_id, table_alias), [])
                if len(matches) == 1 and (getattr(matches[0], 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY) is True:
                    profile_refs.add((source_id, matches[0].table_name))
        await ensure_local_source_type_profiles_for_refs(db, refs=profile_refs)

        versions = (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_ids),
                )
                .order_by(
                    OntologyMappingRuleVersion.mapping_definition_id.asc(),
                    OntologyMappingRuleVersion.version_no.desc(),
                    OntologyMappingRuleVersion.id.desc(),
                )
            )
        ).scalars().all() if mapping_ids else []
        versions_by_mapping_id: Dict[str, List[OntologyMappingRuleVersion]] = {}
        for version in versions:
            versions_by_mapping_id.setdefault(version.mapping_definition_id, []).append(version)

        def schema_evidence(mapping: OntologyFieldMapping) -> tuple[Any, str, str]:
            sources = mapping_rule_canvas_service._mapping_source_fields(mapping)
            if not sources:
                return None, "", ""
            source = sources[0]
            datasource_id = int(source.get("datasource_id") or 0)
            table_name = str(source.get("table_name") or "").strip()
            field_name = str(source.get("field_name") or "").strip()
            candidates = schemas_by_alias.get((datasource_id, table_name.casefold()), [])
            if len(candidates) != 1:
                return None, datasource_types.get(datasource_id, ""), ""
            columns = [
                column
                for column in (candidates[0].columns or [])
                if isinstance(column, dict)
                and field_name.casefold()
                in mapping_rule_canvas_service._column_aliases(column)
            ]
            if len(columns) != 1:
                return None, datasource_types.get(datasource_id, ""), ""
            evidence = columns[0].get("type_evidence") or columns[0].get("field_type_evidence")
            declared_type = columns[0].get("type") or columns[0].get("declared_type") or ""
            datasource_type = datasource_types.get(datasource_id, "")
            if not (
                isinstance(evidence, dict)
                and evidence.get("contract") == TYPE_EVIDENCE_CONTRACT
            ):
                from services.datasource_types import (
                    DOCUMENT_SOURCE_TYPES,
                    LOCAL_STRUCTURED_SOURCE_TYPES,
                )
                from services.declared_source_type_evidence import (
                    build_declared_source_evidence,
                )

                normalized_type = str(datasource_type or "").strip().lower()
                if (
                    normalized_type
                    and normalized_type not in LOCAL_STRUCTURED_SOURCE_TYPES
                    and normalized_type not in DOCUMENT_SOURCE_TYPES
                ):
                    # 在线关系型/API 源：DDL 声明类型就是类型依据（不产出 field_type_evidence）
                    evidence = build_declared_source_evidence(
                        columns[0],
                        datasource_type=normalized_type,
                    )
            return (
                evidence if isinstance(evidence, dict) else None,
                datasource_type,
                declared_type,
            )

        def type_contract_issue(
            mapping: OntologyFieldMapping,
            *,
            mapping_type: str,
            target_type: Any,
            explicit_transform_types: List[str],
        ) -> Optional[Dict[str, Any]]:
            for source_index, source in enumerate(
                mapping_rule_canvas_service._mapping_source_fields(mapping)
            ):
                datasource_id = int(source.get("datasource_id") or 0)
                table_name = str(source.get("table_name") or "").strip()
                field_name = str(source.get("field_name") or "").strip()
                candidates = schemas_by_alias.get((datasource_id, table_name.casefold()), [])
                columns = [
                    column
                    for column in ((candidates[0].columns or []) if len(candidates) == 1 else [])
                    if isinstance(column, dict)
                    and field_name.casefold()
                    in mapping_rule_canvas_service._column_aliases(column)
                ]
                evidence = (
                    columns[0].get("type_evidence") or columns[0].get("field_type_evidence")
                    if len(columns) == 1
                    else None
                )
                if (
                    len(columns) == 1
                    and not (
                        isinstance(evidence, dict)
                        and evidence.get("contract") == TYPE_EVIDENCE_CONTRACT
                    )
                ):
                    from services.datasource_types import (
                        DOCUMENT_SOURCE_TYPES,
                        LOCAL_STRUCTURED_SOURCE_TYPES,
                    )
                    from services.declared_source_type_evidence import (
                        build_declared_source_evidence,
                    )

                    normalized_ds_type = str(
                        datasource_types.get(datasource_id) or ""
                    ).strip().lower()
                    if (
                        normalized_ds_type
                        and normalized_ds_type not in LOCAL_STRUCTURED_SOURCE_TYPES
                        and normalized_ds_type not in DOCUMENT_SOURCE_TYPES
                    ):
                        evidence = build_declared_source_evidence(
                            columns[0],
                            datasource_type=normalized_ds_type,
                        )
                if not isinstance(evidence, dict) or evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
                    # 表/字段定位不到 vs 字段在但缺类型依据：交给 field_type_contract 的唯一实现
                    # 判定（2026-09-17 修，见 SOURCE_FIELD_NOT_FOUND_CODE 注释）。
                    lookup_issue = source_field_contract_issue(
                        datasource_type=datasource_types.get(datasource_id),
                        datasource_id=datasource_id,
                        requested_table_name=table_name,
                        requested_field_name=field_name,
                        resolved_table_name=(
                            candidates[0].table_name if len(candidates) == 1 else ""
                        ),
                        table_found=len(candidates) == 1,
                        column_found=len(columns) == 1,
                        evidence=evidence,
                        mapping_key=mapping.mapping_key,
                        source_path=(
                            "source" if source_index == 0 else f"source_fields[{source_index - 1}]"
                        ),
                    )
                    if lookup_issue:
                        return {
                            "reason_code": lookup_issue["code"],
                            "message": lookup_issue["message"],
                            "source_index": source_index,
                        }
                    continue
                issue = validate_mapping_type_contract(
                    source_evidence=evidence,
                    source_kind=datasource_types.get(datasource_id),
                    target_type=target_type,
                    mapping_type=mapping_type,
                    explicit_transform_types=explicit_transform_types,
                    allow_implicit_identity_string_cast=(
                        mapping_type == "identity"
                        and len(mapping_rule_canvas_service._mapping_source_fields(mapping)) > 1
                    ),
                    allow_numeric_identity_component=(
                        mapping_type == "identity"
                        and len(mapping_rule_canvas_service._mapping_source_fields(mapping)) > 1
                    ),
                    allow_generated_identity_component=mapping.mapping_key in generated_identity_targets,
                )
                if issue:
                    return {
                        "reason_code": str(issue.get("code") or "mapping_type_contract_failed"),
                        "message": str(issue.get("message") or "字段类型与简单映射规则不兼容。"),
                        "source_index": source_index,
                    }
            return None

        pending_versions: List[
            tuple[
                OntologyMappingRuleVersion,
                List[Dict[str, Any]],
                List[Dict[str, Any]],
                OntologyFieldMapping,
            ]
        ] = []
        now = utc_now()
        for definition in definitions:
            if not isinstance(definition, dict):
                continue
            mapping_id = str(definition.get("id") or definition.get("mapping_key") or "").strip()
            mapping = mappings_by_id.get(mapping_id)
            source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
            target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
            semantic = definition.get("semantic_mapping") if isinstance(definition.get("semantic_mapping"), dict) else {}
            mapping_type = str(semantic.get("mapping_type") or "direct").strip().lower()
            generated_identity_target = generated_identity_targets.get(mapping_id)
            if generated_identity_target:
                mapping_type = "identity"

            rejection: Optional[Dict[str, Any]] = None
            if mapping_id in source_issues_by_mapping:
                issue = source_issues_by_mapping[mapping_id]
                rejection = {"reason_code": issue["code"], "message": f"{issue['reason']} {issue['recommendation']}"}
            elif mapping_id in generated_identity_target_errors:
                rejection = generated_identity_target_errors[mapping_id]
            elif not mapping_id:
                rejection = {"reason_code": "missing_mapping_definition_id", "message": "缺少稳定字段映射 ID。"}
            elif mapping is None:
                rejection = {"reason_code": "mapping_definition_not_found", "message": "字段映射不存在或不属于当前项目本体。"}
            elif (
                isinstance(mapping.raw_payload, dict)
                and isinstance(mapping.raw_payload.get("source_repair"), dict)
                and mapping.raw_payload["source_repair"].get("action") == "retired"
            ):
                # 编译前来源修复已判定：该映射的来源字段在数据源里已不存在（自动下线为
                # unresolved）。这是系统确定性处理的结果，不是编译失败——按 inactive 同口径
                # 跳过，不写阻断留痕，并顺手关闭同键历史留痕（2026-09-17）。
                rejection = {
                    "reason_code": SOURCE_FIELD_RETIRED_CODE,
                    "message": "该映射的来源字段在数据源里已不存在，已自动下线为待确认，不参与本次编译。",
                }
            elif mapping_definition_is_inactive(definition) or mapping_definition_is_inactive(mapping):
                rejection = {"reason_code": "inactive_mapping", "message": "该字段的映射已标记为忽略，不参与本次编译。"}
            elif not self._mapping_definition_has_complete_source_target(source=source, target=target):
                rejection = {"reason_code": "incomplete_source_or_target", "message": "来源字段或目标本体属性不完整。"}
            elif mapping_type not in _SIMPLE_MAPPING_TYPES and mapping_type not in _STRUCTURED_TRANSFORM_TYPES and mapping_type not in {"llm_structuring", "compound"}:
                rejection = {"reason_code": "unsupported_mapping_type", "message": "该映射类型必须由规则画布生成可执行映射规则。"}
            elif mapping_type == "llm_structuring" and not (
                isinstance(definition.get("semantic_extraction_profile"), dict)
                and definition.get("semantic_extraction_profile")
            ):
                rejection = {"reason_code": "semantic_extraction_required", "message": "该映射包含语义抽取画像，必须生成复杂规则画布。"}
            elif mapping_type in _STRUCTURED_TRANSFORM_TYPES and self._deterministic_transform_params(mapping_type, semantic) is None:
                rejection = {
                    "reason_code": "missing_structured_params",
                    "message": "该复杂映射类型缺少结构化参数；请在上游字段映射阶段补齐意向（枚举映射表/查表/表达式/分隔符等），或在规则画布中人工维护该规则。",
                }
            source_fields = definition.get("source_fields") if isinstance(definition.get("source_fields"), list) else []
            unique_sources = {
                (
                    item.get("datasource_id") or source.get("datasource_id"),
                    str(item.get("table_name") or source.get("table_name") or "").strip().lower(),
                    str(item.get("field_name") or "").strip().lower(),
                )
                for item in source_fields
                if isinstance(item, dict) and str(item.get("field_name") or "").strip()
            }
            if rejection is None and mapping_type == "direct" and len(unique_sources) > 1:
                rejection = {"reason_code": "multiple_source_fields", "message": "直接映射包含多个来源字段，必须使用复杂规则画布。"}
            target_type = (
                (attributes_by_id.get(int(mapping.attribute_id)).data_type if mapping and mapping.attribute_id and attributes_by_id.get(int(mapping.attribute_id)) else None)
                or target.get("target_type_final")
                or target.get("target_type_draft")
            )
            if generated_identity_target:
                target_type = "string"
            if target_type:
                target = {
                    **target,
                    "target_type_final": target_type,
                }
            evidence, source_kind, declared_column_type = (
                schema_evidence(mapping)
                if rejection is None and mapping is not None
                else (None, "", "")
            )
            if rejection is None and mapping is not None and mapping_type == "direct":
                derived_mapping_type = recommended_simple_mapping_type(
                    source_evidence=evidence,
                    source_kind=source_kind,
                    target_type=target_type,
                    requested_mapping_type=mapping_type,
                )
                if derived_mapping_type:
                    mapping_type = derived_mapping_type
                    # 自动生成的 direct 行被确定性层判定需要转换（如 int 0/1 → boolean
                    # 的 type_cast）：同步修正落库映射本身，否则页面/映射清单仍显示
                    # "直接映射"、属性弹框仍报"类型对不上"（2026-10-19 项目 577）。
                    raw_payload = mapping.raw_payload if isinstance(mapping.raw_payload, dict) else {}
                    semantic_mapping = (
                        raw_payload.get("semantic_mapping")
                        if isinstance(raw_payload.get("semantic_mapping"), dict)
                        else {}
                    )
                    is_auto_mapping = (
                        str(semantic_mapping.get("source_lineage_type") or "").strip()
                        == "attribute_source_field_refs"
                    )
                    if (
                        is_auto_mapping
                        and not mapping_definition_is_inactive(mapping)
                        and str(mapping.mapping_type or "").strip().lower() != mapping_type
                    ):
                        patched_payload = dict(raw_payload)
                        patched_semantic = dict(semantic_mapping)
                        patched_semantic["mapping_type"] = mapping_type
                        patched_payload["semantic_mapping"] = patched_semantic
                        source_payload = (
                            patched_payload.get("source")
                            if isinstance(patched_payload.get("source"), dict)
                            else {}
                        )
                        if source_payload:
                            patched_source = dict(source_payload)
                            declared_type = str(declared_column_type or "").strip()
                            if declared_type:
                                patched_source["field_type"] = declared_type
                            patched_payload["source"] = patched_source
                            if isinstance(patched_payload.get("source_fields"), list):
                                patched_payload["source_fields"] = [
                                    {
                                        **item,
                                        **({"field_type": declared_type} if declared_type else {}),
                                    }
                                    if isinstance(item, dict)
                                    else item
                                    for item in patched_payload["source_fields"]
                                ]
                        audit = (
                            patched_payload.get("audit")
                            if isinstance(patched_payload.get("audit"), dict)
                            else {}
                        )
                        patched_payload["audit"] = {
                            **audit,
                            "updated_by": "auto_type_derivation",
                        }
                        mapping.mapping_type = mapping_type
                        mapping.raw_payload = patched_payload
            if rejection is None and mapping_type == "type_cast" and not canonical_type(target_type):
                rejection = {"reason_code": "missing_target_type", "message": "类型转换缺少目标属性的规范类型。"}

            prior_versions = versions_by_mapping_id.get(mapping_id, [])
            if rejection is None:
                for prior in prior_versions[:5]:
                    if str(prior.status or "").strip().lower() not in {"ready", "published"}:
                        continue
                    prior_ir = prior.ir_snapshot if isinstance(prior.ir_snapshot, dict) else {}
                    prior_mapping_ir = prior_ir.get("mapping_ir") if isinstance(prior_ir.get("mapping_ir"), dict) else {}
                    prior_type = str(prior.mapping_type or prior_mapping_ir.get("mapping_type") or "").strip().lower()
                    prior_graph = prior.graph_snapshot if isinstance(prior.graph_snapshot, dict) else {}
                    if prior_graph.get("generated_by") != "default_mapping_compiler" and not generated_identity_target:
                        rejection = {"reason_code": "existing_custom_complex_rule", "message": EXISTING_CUSTOM_COMPLEX_RULE_MESSAGE}
                        break
                    # A default-generated rule is derived from the current
                    # source evidence.  When that evidence changes the simple
                    # mapping type (for example direct -> date_format), it
                    # must be regenerated; only non-default canvases are
                    # protected from automatic replacement.
            if rejection is not None:
                rejected_items.append({"mapping_definition_id": mapping_id, **rejection})
                continue

            identity_cast_required = False
            if not generated_identity_target and mapping_type == "identity" and canonical_governance_type(target_type) in {"varchar", "text"}:
                identity_cast_required = bool(
                    identity_string_cast_eligible(
                        evidence,
                        target_type=target_type,
                        declared_source_type=declared_column_type,
                    )
                )
            transform_params = None
            if mapping_type == "date_format":
                # 语义层 input_format/output_format 直接作为节点参数（excel 序列是特例兜底）
                date_params = {}
                if isinstance(evidence, dict) and evidence.get("excel_serial_candidate") is True:
                    date_params["source_format"] = "excel_serial"
                if semantic.get("input_format"):
                    date_params["input_format"] = str(semantic.get("input_format")).strip()
                if semantic.get("output_format"):
                    date_params["output_format"] = str(semantic.get("output_format")).strip()
                transform_params = date_params or None
            elif mapping_type == "null_normalize":
                if semantic.get("empty_values"):
                    transform_params = {"empty_values": str(semantic.get("empty_values")).strip()}
            compound_steps = None
            compound_sources = []
            if mapping_type == "compound":
                from services.compound_mapping import normalize_compound_steps

                compound_sources = mapping_rule_canvas_service._mapping_source_fields(mapping)
                try:
                    compound_steps = normalize_compound_steps(
                        semantic.get("steps"), extraction_profile=definition.get("semantic_extraction_profile"),
                        sources=compound_sources,
                    )
                except ValueError as exc:
                    rejected_items.append({"mapping_definition_id": mapping_id,
                                           "reason_code": "invalid_compound_steps", "message": str(exc)})
                    continue
            transform_mapping_type = "type_cast" if identity_cast_required else None
            transform_node = None
            if mapping_type == "llm_structuring":
                transform_node = self._default_llm_structuring_node(
                    semantic_extraction_profile=definition.get("semantic_extraction_profile") or {},
                    source=source,
                )
            elif mapping_type in _STRUCTURED_TRANSFORM_TYPES:
                transform_mapping_type = mapping_type
                transform_params = self._deterministic_transform_params(mapping_type, semantic)
            lookup_sources = []
            if (transform_params and _STRUCTURED_NODE_SUBTYPE.get(mapping_type, mapping_type) == "lookup_map"
                    and transform_params.get("cardinality") in ("one", "many")):
                lookup_sources = mapping_rule_canvas_service._mapping_source_fields(mapping)
                transform_params.pop("driver_fields", None)
                if len(lookup_sources) > 1:
                    transform_params["fields"] = [{"table_name": ref["table_name"], "field_name": ref["field_name"]}
                                                  for ref in lookup_sources]
            payload = self._default_rule_canvas_payload_for_mapping(
                mapping_id=mapping_id,
                mapping_type=mapping_type,
                source=source,
                target=target,
                transform_mapping_type=transform_mapping_type,
                transform_params=transform_params,
                transform_node=transform_node,
            )
            ordered_source_fields = lookup_sources or compound_sources
            if len(lookup_sources) > 1:
                payload["nodes"][0]["source_ref"]["fields"] = lookup_sources
            if compound_steps:
                if len(compound_sources) > 1:
                    payload["nodes"][0]["source_ref"]["fields"] = compound_sources
                transforms = [
                    {"node_key": f"step_{index}", "node_type": "transform", "node_subtype": step["type"],
                     "title": step["type"], "params": step["params"]}
                    for index, step in enumerate(compound_steps, 1)
                ]
                if compound_steps[0]["type"] == "llm_structuring":
                    extraction_node = self._default_llm_structuring_node(
                        semantic_extraction_profile=definition.get("semantic_extraction_profile") or {},
                        source=source,
                    )
                    if extraction_node is None:
                        rejected_items.append({"mapping_definition_id": mapping_id,
                                               "reason_code": "invalid_compound_steps",
                                               "message": "无法生成首步文本抽取节点，请核对抽取配置。"})
                        continue
                    transforms[0] = {**extraction_node, "node_key": "step_1"}
                payload["nodes"][1:1] = transforms
                keys = [node["node_key"] for node in payload["nodes"]]
                payload["edges"] = [
                    {"edge_key": f"{left}-{right}", "source_node_key": left,
                     "target_node_key": right, "edge_type": "main"}
                    for left, right in zip(keys, keys[1:])
                ]
            nodes = mapping_rule_canvas_service._normalize_nodes(payload)
            edges = mapping_rule_canvas_service._normalize_edges(payload)
            mapping_rule_canvas_service._bind_input_sources_to_mapping_definition(nodes, mapping)
            effective_mapping_type = mapping_rule_canvas_service._effective_mapping_type(
                mapping,
                mapping_type,
                nodes,
            )
            explicit_transform_types = [
                str(node.get("node_subtype") or "").strip().lower()
                for node in nodes
                if str(node.get("node_type") or "").strip().lower() == "transform"
                and node.get("enabled", True) is not False
            ]
            issue = type_contract_issue(
                mapping,
                mapping_type=effective_mapping_type,
                target_type=target_type,
                explicit_transform_types=explicit_transform_types,
            )
            if issue:
                rejected_items.append({"mapping_definition_id": mapping_id, **issue})
                continue
            try:
                mapping_rule_canvas_service.validate_rule_canvas_executable_contract(
                    nodes=nodes,
                    edges=edges,
                    status="ready",
                )
            except MappingRuleCanvasContractError as exc:
                rejected_items.append({
                    "mapping_definition_id": mapping_id,
                    "reason_code": "simple_rule_contract_failed",
                    "message": str(exc),
                })
                continue

            entity = entities_by_id.get(int(mapping.entity_id)) if mapping.entity_id else None
            attribute = attributes_by_id.get(int(mapping.attribute_id)) if mapping.attribute_id else None
            # L0/L2 契约：物理字段名的唯一来源是属性技术键 attr_key。
            # 展示名 name_en 只能在缺少任何技术键时作为遗留回退。
            expected_field_name = publication_attribute_field_name({
                "attr_key": attribute.attr_key if attribute else target.get("attribute_name"),
                "field_name": target.get("field_name"),
                "name_en": attribute.name_en if attribute else None,
            })
            latest = prior_versions[0] if prior_versions else None
            latest_ir = latest.ir_snapshot if latest and isinstance(latest.ir_snapshot, dict) else {}
            latest_mapping_ir = latest_ir.get("mapping_ir") if isinstance(latest_ir.get("mapping_ir"), dict) else {}
            # Renaming a source field can leave type, target and transform steps
            # identical while the old IR still points to the former source column.
            # Generated identity targets have their own source-reference comparison.
            expected_source_refs = None if generated_identity_target else [{
                "datasource_id": ref.get("datasource_id"),
                "table_name": ref.get("table_name") or "",
                "field_name": ref.get("field_name") or "",
            } for ref in (ordered_source_fields if len(ordered_source_fields) > 1 else [source])]
            if (
                latest
                and str(latest.status or "").strip().lower() in {"ready", "published"}
                and latest_mapping_ir
                and not self._rule_canvas_needs_refresh(
                    latest,
                    mapping_type=effective_mapping_type,
                    target=target,
                    identity_string_cast_required=identity_cast_required,
                    expected_transform_params=transform_params,
                    expected_compound_steps=compound_steps,
                    expected_compound_sources=ordered_source_fields if len(ordered_source_fields) > 1 else None,
                    expected_field_name=expected_field_name,
                    expected_identity_target=generated_identity_target,
                    expected_source_refs=expected_source_refs,
                )
            ):
                unchanged_items.append({
                    "mapping_definition_id": mapping_id,
                    "mapping_type": str(latest.mapping_type or latest_mapping_ir.get("mapping_type") or "direct"),
                    "rule_version_id": latest.id,
                    "version_no": latest.version_no,
                    "status": latest.status,
                })
                continue

            target_ref = {
                "entity_key": target.get("class_name") or (entity.entity_key if entity else ""),
                "entity_name": target.get("class_alias") or (entity.name_zh if entity else ""),
                "attribute_key": target.get("attribute_name") or (attribute.attr_key if attribute else ""),
                "attribute_name": target.get("attribute_alias") or (attribute.name_zh if attribute else ""),
                "field_name": expected_field_name,
                "canonical_type": mapping_rule_canvas_service._canonical_type(target_type),
            }
            source_refs = [{
                "datasource_id": ref.get("datasource_id"),
                "datasource_name": ref.get("datasource_name") or "",
                "table_name": ref.get("table_name") or "",
                "field_name": ref.get("field_name") or "",
            } for ref in (ordered_source_fields if len(ordered_source_fields) > 1 else [source])]
            execution_plan = []
            for node in nodes:
                if str(node.get("node_type") or "").strip().lower() != "transform" or node.get("enabled", True) is False:
                    continue
                step = {
                    "node_key": node.get("node_key"),
                    "type": node.get("node_subtype") or "transform",
                    "title": node.get("title") or node.get("node_key"),
                    "description": node.get("description") or "",
                    "params": dict(node.get("params") or {}),
                }
                if str(node.get("node_subtype") or "").strip().lower() == "llm_structuring":
                    # 与映射画布保存路径同口径：确定性编译 llm_structuring 运行时契约
                    # （runtime_contract/retry_policy/rate_limit_policy/cost_policy/
                    # automation_policy 等默认值），否则 mapping_ir_contract_issues 会以
                    # 「params 必须为空 / runtime_contract 非标准」拒绝，llm_structuring
                    # 批量编译永远产不出可执行规则。
                    compiled_step = mapping_rule_canvas_service._compile_llm_structuring_step(
                        SimpleNamespace(params=node.get("params") or {}),
                        input_refs=None,
                        target_ref=target_ref,
                    )
                    step.update(compiled_step)
                execution_plan.append(step)
            if generated_identity_target:
                target_ref = generated_identity_target
                source_refs = mapping_rule_canvas_service._identity_attribute_source_refs(target_ref)[:1]
                execution_plan = mapping_rule_canvas_service._compile_execution_plan([], [], target_ref=target_ref)
                effective_mapping_type = "identity"
            version_no = max([int(item.version_no or 0) for item in prior_versions] or [0]) + 1
            mapping_ir = {
                "mapping_definition_id": mapping_id,
                "version": version_no,
                "status": "ready",
                "mapping_type": effective_mapping_type,
                "summary": str(payload.get("summary") or ""),
                "source_refs": source_refs,
                "target_ref": target_ref,
                "execution_plan": execution_plan,
                "conditions": [],
                "error_policy": {"on_failure": "quarantine"},
                "validation_policy": {
                    "required_before_publish": mapping_ir_requires_dry_run({
                        "mapping_type": effective_mapping_type,
                        "execution_plan": execution_plan,
                    }),
                },
                "graph_snapshot": dict(payload.get("graph_snapshot") or {}),
            }
            mapping_ir = attach_modeling_scope_to_ir(
                mapping_ir,
                scope_hash=modeling_scope.scope_hash,
                revision=modeling_scope.revision,
                summary={
                    "included_field_count": scope_inventory["in_scope_field_count"],
                    "excluded_field_count": scope_inventory["excluded_field_count"],
                },
            )
            ir_issues = mapping_rule_canvas_service.mapping_ir_contract_issues(mapping_ir)
            if ir_issues:
                rejected_items.append({
                    "mapping_definition_id": mapping_id,
                    "reason_code": "compiler_did_not_produce_ready_rule",
                    "message": "；".join(str(item.get("message") or "可执行映射规则不完整") for item in ir_issues),
                })
                continue
            version = OntologyMappingRuleVersion(
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_id,
                version_no=version_no,
                status="ready",
                summary=str(payload.get("summary") or ""),
                mapping_type=effective_mapping_type,
                graph_snapshot=dict(payload.get("graph_snapshot") or {}),
                ir_snapshot={},
                validation_summary={},
                created_by=updated_by or "mapping_simple_compiler",
                created_at=now,
                updated_at=now,
            )
            version.ir_snapshot = mapping_rule_canvas_service._compiled_ir_snapshot(
                version=version,
                nodes=nodes,
                edges=edges,
                mapping_ir=mapping_ir,
                compiled_at=now,
                compiled_by=updated_by or "mapping_simple_compiler",
            )
            raw_payload = dict(mapping.raw_payload or {})
            raw_semantic = dict(raw_payload.get("semantic_mapping") or {})
            raw_semantic["mapping_type"] = effective_mapping_type
            raw_payload["semantic_mapping"] = raw_semantic
            # 只有类型不再是 llm_structuring 时才摘掉文本结构化契约。此处原先无条件 pop：
            # 编译 llm_structuring 规则（含自动编译）会把已保存的 semantic_extraction_profile
            # 静默删掉，随后字段映射被质检判成「llm_structuring 缺少完整契约」——
            # 2026-09-16 工具保存路径恢复自动编译后实测的数据丢失。
            if effective_mapping_type != "llm_structuring" and not (
                compound_steps and compound_steps[0]["type"] == "llm_structuring"
            ):
                raw_payload.pop("semantic_extraction_profile", None)
            mapping.mapping_type = effective_mapping_type
            mapping.raw_payload = raw_payload
            mapping.updated_at = now
            db.add(version)
            pending_versions.append(
                (version, nodes, edges, mapping)
            )

        if pending_versions:
            await db.flush()
            for version, nodes, edges, _mapping in pending_versions:
                for index, node in enumerate(nodes):
                    db.add(OntologyMappingRuleNode(
                        rule_version_id=version.id,
                        node_key=node["node_key"],
                        node_type=node["node_type"],
                        node_subtype=node.get("node_subtype"),
                        title=node.get("title"),
                        description=node.get("description"),
                        order_index=index,
                        source_ref=dict(node.get("source_ref") or {}),
                        target_ref=dict(node.get("target_ref") or {}),
                        params=dict(node.get("params") or {}),
                        enabled=bool(node.get("enabled", True)),
                        created_at=now,
                    ))
                for index, edge in enumerate(edges):
                    db.add(OntologyMappingRuleEdge(
                        rule_version_id=version.id,
                        edge_key=edge["edge_key"],
                        source_node_key=edge["source_node_key"],
                        target_node_key=edge["target_node_key"],
                        edge_type=edge.get("edge_type") or "main",
                        condition_ref=dict(edge.get("condition_ref") or {}),
                        order_index=index,
                        created_at=now,
                    ))
            await db.flush()
            generated_items.extend({
                "mapping_definition_id": version.mapping_definition_id,
                "mapping_type": str(version.mapping_type or "direct"),
                "rule_version_id": version.id,
                "version_no": version.version_no,
                "status": version.status,
            } for version, _nodes, _edges, _mapping in pending_versions)

        if generated_items:
            # New rule versions leave relationship projections pinned to old
            # versions/columns. Refresh execution artifacts only, preserving intent.
            from services.object_relationship_service import refresh_object_relationship_bindings
            from services.ontology_repository import OntologyRepository

            await refresh_object_relationship_bindings(
                db,
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                repository=OntologyRepository(db),
            )
            await db.flush()

        if commit_at_end:
            await db.commit()
            await self._record_compile_quality(db, project_id, ontology_id, rejected_items, generated_items, unchanged_items)

        return {
            "requested_count": len(definitions),
            "generated_count": len(generated_items),
            "unchanged_count": len(unchanged_items),
            "rejected_count": len(rejected_items),
            "generated_items": generated_items,
            "unchanged_items": unchanged_items,
            "rejected_items": rejected_items,
        }

    async def _record_compile_quality(self, db, project_id, ontology_id, rejected_items, generated_items, unchanged_items):
        try:
            from services.quality_governance_chain import record_mapping_rule_operation
            from services.quality_report_artifacts import refresh_project_quality_report_artifacts

            changed = await record_mapping_rule_operation(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                source_type="mapping_rule_compile",
                failures=rejected_items,
                succeeded_mapping_definition_ids=[
                    item.get("mapping_definition_id")
                    for item in [*generated_items, *unchanged_items]
                    if item.get("mapping_definition_id")
                ],
            )
            if changed:
                await refresh_project_quality_report_artifacts(db, project_id=project_id)
        except Exception:
            logger.exception(
                "Failed to persist mapping rule compile quality facts for project %s ontology %s",
                project_id,
                ontology_id,
            )

    async def _selected_simple_rule_rejection(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        definition: Dict[str, Any],
    ) -> Optional[Dict[str, str]]:
        mapping_id = str(definition.get("id") or definition.get("mapping_key") or "").strip()
        if not mapping_id:
            return {"reason_code": "missing_mapping_definition_id", "message": "缺少稳定字段映射 ID。"}
        mapping = await db.scalar(
            select(OntologyFieldMapping)
            .where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == ontology_id,
                OntologyFieldMapping.mapping_key == mapping_id,
            )
            .limit(1)
        )
        if not mapping:
            return {"reason_code": "mapping_definition_not_found", "message": "字段映射不存在或不属于当前项目本体。"}
        if mapping_definition_is_inactive(definition) or mapping_definition_is_inactive(mapping):
            return {"reason_code": "inactive_mapping", "message": "该字段的映射已标记为忽略，不参与本次编译。"}

        source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
        target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
        if not self._mapping_definition_has_complete_source_target(source=source, target=target):
            return {"reason_code": "incomplete_source_or_target", "message": "来源字段或目标本体属性不完整。"}

        semantic = definition.get("semantic_mapping") if isinstance(definition.get("semantic_mapping"), dict) else {}
        mapping_type = str(semantic.get("mapping_type") or "direct").strip().lower()
        if mapping_type not in _SIMPLE_MAPPING_TYPES and mapping_type not in _STRUCTURED_TRANSFORM_TYPES and mapping_type not in {"llm_structuring", "compound"}:
            return {"reason_code": "unsupported_mapping_type", "message": "该映射类型必须由规则画布生成可执行映射规则。"}
        if mapping_type == "compound":
            from services.compound_mapping import normalize_compound_steps

            try:
                normalize_compound_steps(
                    semantic.get("steps"), extraction_profile=definition.get("semantic_extraction_profile"),
                    sources=[source, *(definition.get("source_fields") or [])],
                )
            except ValueError as exc:
                return {"reason_code": "invalid_compound_steps", "message": str(exc)}
        if mapping_type == "llm_structuring" and not (
            isinstance(definition.get("semantic_extraction_profile"), dict)
            and definition.get("semantic_extraction_profile")
        ):
            return {"reason_code": "semantic_extraction_required", "message": "该映射包含语义抽取画像，必须生成复杂规则画布。"}
        if mapping_type in _STRUCTURED_TRANSFORM_TYPES and self._deterministic_transform_params(mapping_type, semantic) is None:
            return {
                "reason_code": "missing_structured_params",
                "message": "该复杂映射类型缺少结构化参数；请在上游字段映射阶段补齐意向，或在规则画布中人工维护该规则。",
            }

        source_fields = definition.get("source_fields") if isinstance(definition.get("source_fields"), list) else []
        unique_sources = {
            (
                item.get("datasource_id") or source.get("datasource_id"),
                str(item.get("table_name") or source.get("table_name") or "").strip().lower(),
                str(item.get("field_name") or "").strip().lower(),
            )
            for item in source_fields
            if isinstance(item, dict) and str(item.get("field_name") or "").strip()
        }
        if mapping_type == "direct" and len(unique_sources) > 1:
            return {"reason_code": "multiple_source_fields", "message": "直接映射包含多个来源字段，必须使用复杂规则画布。"}
        if mapping_type == "type_cast" and not self._target_canonical_type(target):
            return {"reason_code": "missing_target_type", "message": "类型转换缺少目标属性的规范类型。"}

        if await self._has_custom_ready_rule_canvas(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_id,
            requested_mapping_type=mapping_type,
        ):
            return {"reason_code": "existing_custom_complex_rule", "message": EXISTING_CUSTOM_COMPLEX_RULE_MESSAGE}
        return None

    @staticmethod
    async def _latest_mapping_rule_version(
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
    ) -> Any:
        from app.models.mapping_rule_canvas import OntologyMappingRuleVersion

        return (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
                )
                .order_by(
                    OntologyMappingRuleVersion.version_no.desc(),
                    OntologyMappingRuleVersion.updated_at.desc(),
                    OntologyMappingRuleVersion.id.desc(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()

    async def _has_custom_ready_rule_canvas(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        requested_mapping_type: str,
    ) -> bool:
        """Protect user-authored ready canvases from default regeneration.

        Default compiler versions are derived artifacts. They must remain
        refreshable when the mapping's source, target, or type evidence changes.
        """
        from app.models.mapping_rule_canvas import OntologyMappingRuleVersion

        rows = (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
                    OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                )
                .order_by(
                    OntologyMappingRuleVersion.version_no.desc(),
                    OntologyMappingRuleVersion.id.desc(),
                )
                .limit(5)
            )
        ).scalars().all()
        for row in rows:
            graph_snapshot = row.graph_snapshot if isinstance(row.graph_snapshot, dict) else {}
            if graph_snapshot.get("generated_by") != "default_mapping_compiler":
                return True
        return False

    def _mapping_definition_has_complete_source_target(
        self,
        *,
        source: Dict[str, Any],
        target: Dict[str, Any],
    ) -> bool:
        if not str(source.get("table_name") or "").strip() or not str(source.get("field_name") or "").strip():
            return False
        datasource_id = source.get("datasource_id")
        if datasource_id in (None, "", 0, "0"):
            return False
        if not str(target.get("class_name") or "").strip() or not str(target.get("attribute_name") or "").strip():
            return False
        return True

    async def _retire_executable_rule_versions(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        reason: str,
        reason_code: str = "mapping_definition_not_publishable",
        commit: bool = True,
    ) -> int:
        from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
        from app.time_utils import utc_now

        rows = (
            await db.execute(
                select(OntologyMappingRuleVersion).where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
                    OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                )
            )
        ).scalars().all()
        if not rows:
            return 0
        now = utc_now()
        for row in rows:
            row.status = "draft"
            summary = dict(row.validation_summary) if isinstance(row.validation_summary, dict) else {}
            row.validation_summary = {
                **summary,
                "status": "not_ready",
                "reason": reason_code,
                "message": reason,
            }
            row.updated_at = now
        if commit:
            await db.commit()
        else:
            await db.flush()
        return len(rows)

    async def _retire_executable_rule_versions_batch(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_ids: Any,
        reason: str,
        reason_code: str = "mapping_definition_not_publishable",
        commit: bool = True,
    ) -> int:
        """Retire executable rule versions for a mapping batch with one read."""
        from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
        from app.time_utils import utc_now

        normalized_ids = sorted({
            str(item or "").strip()
            for item in (mapping_definition_ids or [])
            if str(item or "").strip()
        })
        if not normalized_ids:
            return 0
        rows = (
            await db.execute(
                select(OntologyMappingRuleVersion).where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id.in_(normalized_ids),
                    OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                )
            )
        ).scalars().all()
        if not rows:
            return 0
        now = utc_now()
        for row in rows:
            row.status = "draft"
            summary = dict(row.validation_summary) if isinstance(row.validation_summary, dict) else {}
            row.validation_summary = {
                **summary,
                "status": "not_ready",
                "reason": reason_code,
                "message": reason,
            }
            row.updated_at = now
        if commit:
            await db.commit()
        else:
            await db.flush()
        return len(rows)

    async def invalidate_mapping_rules_for_schema_changes(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        datasource_id: int,
        changes: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """仅使来源引用发生变化的可执行映射规则失效。"""
        blocking_change_types = {
            "table_removed",
            "table_renamed",
            "pk_changed",
            "column_removed",
            "column_renamed",
            "column_type_changed",
        }
        normalized_changes = [
            {
                "type": str(item.get("type") or "").strip().lower(),
                "table": str(item.get("table") or "").strip().lower(),
                "field": str(item.get("field") or "").strip().lower(),
            }
            for item in changes or []
            if isinstance(item, dict)
            and str(item.get("type") or "").strip().lower() in blocking_change_types
        ]
        if not normalized_changes:
            return {
                "impacted_mappings": 0,
                "invalidated_rule_versions": 0,
                "mapping_definition_ids": [],
            }

        mappings = (
            await db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == project_id,
                )
            )
        ).scalars().all()
        impacted: List[OntologyFieldMapping] = []
        for mapping in mappings:
            raw = mapping.raw_payload if isinstance(mapping.raw_payload, dict) else {}
            primary = raw.get("source") if isinstance(raw.get("source"), dict) else {}
            additional = raw.get("source_fields") if isinstance(raw.get("source_fields"), list) else []
            sources = [primary, *[item for item in additional if isinstance(item, dict)]]
            if not sources:
                sources = [{
                    "datasource_id": mapping.datasource_id,
                    "table_name": mapping.table_name,
                    "field_name": mapping.field_name,
                }]
            matched = False
            for source_ref in sources:
                try:
                    source_datasource_id = int(source_ref.get("datasource_id") or 0)
                except (TypeError, ValueError):
                    continue
                if source_datasource_id != int(datasource_id):
                    continue
                source_table = str(source_ref.get("table_name") or "").strip().lower()
                source_field = str(source_ref.get("field_name") or "").strip().lower()
                for change in normalized_changes:
                    if change["table"] and source_table != change["table"]:
                        continue
                    if (
                        change["type"].startswith("column_")
                        and change["field"]
                        and source_field != change["field"]
                    ):
                        continue
                    matched = True
                    break
                if matched:
                    break
            if matched:
                impacted.append(mapping)

        invalidated_versions = 0
        mapping_ids: List[str] = []
        for mapping in impacted:
            mapping_id = str(mapping.mapping_key or "").strip()
            if not mapping_id:
                continue
            mapping.status = "unresolved"
            mapping_ids.append(mapping_id)
            invalidated_versions += await self._retire_executable_rule_versions(
                db,
                project_id=project_id,
                ontology_id=int(mapping.ontology_id),
                mapping_definition_id=mapping_id,
                reason="源数据 Schema 已变化，必须重新确认字段映射并生成可执行映射规则。",
                reason_code="source_schema_changed",
                commit=False,
            )
        await db.flush()
        return {
            "impacted_mappings": len(mapping_ids),
            "invalidated_rule_versions": invalidated_versions,
            "mapping_definition_ids": sorted(mapping_ids),
        }

    async def _identity_string_cast_required(
        self,
        db: AsyncSession,
        *,
        definition: Dict[str, Any],
        target: Dict[str, Any],
    ) -> bool:
        """Detect a confirmed numeric-ID representation bridge for defaults."""

        semantic = definition.get("semantic_mapping")
        if not isinstance(semantic, dict) or str(
            semantic.get("mapping_type") or ""
        ).strip().lower() != "identity":
            return False
        target_type = (
            target.get("target_type_final")
            or target.get("target_type_draft")
            or target.get("canonical_type")
        )
        if canonical_governance_type(target_type) not in {"varchar", "text"}:
            return False
        source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
        try:
            datasource_id = int(source.get("datasource_id") or 0)
        except (TypeError, ValueError):
            return False
        table_name = str(source.get("table_name") or source.get("table") or "").strip()
        field_name = str(source.get("field_name") or source.get("field") or "").strip()
        if datasource_id <= 0 or not table_name or not field_name:
            return False

        schemas = (
            await db.execute(
                select(TableSchema).where(TableSchema.data_source_id == datasource_id)
            )
        ).scalars().all()
        matching_schemas = [
            schema
            for schema in schemas
            if table_name.casefold()
            in {
                str(value or "").strip().casefold()
                for value in (
                    schema.table_name,
                    schema.table_ref,
                    f"{schema.schema_name}.{schema.table_name}" if schema.schema_name else "",
                )
                if str(value or "").strip()
            }
        ]
        if len(matching_schemas) != 1:
            return False
        columns = matching_schemas[0].columns if isinstance(matching_schemas[0].columns, list) else []
        matching_columns = []
        for column in columns:
            if not isinstance(column, dict):
                continue
            source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
            aliases = {
                str(value or "").strip().casefold()
                for value in (
                    column.get("name"),
                    column.get("field_name"),
                    column.get("column_name"),
                    source_ref.get("original_name"),
                )
                if str(value or "").strip()
            }
            if field_name.casefold() in aliases:
                matching_columns.append(column)
        if len(matching_columns) != 1:
            return False
        evidence = matching_columns[0].get("type_evidence")
        if not isinstance(evidence, dict) or evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
            # 在线关系型数据源没有值域类型依据：退化为声明列类型的确定性判定。
            declared = matching_columns[0].get("type") or matching_columns[0].get("declared_type")
            return identity_string_cast_eligible(
                evidence,
                target_type=target_type,
                declared_source_type=declared,
            )
        return identity_string_cast_eligible(evidence, target_type=target_type)


    def _rule_canvas_needs_refresh(
        self,
        version: Any,
        *,
        mapping_type: str,
        target: Optional[Dict[str, Any]] = None,
        identity_string_cast_required: bool = False,
        expected_transform_params: Optional[Dict[str, Any]] = None,
        expected_compound_steps: Optional[List[Dict[str, Any]]] = None,
        expected_compound_sources: Optional[List[Dict[str, Any]]] = None,
        expected_field_name: str = "",
        expected_identity_target: Optional[Dict[str, Any]] = None,
        expected_source_refs: Optional[List[Dict[str, Any]]] = None,
    ) -> bool:
        ir_snapshot = version.ir_snapshot if isinstance(getattr(version, "ir_snapshot", None), dict) else {}
        mapping_ir = ir_snapshot.get("mapping_ir") if isinstance(ir_snapshot.get("mapping_ir"), dict) else {}
        if expected_source_refs is not None:
            def _source_ref_key(ref: Any) -> tuple[str, str, str]:
                if not isinstance(ref, dict):
                    return ("", "", "")
                return (
                    str(ref.get("datasource_id") or ""),
                    str(ref.get("table_name") or ""),
                    str(ref.get("field_name") or ""),
                )

            actual_refs = mapping_ir.get("source_refs") if isinstance(mapping_ir.get("source_refs"), list) else []
            if [_source_ref_key(ref) for ref in actual_refs] != [_source_ref_key(ref) for ref in expected_source_refs]:
                return True
        # 注意：这里不再用项目级 modeling scope_hash 判定重编译。
        # scope_hash 是全项目字段清单（resource_key + include/exclude 指令）的
        # 摘要，任意一张表的新增/删除字段都会让它变化，导致所有规则（含与本次
        # 变更无关的 type_cast/identity 规则）被整批重编译、丢失已通过的样例试跑。
        # 规则是否需要重编译只取决于规则自身的映射类型、目标类型、字段名与
        # 转换参数；来源字段的类型契约在 compile 前已由 type_contract_issue 校验。
        existing_type = str(
            getattr(version, "mapping_type", None)
            or mapping_ir.get("mapping_type")
            or ""
        ).strip().lower()
        next_type = str(mapping_type or "direct").strip().lower()
        if existing_type != next_type:
            return True
        expected_target_type = self._target_canonical_type(target or {})
        existing_target_ref = (
            mapping_ir.get("target_ref")
            if isinstance(mapping_ir.get("target_ref"), dict)
            else {}
        )
        # A moved attribute can retain its physical field and type but not its former owner.
        if target and any(target.get(field) and target[field] != existing_target_ref.get(key)
                          for field, key in (("class_name", "entity_key"), ("attribute_name", "attribute_key"))):
            return True
        existing_target_type = canonical_type(
            existing_target_ref.get("canonical_type")
            or existing_target_ref.get("target_type")
            or existing_target_ref.get("targetType")
        )
        if expected_target_type and existing_target_type != expected_target_type:
            return True
        if expected_field_name and str(existing_target_ref.get("field_name") or "").strip() != expected_field_name:
            # 物理字段名由 attr_key 唯一决定：名称口径变化必须触发重编译，
            # 避免旧 IR 继续携带展示名派生的过期字段名。
            return True
        existing_steps = mapping_ir.get("execution_plan") if isinstance(mapping_ir.get("execution_plan"), list) else []
        if expected_identity_target:
            from services.generated_identity_attribute_contract import is_generated_identity_attribute, validate_identity_step_params

            if (not is_generated_identity_attribute(existing_target_ref)
                    or existing_target_ref.get("identity_attribute_contract") != expected_identity_target.get("identity_attribute_contract")
                    or existing_target_ref.get("entity_key") != expected_identity_target.get("entity_key")
                    or len(existing_steps) != 1 or existing_steps[0].get("type") != "identity"):
                return True
            try:
                actual_params = validate_identity_step_params(existing_steps[0].get("params"))
                expected_params = validate_identity_step_params(expected_identity_target.get("identity_attribute"))
            except ValueError:
                return True
            from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service
            expected_refs = mapping_rule_canvas_service._identity_attribute_source_refs(expected_identity_target)[:1]
            return actual_params != expected_params or mapping_ir.get("source_refs") != expected_refs
        default_transform_steps = [
            step for step in existing_steps
            if isinstance(step, dict)
            and str(step.get("type") or "").strip().lower() in _SIMPLE_TRANSFORM_TYPES
        ]
        if next_type == "identity":
            matching_cast_steps = [
                step
                for step in default_transform_steps
                if str(step.get("type") or "").strip().lower() == "type_cast"
            ]
            if identity_string_cast_required:
                if len(default_transform_steps) != 1 or len(matching_cast_steps) != 1:
                    return True
                params = (
                    matching_cast_steps[0].get("params")
                    if isinstance(matching_cast_steps[0].get("params"), dict)
                    else {}
                )
                return canonical_type(params.get("target_type")) != "string"
            return bool(default_transform_steps)
        if expected_compound_sources:
            def source_keys(refs):
                return [(ref.get("datasource_id"), ref.get("table_name"), ref.get("field_name")) for ref in refs]

            if source_keys(mapping_ir.get("source_refs") or []) != source_keys(expected_compound_sources):
                return True
        if next_type == "compound":
            return [{"type": step.get("type"), "params": step.get("params")} for step in existing_steps] != expected_compound_steps
        if (_STRUCTURED_NODE_SUBTYPE.get(next_type, next_type) == "lookup_map" and expected_transform_params
                and expected_transform_params.get("cardinality") in ("one", "many")):
            return (len(existing_steps) != 1 or existing_steps[0].get("type") != "lookup_map"
                    or existing_steps[0].get("params") != expected_transform_params)
        if next_type == "enum_map" and expected_transform_params is not None:
            if len(existing_steps) != 1 or existing_steps[0].get("type") != "enum_map":
                return True
            def enum_contract(params):
                return {
                    "mapping": params.get("mappings") or params.get("mapping") or params.get("enum_mappings"),
                    **{key: params[key] for key in ("output_kind", "default") if key in params},
                }
            return enum_contract(existing_steps[0].get("params") or {}) != enum_contract(expected_transform_params)
        if next_type not in _SIMPLE_TRANSFORM_TYPES:
            return bool(default_transform_steps)
        matching_steps = [
            step
            for step in default_transform_steps
            if str(step.get("type") or "").strip().lower() == next_type
        ]
        if len(default_transform_steps) != 1 or len(matching_steps) != 1:
            return True
        if next_type == "date_format":
            params = (
                matching_steps[0].get("params")
                if isinstance(matching_steps[0].get("params"), dict)
                else {}
            )
            return any(
                params.get(key) != value
                for key, value in (expected_transform_params or {}).items()
            )
        if next_type != "type_cast":
            return False
        params = matching_steps[0].get("params") if isinstance(matching_steps[0].get("params"), dict) else {}
        return canonical_type(params.get("target_type")) != expected_target_type


    @staticmethod
    def _mapping_ir_matches_except_physical_target_field(
        previous: Dict[str, Any],
        current: Dict[str, Any],
    ) -> bool:
        """Compare execution semantics while allowing one physical field rename."""
        if not isinstance(previous, dict) or not isinstance(current, dict):
            return False

        def normalized(value: Any) -> Any:
            result = copy.deepcopy(value)
            if not isinstance(result, dict):
                return result
            result.pop("version", None)
            target_ref = result.get("target_ref")
            if isinstance(target_ref, dict):
                target_ref.pop("field_name", None)
            return result

        previous_normalized = normalized(previous)
        current_normalized = normalized(current)
        previous_target = previous.get("target_ref") if isinstance(previous.get("target_ref"), dict) else {}
        current_target = current.get("target_ref") if isinstance(current.get("target_ref"), dict) else {}
        previous_field = str(previous_target.get("field_name") or "").strip()
        current_field = str(current_target.get("field_name") or "").strip()
        return bool(previous_field and current_field and previous_field != current_field) and (
            previous_normalized == current_normalized
        )

    def _default_rule_canvas_payload_for_mapping(
        self,
        *,
        mapping_id: str,
        mapping_type: str,
        source: Dict[str, Any],
        target: Dict[str, Any],
        transform_mapping_type: Optional[str] = None,
        transform_params: Optional[Dict[str, Any]] = None,
        transform_node: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        source_node = {
            "node_key": "source",
            "node_type": "input",
            "node_subtype": "source_field",
            "title": "来源字段",
            "source_ref": {
                "datasource_id": source.get("datasource_id"),
                "datasource_type": source.get("datasource_type"),
                "table_name": source.get("table_name"),
                "field_name": source.get("field_name"),
                "field_type": source.get("field_type"),
                "field_comment": source.get("field_comment"),
            },
        }
        target_node = {
            "node_key": "target",
            "node_type": "output",
            "node_subtype": "write_attribute",
            "title": "目标属性",
            "target_ref": {
                "class_name": target.get("class_name"),
                "class_alias": target.get("class_alias"),
                "attribute_name": target.get("attribute_name"),
                "attribute_alias": target.get("attribute_alias"),
                "target_type_final": target.get("target_type_final"),
                "target_type_draft": target.get("target_type_draft"),
            },
        }
        payload = {
            "mapping_type": mapping_type,
            "summary": (
                f"{source.get('table_name')}.{source.get('field_name')} -> "
                f"{target.get('class_name')}.{target.get('attribute_name')}"
            ),
            "nodes": [source_node, target_node],
            "edges": [{
                "edge_key": "source-target",
                "source_node_key": "source",
                "target_node_key": "target",
                "edge_type": "main",
            }],
            "graph_snapshot": {"generated_by": "default_mapping_compiler"},
        }
        transform_node = transform_node or self._default_transform_node_for_mapping_type(
            transform_mapping_type or mapping_type,
            target,
            params=transform_params,
        )
        if transform_node:
            transform_key = str(transform_node["node_key"])
            payload["nodes"] = [source_node, transform_node, target_node]
            payload["edges"] = [
                {
                    "edge_key": f"source-{transform_key}",
                    "source_node_key": "source",
                    "target_node_key": transform_key,
                    "edge_type": "main",
                },
                {
                    "edge_key": f"{transform_key}-target",
                    "source_node_key": transform_key,
                    "target_node_key": "target",
                    "edge_type": "main",
                },
            ]
            payload["graph_snapshot"] = {
                "generated_by": "default_mapping_compiler",
                "contains_transform": True,
                "transform_type": transform_key,
            }
        return payload

    def _default_transform_node_for_mapping_type(
        self,
        mapping_type: str,
        target: Dict[str, Any],
        *,
        params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        normalized_type = str(mapping_type or "").strip().lower()
        # llm_structuring 由 _default_llm_structuring_node 单独构造。
        if normalized_type == "llm_structuring":
            return None
        if (
            normalized_type not in _SIMPLE_TRANSFORM_TYPES
            and normalized_type not in _STRUCTURED_TRANSFORM_TYPES
        ):
            return None
        node_subtype = _STRUCTURED_NODE_SUBTYPE.get(normalized_type, normalized_type)
        title, description = _DEFAULT_TRANSFORM_TITLES.get(node_subtype, (None, None))
        if title is None:
            return None
        if node_subtype == "type_cast":
            target_type = self._target_canonical_type(target)
            if not target_type:
                return None
            params = {"target_type": target_type}
        elif node_subtype == "null_normalize":
            empty_values_raw = (params or {}).get("empty_values", "")
            if empty_values_raw:
                null_values = [v.strip() for v in str(empty_values_raw).split(",") if v.strip()]
            else:
                null_values = [
                    "",
                    "null",
                    "none",
                    "nan",
                    "[null]",
                    "n/a",
                    "na",
                    "nil",
                    "#n/a",
                    "undefined",
                    "<null>",
                    "\\n",
                    "\\\\n",
                ]
            params = {"null_values": null_values}
        elif node_subtype == "date_format":
            params = dict(params or {})  # input_format/output_format/source_format 透传
        else:
            params = dict(params or {})
        return {
            "node_key": node_subtype,
            "node_type": "transform",
            "node_subtype": node_subtype,
            "title": title,
            "description": description,
            "params": params,
        }

    def _deterministic_transform_params(
        self,
        mapping_type: str,
        semantic: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """从结构化 ``semantic_mapping`` 参数构造转换节点参数。

        参数不完整时返回 ``None``，由上层把该映射退回语义层（SKILL/人工）补齐意向，
        而不是在规则生成阶段静默猜测参数。
        """
        node_subtype = _STRUCTURED_NODE_SUBTYPE.get(
            str(mapping_type or "").strip().lower(),
            str(mapping_type or "").strip().lower(),
        )
        if node_subtype == "classify":
            try:
                return normalize_operator_params("classify", semantic.get("classification"))
            except ValueError:
                return None
        if node_subtype == "enum_map":
            mappings = semantic.get("enum_mappings")
            if not isinstance(mappings, dict) or not mappings:
                return None
            params: Dict[str, Any] = {"mappings": dict(mappings)}
            if semantic.get("output_kind") is not None:
                params["output_kind"] = semantic["output_kind"]
            if semantic.get("default") is not None:
                params["default"] = semantic.get("default")
            return params
        if node_subtype == "lookup_map":
            lookup = semantic.get("lookup")
            if not isinstance(lookup, dict) or not lookup:
                return None
            # 内联字典查表（{mapping: {...}}）或表级参考（table/match_field/return_field）。
            return dict(lookup)
        if node_subtype == "expression":
            expression = str(semantic.get("expression") or "").strip()
            if not expression:
                return None
            return {"expression": expression}
        if node_subtype == "regex_extract":
            pattern = str(semantic.get("pattern") or "").strip()
            if not pattern:
                return None
            params = {"pattern": pattern}
            if semantic.get("group") is not None:
                params["group"] = int(semantic.get("group"))
            if semantic.get("default") is not None:
                params["default"] = semantic.get("default")
                params["use_default"] = True
            return params
        if node_subtype == "json_extract":
            # 半结构化取值（目标 ⑥）：JSON 路径 + 可选 as_json / 缺省值。
            json_path = str(semantic.get("json_path") or semantic.get("path") or "").strip()
            if not json_path:
                return None
            params = {"path": json_path}
            if semantic.get("as_json"):
                params["as_json"] = True
            if semantic.get("default") is not None:
                params["default"] = semantic.get("default")
                params["use_default"] = True
            return params
        if node_subtype == "split":
            separator = semantic.get("separator")
            if separator is None:
                return None
            params = {"separator": str(separator)}
            if semantic.get("index") is not None:
                params["index"] = int(semantic.get("index"))
            return params
        if node_subtype == "concat":
            fields = semantic.get("fields")
            if not isinstance(fields, list) or not fields:
                return None
            params = {"fields": list(fields)}
            if semantic.get("separator") is not None:
                params["separator"] = str(semantic.get("separator"))
            return params
        if node_subtype == "coalesce":
            fields = semantic.get("fields")
            if not isinstance(fields, list) or not fields:
                return None
            return {"fields": list(fields)}
        return None

    def _default_llm_structuring_node(
        self,
        *,
        semantic_extraction_profile: Dict[str, Any],
        source: Dict[str, Any],
    ) -> Dict[str, Any]:
        """从已保存的语义抽取画像确定性编译 llm_structuring 节点。

        画像在建模/字段映射阶段已落盘（output_contract + extraction_policy +
        automation_policy + validation_policy），规则生成阶段只做确定性翻译。
        """
        profile = dict(semantic_extraction_profile or {})
        output_contract = profile.get("output_contract") if isinstance(profile.get("output_contract"), dict) else {}
        extraction_policy = profile.get("extraction_policy") if isinstance(profile.get("extraction_policy"), dict) else {}
        automation_policy = profile.get("automation_policy") if isinstance(profile.get("automation_policy"), dict) else {}
        validation_policy = profile.get("validation_policy") if isinstance(profile.get("validation_policy"), dict) else {}
        params: Dict[str, Any] = {
            "input_refs": [
                {
                    "datasource_id": source.get("datasource_id"),
                    "table": source.get("table_name") or "",
                    "field": source.get("field_name") or "",
                }
            ],
            "output_contract": dict(output_contract),
            "extraction_policy": dict(extraction_policy),
            "automation_policy": {
                "mode": "auto",
                "manual_review": False,
                "on_parse_error": "mark_row_failed",
                "on_required_missing": "mark_row_failed",
                "on_enum_out_of_range": "mark_row_failed",
                **automation_policy,
            },
            "validation_policy": dict(validation_policy),
        }
        return {
            "node_key": "llm_structuring",
            "node_type": "transform",
            "node_subtype": "llm_structuring",
            "title": "文本结构化",
            "description": "按已保存的语义抽取画像结构化文本。",
            "params": params,
        }

    async def upsert_mapping_definition(
        self, db: AsyncSession, project_id: int,
        definition: MappingDefinition,
        updated_by: Optional[str] = None,
        ontology_id: Optional[int] = None,
    ) -> MappingDefinition:
        """创建或更新单条映射定义"""
        defs = await self.list_mapping_definitions(db, project_id, ontology_id)
        found = False
        for i, d in enumerate(defs):
            if d.id == definition.id:
                defs[i] = definition
                found = True
                break
        if not found:
            defs.append(definition)

        await self.save_mapping_definitions(db, project_id, defs, updated_by, ontology_id)
        return definition

# 单例
ontology_mapping_service = OntologyMappingService()
