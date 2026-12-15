"""本体建模草稿：声明式建模意图的留存、编译诊断与 preview / apply（零 LLM）。

口径：`docs/architecture/2026-10-01-建模草稿与编译器口径.md`。

**为什么要有这一层（2026-10-01 用户拍板）**：让 AI 逐条 upsert 正式本体时，一次工具往返
只写一个对象 / 一批属性——100 张表的建模会烧掉几十万 token 并撞 `parent_run_tool_idle_timeout`，
而且写错了要反向修。这里把「判断」和「搬运」分开：

- 判断（AI / 人）只写**声明式草稿**，一次调用可写一整批，可 diff、可重放、可留痕；
- 搬运由**确定性编译器**做：`preview`（只读，先告诉你将新增 / 修改什么、草稿哪里写错了）
  → `apply`（复用 `commit_canvas_modeling`，照样过建模范围门禁与本体锁定）。

**草稿体就是手动建模画布的 payload**（`objects` / `domains` / `include_relationships` /
`scope_hash`），不另造第二套 schema——画布是这套契约的第一个人工入口，这个模块是第二个。

与画布交互路径的**唯一有意差异**：画布上被跳过/被范围裁掉的项，人看得见灰度提示；
AI 看不到，所以**编译器默认拒绝静默裁剪**（`apply` 遇到被跳过项直接拒，除非显式
`allow_skips=true`）。宁可让 AI 回头改草稿，也不要出现"报成功但少了几个属性"。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    OntologyAttribute,
    OntologyEntity,
    OntologyModelingDraft,
    OntologyRelationship,
)
from services.modeling_decisions import to_object_boundary_decisions

ENGINE_KEY = "ontology_modeling_draft/v1"
DRAFT_STATUS_DRAFT = "draft"
DRAFT_STATUS_PREVIEWED = "previewed"
DRAFT_STATUS_APPLIED = "applied"
DRAFT_STATUS_DISCARDED = "discarded"

# 诊断级别：error = 草稿自己写错了（编译层拒绝 apply）；warning = 会被裁剪/跳过（默认也拒绝 apply）
LEVEL_ERROR = "error"
LEVEL_WARNING = "warning"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _attr_key_of(attribute: Mapping[str, Any]) -> str:
    """属性技术键口径与 `direct_mapping_commit._build_entity_payloads` 一致。"""
    return _text(attribute.get("existing_attr_key")) or _text(
        attribute.get("name_en") or attribute.get("name")
    )


# ── 确定性草稿生成（"扫描 → 草稿"那一步，零 LLM）─────────────────────
# 判据：机械可直映的表（有主键、字段有注释、不宽、不在重叠簇）没有必要让模型逐字段"想"——
# 表名就是对象技术键、表注释就是对象中文名、字段注释就是属性中文名、主键就是身份字段。
# 这一步把 56 张表（项目 290 实测 4381 列）从"模型搬运"里彻底摘出去。

def resolve_draft_class_name(table_name: Any) -> str:
    """表名 → 对象技术键（与直映提案/本体 L0 同一口径，见 `direct_mapping_proposal._class_name`）。"""
    from services.direct_mapping_proposal import _class_name as proposal_class_name

    return proposal_class_name(_text(table_name))


def _source_ref_items(value: Any) -> list[dict[str, Any]]:
    """把实体的 source_refs / 属性的 source_field_refs 统一摊成 list。"""
    if isinstance(value, Mapping):
        fields = value.get("fields")
        if isinstance(fields, list):
            return [dict(item) for item in fields if isinstance(item, Mapping)]
        return [dict(value)]
    if isinstance(value, (list, tuple)):
        return [dict(item) for item in value if isinstance(item, Mapping)]
    return []


async def _load_existing_model_reuse_index(
    db: AsyncSession, *, ontology_id: int
) -> dict[str, Any]:
    """建「物理表 → 已有对象」「已有对象+物理字段 → 已有属性」索引。

    `generate` 默认按表名生成 class_name，但半成品模型里的对象技术键往往不是表名
    （如 `md_customer` → `customer`）。不先做这张映射就会把已有对象再建一遍。
    """
    entities = (
        await db.execute(
            select(OntologyEntity).where(OntologyEntity.ontology_id == int(ontology_id))
        )
    ).scalars().all()
    attributes = (
        await db.execute(
            select(OntologyAttribute).where(
                OntologyAttribute.ontology_id == int(ontology_id)
            )
        )
    ).scalars().all()
    by_table: dict[tuple[str, str], list[OntologyEntity]] = {}
    entity_by_id: dict[int, OntologyEntity] = {}
    for entity in entities:
        if entity.id is None:
            continue
        entity_by_id[int(entity.id)] = entity
        refs = _source_ref_items(getattr(entity, "source_refs", None))
        for ref in refs:
            table_name = _text(
                ref.get("table_name") or ref.get("table") or ref.get("source_table")
            ).casefold()
            if not table_name:
                continue
            datasource_id = _text(ref.get("datasource_id") or ref.get("data_source_id"))
            by_table.setdefault((datasource_id, table_name), []).append(entity)
        # 兼容只有 identity_rule.primary_source_table 的对象
        identity_rule = getattr(entity, "identity_rule", None)
        if isinstance(identity_rule, Mapping):
            table_name = _text(identity_rule.get("primary_source_table")).casefold()
            if table_name:
                datasource_id = _text(
                    identity_rule.get("datasource_id")
                    or identity_rule.get("data_source_id")
                )
                bucket = by_table.setdefault((datasource_id, table_name), [])
                if entity not in bucket:
                    bucket.append(entity)

    attrs_by_source: dict[tuple[int, str, str], OntologyAttribute] = {}
    for attribute in attributes:
        entity_id = getattr(attribute, "entity_id", None)
        if entity_id is None:
            continue
        for ref in _source_ref_items(getattr(attribute, "source_field_refs", None)):
            table_name = _text(ref.get("table_name") or ref.get("table")).casefold()
            field_name = _text(
                ref.get("field_name")
                or ref.get("field")
                or ref.get("source_field")
                or ref.get("column")
                or ref.get("column_name")
            ).casefold()
            if table_name and field_name:
                attrs_by_source.setdefault(
                    (int(entity_id), table_name, field_name), attribute
                )
    return {
        "entities_by_id": entity_by_id,
        "by_table": by_table,
        "attrs_by_source": attrs_by_source,
    }


async def _reuse_existing_model_objects(
    db: AsyncSession,
    *,
    ontology_id: int,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """把 generate 出的对象/属性对齐到已有本体，避免半成品模型被重复建对象。

    - 表能唯一对应一个已有对象：沿用已有 entity_key/中文名，标记 `existing=True`；
    - 已有字段沿用已有 attr_key/中文名/类型，标记 `existing_attribute=True`；
    - 同一张表对应多个已有对象（宽表拆分）：不猜，跳过并返回冲突，让调用方手工建草稿。
    """
    index = await _load_existing_model_reuse_index(db, ontology_id=int(ontology_id))
    objects = [dict(item) for item in _as_list(payload.get("objects")) if isinstance(item, Mapping)]
    reused: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    generated: list[dict[str, Any]] = []
    kept_objects: list[dict[str, Any]] = []
    for raw in objects:
        item = dict(raw)
        table_name = _text(item.get("table_name")).casefold()
        datasource_id = ""
        for ref in _source_ref_items(item.get("source_refs")):
            datasource_id = _text(ref.get("datasource_id") or ref.get("data_source_id"))
            table_name = _text(ref.get("table_name") or table_name).casefold() or table_name
            if table_name:
                break
        candidates = index["by_table"].get((datasource_id, table_name), []) if table_name else []
        if not candidates and datasource_id:
            # 生成载荷的数据源 ID 偶尔只出现在 attributes 的来源里，回退到全数据源匹配。
            candidates = [
                entity
                for (ds, table), bucket in index["by_table"].items()
                if table == table_name
                for entity in bucket
            ]
        if len(candidates) > 1:
            conflicts.append({
                "table_name": table_name,
                "datasource_id": datasource_id,
                "reason": "同一张表对应多个已有对象（宽表拆分/多对象共用来源），不能自动复用",
                "candidate_entity_keys": [str(entity.entity_key) for entity in candidates],
            })
            continue
        if len(candidates) == 1:
            entity = candidates[0]
            entity_id = int(entity.id)
            item["class_name"] = str(entity.entity_key)
            item["name_en"] = str(entity.name_en or entity.entity_key)
            item["name_zh"] = str(entity.name_zh or item.get("name_zh") or entity.entity_key)
            item["existing"] = True
            existing_attrs = [
                attribute
                for (attribute_entity_id, table, field), attribute in index["attrs_by_source"].items()
                if attribute_entity_id == entity_id and table == table_name
            ]
            existing_by_field = {
                _text(
                    ref.get("field_name")
                    or ref.get("field")
                    or ref.get("source_field")
                    or ref.get("column")
                    or ref.get("column_name")
                ).casefold(): attribute
                for attribute in existing_attrs
                for ref in _source_ref_items(getattr(attribute, "source_field_refs", None))
                if table_name == _text(ref.get("table_name") or ref.get("table")).casefold()
            }
            attributes_out: list[dict[str, Any]] = []
            for raw_attr in _as_list(item.get("attributes")):
                if not isinstance(raw_attr, Mapping):
                    continue
                attr = dict(raw_attr)
                field_name = _text(
                    (attr.get("source_field_refs") or {}).get("field_name")
                    if isinstance(attr.get("source_field_refs"), Mapping)
                    else ""
                ).casefold()
                existing_attr = existing_by_field.get(field_name)
                if existing_attr is not None:
                    attr["name_en"] = str(existing_attr.attr_key or existing_attr.name_en or attr.get("name_en"))
                    attr["name_zh"] = str(existing_attr.name_zh or attr.get("name_zh") or attr["name_en"])
                    attr["governance_type"] = str(existing_attr.data_type or attr.get("governance_type") or "varchar")
                    attr["existing_attribute"] = True
                    attr["existing_attr_key"] = str(existing_attr.attr_key or existing_attr.name_en or "")
                attributes_out.append(attr)
            item["attributes"] = attributes_out
            reused.append({
                "table_name": table_name,
                "entity_key": str(entity.entity_key),
                "attribute_count": len(attributes_out),
                "matched_attribute_count": sum(1 for item in attributes_out if item.get("existing_attribute")),
            })
        kept_objects.append(item)
        generated.append({
            "table_name": table_name,
            "class_name": item.get("class_name"),
            "existing": bool(item.get("existing")),
            "attribute_count": len(item.get("attributes") or []),
            "matched_attribute_count": sum(
                1 for item in item.get("attributes") or [] if isinstance(item, Mapping) and item.get("existing_attribute")
            ),
        })
    return {
        "payload": {**dict(payload), "objects": kept_objects},
        "reused": reused,
        "conflicts": conflicts,
        "generated": generated,
    }


def build_object_draft_from_table(
    table: Mapping[str, Any], *, domain: str = "", include_system_fields: bool = True
) -> dict[str, Any]:
    """**纯函数**：一张源表 → 一个对象草稿（含全部字段的来源绑定与身份字段）。

    `include_system_fields=False` 时排除系统/技术字段（`id/created_at/tenant_id/...`），
    被排除的字段会**如实列在返回的 `excluded_columns` 里**（不静默丢——字段全量覆盖是建模原则）。
    """
    from services.modeling_prescan import _is_system_field, _slim_column

    datasource_id = int(table.get("datasource_id") or 0)
    table_name = _text(table.get("table_name"))
    class_name = resolve_draft_class_name(table_name)
    columns = [_slim_column(item) for item in _as_list(table.get("columns"))]
    from services.ontology_technical_identity import normalize_technical_identifier
    from services.technical_naming import unique_technical_name

    used_attr_names: set[str] = set()
    attributes: list[dict[str, Any]] = []
    excluded: list[str] = []
    for column in columns:
        field_name = _text(column.get("name"))
        if not field_name:
            continue
        if not include_system_fields and _is_system_field(field_name):
            excluded.append(field_name)
            continue
        comment = _text(column.get("comment")) or _text(column.get("display_name"))
        # 中文表头/API 技术 ID 不能直接当 attr_key：先折成合法技术名；
        # 原字段名仍保留在 source_field_refs 里，不影响来源绑定。
        name_en = normalize_technical_identifier(field_name, fallback="field")
        name_en = unique_technical_name(
            name_en, used_names=used_attr_names, identity=field_name
        )
        attributes.append({
            "name_en": name_en,
            "name_zh": comment or field_name,
            "is_identity": bool(column.get("primary_key")),
            "governance_type": _text(column.get("type")) or "varchar",
            "source_field_refs": {
                "datasource_id": datasource_id,
                "table_name": table_name,
                "field_name": field_name,
                "mapping_type": "direct",
            },
        })
    identity_columns = [
        _text(column.get("name")) for column in columns
        if bool(column.get("primary_key")) and _text(column.get("name"))
    ]
    draft: dict[str, Any] = {
        "class_name": class_name,
        "name_zh": _text(table.get("table_comment")) or class_name,
        "name_en": class_name,
        "table_name": table_name,
        "domain": _text(domain),
        "attributes": attributes,
        "source_refs": [{"datasource_id": datasource_id, "table_name": table_name}],
    }
    if identity_columns:
        draft["identity_columns"] = identity_columns
        # 属性名可能被折成 field_<hash>，身份键必须显式用**原始物理字段名**，
        # 否则 plan 会按归一化后的 attr 名找不到来源字段而丢掉身份规则。
        from services.direct_mapping_proposal import _build_identity_rule
        identity_rule = _build_identity_rule(
            table_name, identity_columns, datasource_id=datasource_id
        )
        if identity_rule:
            draft["identity_rule"] = identity_rule
    return {"object": draft, "excluded_columns": excluded}


def build_draft_payload_from_tables(
    tables: Sequence[Mapping[str, Any]],
    *,
    domain: str = "",
    include_system_fields: bool = True,
    max_tables: int = 0,
    decision: str = "core_object",
    decision_reason: str = "",
) -> dict[str, Any]:
    """**纯函数**：多张源表 → 一份草稿载荷（可直接交给 `save_draft` 段内合并）。

    同时写**对象边界决策**（`object_decisions`）：平台的写门禁要求"批量新增对象必须逐表说明
    为什么建成对象"（`missing_object_boundary_decisions`，≥3 个一表一对象的批次会拦）。
    确定性生成恰恰就是"一表一对象"，所以理由必须由生成方给出，而且是真话：
    这些表是按判据（有主键、字段有注释、不宽、不在字段重叠簇）挑出来的。
    """
    selected = [table for table in (tables or []) if _text(table.get("table_name"))]
    truncated = bool(max_tables) and len(selected) > int(max_tables)
    if truncated:
        selected = selected[: int(max_tables)]
    objects: list[dict[str, Any]] = []
    generated: list[dict[str, Any]] = []
    excluded_columns: list[dict[str, str]] = []
    object_decisions: list[dict[str, Any]] = []
    reason = _text(decision_reason) or "确定性 1:1 直映：该表有主键、字段有注释、列数不宽、不与其它表字段重叠，按核心对象建"
    for table in selected:
        built = build_object_draft_from_table(
            table, domain=domain, include_system_fields=include_system_fields
        )
        obj = built["object"]
        objects.append(obj)
        object_decisions.append({
            "source_table": _text(table.get("table_name")),
            "decision": _text(decision) or "core_object",
            "reason": reason,
        })
        generated.append({
            "datasource_id": int(table.get("datasource_id") or 0),
            "table_name": _text(table.get("table_name")),
            "class_name": obj["class_name"],
            "name_zh": obj["name_zh"],
            "attribute_count": len(obj["attributes"]),
            "identity_columns": obj.get("identity_columns") or [],
            "excluded_column_count": len(built["excluded_columns"]),
        })
        for field_name in built["excluded_columns"]:
            excluded_columns.append({"table_name": _text(table.get("table_name")), "field_name": field_name})
    payload: dict[str, Any] = {
        "objects": objects,
        "include_relationships": False,
        "object_decisions": object_decisions,
    }
    domains: list[dict[str, Any]] = []
    if _text(domain):
        domains.append({"domain_key": _text(domain), "name_zh": _text(domain)})
        payload["domains"] = domains
    return {
        "payload": payload,
        "generated": generated,
        "excluded_columns": excluded_columns,
        "summary": {
            "table_count": len(objects),
            "attribute_count": sum(len(obj["attributes"]) for obj in objects),
            "excluded_column_count": len(excluded_columns),
            "truncated": truncated,
            "max_tables": int(max_tables or 0),
        },
    }


def _source_ref_of(attribute: Mapping[str, Any]) -> dict[str, Any]:
    # 与画布同一口径（复用画布的私有助手，避免两处漂移）
    from services.manual_modeling_canvas import _source_ref_of as canvas_source_ref_of

    return canvas_source_ref_of(attribute)


def _issue(level: str, code: str, path: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"level": level, "code": code, "path": path, "message": message, **extra}


def diagnose_draft_payload(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    """**纯结构诊断**（不连库）：草稿自身写错的地方，逐条带 `path` 定位。

    这是"编译报错能指到草稿哪一行"的实现：AI 拿着 path 改草稿再编译，
    而不是收到一句"整批拒绝"。
    """
    payload = payload or {}
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if "joint_preparation" in payload:
        from services.derived_instance_dataset import InstanceDerivation
        from services.joint_preparation_commands import PreparationPlan
        from services.joint_instance_extraction import validate_result_keys

        try:
            request = PreparationPlan.model_validate(payload["joint_preparation"])
            derivation = InstanceDerivation.model_validate(request.instance_derivation)
            if derivation.kind != "joint_extract" or set(payload) != {"joint_preparation"}:
                raise ValueError("联合抽取计划请使用独立草稿")
            validate_result_keys(derivation.model_dump(exclude_none=True), derivation.joint_extraction, request.key_fields)
        except ValueError as exc:
            errors.append(_issue(LEVEL_ERROR, "invalid_joint_plan", "payload.joint_preparation", str(exc)))
        return {"ok": not errors, "errors": errors, "warnings": [], "stats": {"joint_preparations": 1}}

    objects = _as_list(payload.get("objects"))
    domains = _as_list(payload.get("domains"))
    if not objects and not domains:
        errors.append(_issue(
            LEVEL_ERROR, "E_EMPTY_DRAFT", "payload",
            "草稿里既没有对象也没有业务域：至少给出一个对象（对象桶）或一个域",
        ))

    # 对象边界决策：平台写门禁要求"批量新增对象必须逐表说明为什么建成对象"，
    # ≥3 个"一表一对象"的批次会被拦（missing_object_boundary_decisions）。
    # 在编译期就报出来，调用方才能带着位置改草稿，而不是落库到一半被拒。
    decided_tables = {
        _text(_as_mapping(item).get("source_table") or _as_mapping(item).get("table_name") or _as_mapping(item).get("table"))
        for item in _as_list(payload.get("object_decisions"))
        if _text(_as_mapping(item).get("decision") or _as_mapping(item).get("classification") or _as_mapping(item).get("boundary_type"))
        and _text(_as_mapping(item).get("reason") or _as_mapping(item).get("business_reason") or _as_mapping(item).get("rationale"))
    }
    one_table_objects = [
        (_text(_as_mapping(item).get("table_name")), f"objects[{index}]")
        for index, item in enumerate(objects)
        if isinstance(item, Mapping) and _text(_as_mapping(item).get("table_name"))
        and len(_as_list(_as_mapping(item).get("source_refs")) or [1]) <= 1
    ]
    if len(one_table_objects) >= 3 and len({name for name, _ in one_table_objects}) >= 3:
        missing = [path for name, path in one_table_objects if name not in decided_tables]
        if missing:
            warnings.append(_issue(
                LEVEL_WARNING, "W_OBJECT_BOUNDARY_DECISIONS_MISSING", missing[0],
                f"这一批 {len(one_table_objects)} 个对象接近「一表一对象」，但 {len(missing)} 张来源表没有对象边界决策："
                "平台的写门禁要求逐表说明为什么建成对象（core_object / event_or_fact_object）以及业务理由；"
                "要么补 object_decisions，要么按边界把该表并入已有对象",
                missing_paths=missing[:20],
            ))

    object_paths: dict[str, str] = {}
    attribute_count = 0
    for index, raw in enumerate(objects):
        path = f"objects[{index}]"
        if not isinstance(raw, Mapping):
            errors.append(_issue(LEVEL_ERROR, "E_OBJECT_NOT_OBJECT", path, "对象必须是 JSON 对象"))
            continue
        class_name = _text(raw.get("class_name") or raw.get("existing_class_name"))
        table_name = _text(raw.get("table_name"))
        if not class_name and not table_name:
            errors.append(_issue(
                LEVEL_ERROR, "E_OBJECT_NO_IDENTITY", path,
                "对象既没有 class_name 也没有 table_name，无法确定它是谁",
            ))
        label = _text(raw.get("name_zh")) or class_name or table_name or path
        identity_key = class_name or table_name
        if identity_key:
            if identity_key in object_paths:
                errors.append(_issue(
                    LEVEL_ERROR, "E_DUPLICATE_OBJECT", path,
                    f"对象 `{identity_key}` 在草稿里出现了两次（另见 {object_paths[identity_key]}）：合并成一个对象桶",
                    object=label,
                ))
            else:
                object_paths[identity_key] = path

        attributes = _as_list(raw.get("attributes"))
        seen_attrs: dict[str, str] = {}
        for attr_index, attribute in enumerate(attributes):
            attr_path = f"{path}.attributes[{attr_index}]"
            if not isinstance(attribute, Mapping):
                errors.append(_issue(LEVEL_ERROR, "E_ATTRIBUTE_NOT_OBJECT", attr_path, "属性必须是 JSON 对象"))
                continue
            attribute_count += 1
            name_en = _text(attribute.get("name_en") or attribute.get("name"))
            attr_key = _attr_key_of(attribute)
            if not name_en:
                errors.append(_issue(
                    LEVEL_ERROR, "E_ATTRIBUTE_NO_NAME_EN", attr_path,
                    "属性缺少英文技术名（name_en）", object=label,
                ))
            if not _source_ref_of(attribute):
                errors.append(_issue(
                    LEVEL_ERROR, "E_ATTRIBUTE_NO_SOURCE", attr_path,
                    "属性没有绑定来源字段：草稿只写有来源的字段，派生/手工属性请先确认来源口径",
                    object=label, attribute=name_en or attr_key,
                ))
            if attr_key:
                if attr_key in seen_attrs:
                    errors.append(_issue(
                        LEVEL_ERROR, "E_DUPLICATE_ATTRIBUTE", attr_path,
                        f"属性 `{attr_key}` 在同一个对象里出现了两次（另见 {seen_attrs[attr_key]}）",
                        object=label, attribute=attr_key,
                    ))
                else:
                    seen_attrs[attr_key] = attr_path
        if not attributes and not bool(raw.get("existing")):
            warnings.append(_issue(
                LEVEL_WARNING, "W_OBJECT_WITHOUT_ATTRIBUTE", path,
                "这个对象没有任何属性：会建出一个空对象", object=label,
            ))
        # 有源对象必须有身份口径；generate 对无主键表会生成无身份对象，
        # 以前 preview 仍报 apply_ready=true，落库/发布才失败。
        source_backed = bool(table_name) or bool(raw.get("source_refs"))
        has_identity = bool(
            _as_mapping(raw.get("identity_rule")).get("id_expression")
            or _as_mapping(raw.get("identity_rule")).get("source_key_fields")
            or _as_mapping(raw.get("identity_rule")).get("source_columns")
            or _as_mapping(raw.get("identity")).get("field_name")
            or _as_list(raw.get("identity_columns"))
            or any(
                isinstance(item, Mapping) and item.get("is_identity") is True
                for item in attributes
            )
        )
        if source_backed and not bool(raw.get("existing")) and not has_identity:
            errors.append(_issue(
                LEVEL_ERROR,
                "E_SOURCE_OBJECT_NO_IDENTITY",
                path,
                "有来源表的对象没有唯一标识：generate 遇到无主键表时会生成空身份；"
                "请先补主键/身份规则，或改用不含该表的手工草稿。",
                object=label,
            ))

    domain_keys: dict[str, str] = {}
    for index, raw in enumerate(domains):
        path = f"domains[{index}]"
        if not isinstance(raw, Mapping):
            errors.append(_issue(LEVEL_ERROR, "E_DOMAIN_NOT_OBJECT", path, "业务域必须是 JSON 对象"))
            continue
        domain_key = _text(raw.get("domain_key") or raw.get("name"))
        if not domain_key:
            errors.append(_issue(LEVEL_ERROR, "E_DOMAIN_NO_KEY", path, "业务域缺少 domain_key"))
            continue
        if domain_key in domain_keys:
            errors.append(_issue(
                LEVEL_ERROR, "E_DUPLICATE_DOMAIN", path,
                f"业务域 `{domain_key}` 出现了两次（另见 {domain_keys[domain_key]}）",
            ))
        else:
            domain_keys[domain_key] = path

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "object_count": len([item for item in objects if isinstance(item, Mapping)]),
            "attribute_count": attribute_count,
            "domain_count": len(domain_keys),
        },
    }


def diagnose_plan(plan: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """**计划派生诊断**：编译器准备写入时被跳过 / 被范围裁掉 / 建不出来的项。

    这些正是"静默丢失"的高发点（属性来源字段不存在、来源表不在建模范围、
    身份规则被忽略、关系候选对不上端点），一律带出处报出来。
    """
    plan = plan or {}
    issues: list[dict[str, Any]] = []
    for item in _as_list(plan.get("skipped_attributes")):
        item = _as_mapping(item)
        issues.append(_issue(
            LEVEL_WARNING, "W_ATTRIBUTE_SKIPPED", "plan.skipped_attributes",
            _text(item.get("reason")) or "属性被跳过",
            object=_text(item.get("object")), attribute=_text(item.get("name_en")),
        ))
    for item in _as_list(plan.get("out_of_scope_tables")):
        item = _as_mapping(item)
        issues.append(_issue(
            LEVEL_WARNING, "W_TABLE_OUT_OF_SCOPE", "plan.out_of_scope_tables",
            _text(item.get("reason")) or "来源表不在建模范围内",
            table=_text(item.get("table_name")), datasource_id=item.get("datasource_id"),
        ))
    for item in _as_list(plan.get("skipped_relationships")):
        item = _as_mapping(item)
        issues.append(_issue(
            LEVEL_WARNING, "W_RELATIONSHIP_SKIPPED", "plan.skipped_relationships",
            _text(item.get("reason")) or "关系候选被跳过",
            source_table=_text(item.get("source_table")), target_table=_text(item.get("target_table")),
        ))
    return issues


def diff_plan_against_model(
    plan: Mapping[str, Any] | None,
    *,
    existing_entity_keys: Sequence[str] = (),
    existing_attribute_keys: Mapping[str, Sequence[str]] | None = None,
    existing_relationship_keys: Sequence[str] = (),
) -> dict[str, Any]:
    """**纯函数**：草稿计划 vs 当前本体，算出将新增 / 修改 / 保持什么。

    `existing_attribute_keys` 形如 `{entity_key: [attr_key, ...]}`。
    草稿不会删除任何东西（删除走本体树的确定性入口），这里如实说明。
    """
    plan = plan or {}
    entity_keys = {_text(key) for key in existing_entity_keys if _text(key)}
    attribute_keys = {
        _text(key): {_text(item) for item in (values or []) if _text(item)}
        for key, values in (existing_attribute_keys or {}).items()
    }
    relationship_keys = {_text(key) for key in existing_relationship_keys if _text(key)}

    new_objects: list[dict[str, Any]] = []
    updated_objects: list[dict[str, Any]] = []
    new_attributes: list[dict[str, Any]] = []
    updated_attributes: list[dict[str, Any]] = []
    for obj in _as_list(plan.get("objects")):
        entity = _as_mapping(_as_mapping(obj).get("entity"))
        class_name = _text(entity.get("class_name"))
        if not class_name:
            continue
        exists = class_name in entity_keys
        known = attribute_keys.get(class_name, set())
        obj_new: list[str] = []
        obj_updated: list[str] = []
        for attribute in _as_list(entity.get("attributes")):
            attr_key = _attr_key_of(_as_mapping(attribute))
            if not attr_key:
                continue
            if attr_key in known:
                obj_updated.append(attr_key)
                updated_attributes.append({"object": class_name, "attribute": attr_key})
            else:
                obj_new.append(attr_key)
                new_attributes.append({"object": class_name, "attribute": attr_key})
        row = {
            "class_name": class_name,
            "name_zh": _text(entity.get("name_zh")),
            "attribute_count": len(obj_new) + len(obj_updated),
            "new_attributes": obj_new,
            "updated_attributes": obj_updated,
        }
        (updated_objects if exists else new_objects).append(row)

    new_relationships: list[dict[str, Any]] = []
    existing_relationships: list[dict[str, Any]] = []
    for item in _as_list(plan.get("relationships")):
        item = _as_mapping(item)
        key = _text(item.get("relationship_key") or item.get("key"))
        row = {
            "source_table": _text(item.get("source_table")),
            "target_table": _text(item.get("target_table")),
            "predicate_zh": _text(item.get("predicate_zh") or item.get("predicate")),
        }
        if key and key in relationship_keys:
            existing_relationships.append(row)
        else:
            new_relationships.append(row)

    return {
        "new_objects": new_objects,
        "updated_objects": updated_objects,
        "new_attributes": new_attributes,
        "updated_attributes": updated_attributes,
        "new_relationships": new_relationships,
        "existing_relationships": existing_relationships,
        "removed": [],
        "removed_note": "建模草稿只声明新增/更新；删除对象、属性、关系仍走本体树的确定性入口，不在这里隐式删除。",
        "summary": {
            "new_object_count": len(new_objects),
            "updated_object_count": len(updated_objects),
            "new_attribute_count": len(new_attributes),
            "updated_attribute_count": len(updated_attributes),
            "new_relationship_count": len(new_relationships),
            "existing_relationship_count": len(existing_relationships),
            "removed_count": 0,
        },
    }


async def _load_existing_model_index(
    db: AsyncSession, *, ontology_id: int
) -> tuple[list[str], dict[str, list[str]], list[str]]:
    entity_rows = (
        (await db.execute(select(OntologyEntity).where(OntologyEntity.ontology_id == int(ontology_id))))
        .scalars()
        .all()
    )
    entity_keys = [str(row.entity_key or "") for row in entity_rows]
    entity_key_by_id = {int(row.id): str(row.entity_key or "") for row in entity_rows}
    attribute_rows = (
        (await db.execute(select(OntologyAttribute).where(OntologyAttribute.ontology_id == int(ontology_id))))
        .scalars()
        .all()
    )
    attributes: dict[str, list[str]] = {}
    for row in attribute_rows:
        entity_key = entity_key_by_id.get(int(row.entity_id or 0), "")
        if not entity_key:
            continue
        attributes.setdefault(entity_key, []).append(str(row.attr_key or ""))
    relationship_rows = (
        (
            await db.execute(
                select(OntologyRelationship).where(OntologyRelationship.ontology_id == int(ontology_id))
            )
        )
        .scalars()
        .all()
    )
    return entity_keys, attributes, [str(row.relationship_key or "") for row in relationship_rows]


def _draft_to_dict(row: OntologyModelingDraft) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "project_id": row.project_id,
        "ontology_id": row.ontology_id,
        "draft_key": str(row.draft_key or ""),
        "revision": int(row.revision or 1),
        "title": row.title,
        "status": str(row.status or DRAFT_STATUS_DRAFT),
        "payload": row.payload or {},
        "summary": row.summary or {},
        "last_preview": row.last_preview or {},
        "last_error": row.last_error or {},
        "created_by": row.created_by,
        "created_by_conversation_id": row.created_by_conversation_id,
        "created_by_agent_run_id": row.created_by_agent_run_id,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def _find_draft(
    db: AsyncSession, *, ontology_id: int, draft_id: int = 0, draft_key: str = ""
) -> OntologyModelingDraft | None:
    query = select(OntologyModelingDraft).where(
        OntologyModelingDraft.ontology_id == int(ontology_id)
    )
    if draft_id:
        query = query.where(OntologyModelingDraft.id == int(draft_id))
    elif draft_key:
        query = query.where(OntologyModelingDraft.draft_key == _text(draft_key))
    else:
        return None
    return (await db.execute(query)).scalars().first()


async def resolve_draft_ontology_id(
    db: AsyncSession, *, project_id: int, ontology_id: int = 0, user_id: int | None = None
) -> int:
    """草稿必须挂在一个本体上（`ontology_id` 是 NOT NULL 外键）。

    没传本体 id 时取项目最近一版；项目还没有本体时就按标准骨架建一个空本体
    （与写工具的作用域解析同口径，避免"还没建模所以连草稿都存不下"）。
    """
    resolved = await _resolve_existing_ontology_id(db, project_id=int(project_id), ontology_id=int(ontology_id or 0))
    if resolved:
        return resolved
    if ontology_id:
        raise ValueError("指定本体不属于当前项目")
    from app.models import OntologyModel

    model = OntologyModel(
        project_id=int(project_id),
        namespace=f"project_{int(project_id)}_ontology",
        model_json={
            "classes": [],
            "relationships": [],
            "domains": [],
            "constraints": [],
            "metadata": {
                "created_by": "modeling_draft",
                "creation_reason": "first_modeling_draft_save",
            },
        },
        version="v0.1",
        status="draft",
        confidence=0,
        created_by=user_id,
    )
    db.add(model)
    await db.flush()
    return int(model.id)


async def _resolve_existing_ontology_id(db: AsyncSession, *, project_id: int, ontology_id: int) -> int:
    """只读解析：调用方常只给 project_id（编辑器里的路由就是按项目走的）。"""
    if ontology_id:
        if not project_id:
            return int(ontology_id)
        from app.models import OntologyModel

        model_id = await db.scalar(select(OntologyModel.id).where(
            OntologyModel.id == int(ontology_id), OntologyModel.project_id == int(project_id),
        ))
        return int(model_id or 0)
    if not project_id:
        return 0
    from services.quick_table_mapping import _resolve_ontology_id

    return int(
        await _resolve_ontology_id(db, project_id=int(project_id), ontology_id=0) or 0
    )


async def generate_draft_from_tables(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    user_id: int | None = None,
    draft_key: str = "modeling-draft",
    title: str = "",
    table_names: Sequence[str] = (),
    datasource_ids: Sequence[int] = (),
    dispositions: Sequence[str] = ("mechanical_direct",),
    domain: str = "",
    include_system_fields: bool = True,
    max_tables: int = 20,
) -> dict[str, Any]:
    """**确定性生成草稿**（零 LLM）：把"该机械直映的表"直接写成草稿对象，段内合并进草稿。

    - 不传 `table_names` 时先跑前置扫描，按 `dispositions` 挑表（默认 `mechanical_direct`）；
    - 传了 `table_names` 就按给定表生成（不跑扫描，调用方自己知道要哪些）；
    - 生成的量与排除项都如实回报（`summary` / `excluded_columns`），截断也标出来。
    """
    from services.modeling_prescan import (
        DISPOSITION_MECHANICAL,
        build_scan_report,
        load_scan_tables,
    )

    allowed = {_text(item) for item in (dispositions or ()) if _text(item)} or {DISPOSITION_MECHANICAL}
    scan_report: dict[str, Any] | None = None
    wanted_names = [_text(item) for item in (table_names or []) if _text(item)]
    if wanted_names:
        tables, truncated = await load_scan_tables(
            db,
            project_id=int(project_id),
            datasource_ids=datasource_ids,
            table_names=wanted_names,
            max_tables=0,
        )
        missing = sorted(set(wanted_names) - {_text(item["table_name"]) for item in tables})
    else:
        tables, _ = await load_scan_tables(
            db, project_id=int(project_id), datasource_ids=datasource_ids
        )
        scan_report = build_scan_report(tables)
        picked = {
            (int(plan["datasource_id"]), _text(plan["table_name"]))
            for plan in scan_report["table_plans"]
            if plan["disposition"] in allowed
        }
        tables = [
            table for table in tables
            if (int(table.get("datasource_id") or 0), _text(table.get("table_name"))) in picked
        ]
        truncated = False
        missing = []

    built = build_draft_payload_from_tables(
        tables,
        domain=domain,
        include_system_fields=include_system_fields,
        max_tables=max_tables,
        decision_reason=(
            "确定性 1:1 直映：该表有主键、字段有注释、列数不宽、不与其它表字段重叠"
            "（由前置扫描判为可机械直映）"
            if not wanted_names
            else "确定性 1:1 直映：调用方按表名指定该表建成核心对象"
        ),
    )
    if not built["payload"]["objects"]:
        return {
            "success": False,
            "error": (
                "没有可生成的对象：给定表里没有可直映的表"
                if wanted_names
                else f"扫描结果里没有 disposition ∈ {sorted(allowed)} 的表（先跑建模前置扫描看看）"
            ),
            "generated": [],
            "summary": built["summary"],
        }

    # 半成品模型：先按物理来源表对齐已有对象/属性，不能把已有对象按表名再建一遍。
    reuse = await _reuse_existing_model_objects(
        db, ontology_id=int(ontology_id or 0), payload=built["payload"]
    )
    if not reuse["payload"].get("objects"):
        return {
            "success": False,
            "error": (
                "这些表都对应多个已有对象（宽表拆分/多对象共用来源），不能自动生成草稿；"
                "请显式指定对象或用手工草稿。"
            ),
            "generated": [],
            "reuse_conflicts": reuse["conflicts"],
            "summary": built["summary"],
        }
    built["payload"] = reuse["payload"]
    built["generated"] = reuse["generated"]
    identity_missing: list[dict[str, Any]] = []
    for obj in built["payload"].get("objects") or []:
        if not isinstance(obj, Mapping) or bool(obj.get("existing")):
            continue
        if (
            not _as_list(obj.get("identity_columns"))
            and not _as_mapping(obj.get("identity_rule"))
            and not any(
                isinstance(item, Mapping) and item.get("is_identity") is True
                for item in _as_list(obj.get("attributes"))
            )
        ):
            identity_missing.append({
                "table_name": _text(obj.get("table_name")),
                "class_name": _text(obj.get("class_name")),
                "reason": "没有主键/身份字段；generate 不能自动确定唯一标识",
            })
    if identity_missing:
        return {
            "success": False,
            "error": (
                "以下表没有主键/身份字段，不能自动生成可落库草稿；"
                "请先补主键或身份规则，或改用显式手工草稿："
                + "、".join(item["table_name"] for item in identity_missing[:20])
            ),
            "identity_missing_tables": identity_missing,
            "generated": built["generated"],
            "reuse_conflicts": reuse["conflicts"],
            "summary": built["summary"],
        }

    saved = await save_draft(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id or 0),
        draft_key=draft_key,
        payload=built["payload"],
        title=title,
        user_id=user_id,
        merge=True,
    )
    return {
        "success": True,
        "engine": ENGINE_KEY,
        "draft": saved["draft"],
        "diagnosis": saved["diagnosis"],
        "generated": built["generated"],
        "excluded_columns": built["excluded_columns"],
        "missing_tables": missing,
        "reused_objects": reuse["reused"],
        "reuse_conflicts": reuse["conflicts"],
        "summary": {
            **built["summary"],
            "draft_object_count": len((saved["draft"].get("payload") or {}).get("objects") or []),
            "reused_object_count": len(reuse["reused"]),
            "reuse_conflict_count": len(reuse["conflicts"]),
            "source": "table_names" if wanted_names else "prescan",
            "dispositions": sorted(allowed),
            "include_system_fields": bool(include_system_fields),
        },
        "scan_summary": (scan_report or {}).get("summary"),
    }


async def list_drafts(
    db: AsyncSession, *, ontology_id: int, project_id: int = 0
) -> list[dict[str, Any]]:
    resolved = await _resolve_existing_ontology_id(
        db, project_id=int(project_id or 0), ontology_id=int(ontology_id or 0)
    )
    if not resolved:
        return []
    rows = (
        (
            await db.execute(
                select(OntologyModelingDraft)
                .where(OntologyModelingDraft.ontology_id == int(resolved))
                .order_by(OntologyModelingDraft.updated_at.desc(), OntologyModelingDraft.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            **_draft_to_dict(row),
            # 列表不带正文，避免把几十个对象的草稿塞进上下文
            "payload": {},
            "has_payload": bool(row.payload),
        }
        for row in rows
    ]


def _attach_object_decisions_from_decision_list(payload: Mapping[str, Any]) -> dict[str, Any]:
    """决策清单里**已定稿**的对象边界 → 写门禁要的 `object_decisions`（不新增契约）。

    口径（见 `docs/architecture/2026-10-01-建模范围与结构预扫口径.md` §9）：清单上的
    「接受/拒绝」与「允许批量写对象」是同一件事的两种表达，所以人在清单上定稿之后，
    草稿不必再重复声明一遍边界依据。折叠规则完全落在 `modeling_decisions` 里
    （只输出 `state=accepted` 且 `boundary ∈ {core_object, event_or_fact_object}` 的条目，
    逐个与写门禁允许值逐字一致），这里只做接线，不复制一份判定。

    调用方**自带** `object_decisions` 时以调用方为准（AI 生成路径带的是扫描判据，
    比人的裁决更具体，不该被清单覆盖）。

    注意：带了 `decisions` 就一定**写出** `object_decisions` 这个键（哪怕是空数组）。
    否则人把已接受的裁决撤销后，合并时会保留上一轮那份陈旧的门禁依据——
    "清单里没有接受的对象"必须表达成"没有授权写对象"，而不是"沿用上次的授权"。
    """
    decisions = payload.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        return dict(payload)
    if payload.get("object_decisions"):
        return dict(payload)
    folded = to_object_boundary_decisions([item for item in decisions if isinstance(item, Mapping)])
    return {**payload, "object_decisions": folded}


def revision_conflict(*, expected_revision: int, current_revision: int) -> bool:
    """乐观并发（CAS）判定：`expected_revision > 0` 且与当前 revision 不一致 → 冲突。

    `expected_revision = 0` 表示调用方不做校验（向后兼容，行为与加 CAS 之前一致）。
    """
    expected = int(expected_revision or 0)
    if expected <= 0:
        return False
    return int(current_revision or 1) != expected


async def save_draft(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    draft_key: str,
    payload: Mapping[str, Any] | None = None,
    title: str = "",
    user_id: int | None = None,
    conversation_id: str = "",
    agent_run_id: str = "",
    replace: bool = False,
    merge: bool = True,
    expected_revision: int = 0,
) -> dict[str, Any]:
    """把一批建模意图写进草稿（同一个 `draft_key` 反复保存 = 同一份草稿的修订）。

    `merge=True`（默认）时按对象/域/关系键做**段内合并**：AI 分几轮补对象时，
    后一轮只带自己那几个对象即可，不会把前面的对象抹掉；`replace=True` 整份重写。

    `expected_revision > 0` 时做**乐观并发（CAS，2026-10-09）**：草稿当前 revision
    与它不一致 → 不写库，返回 `{"success": False, "conflict": True, "draft": {...}}`。
    这是为了 `payload.decisions` 这种**整键覆盖**的字段：多个入口（画布边界面板、
    建模决策清单）并发保存时，没有 CAS 就会把对方刚做的裁决整片抹掉，而它是写门禁
    `object_decisions` 的依据 —— 等于静默改门禁口径。
    """
    key = _text(draft_key) or "modeling-draft"
    payload = _attach_object_decisions_from_decision_list(dict(payload or {}))
    structural = diagnose_draft_payload(payload)
    if "remapping" in payload:
        from services.ontology_remapping import RemappingChanges

        payload["remapping"] = RemappingChanges.model_validate(payload["remapping"]).model_dump(mode="json", exclude_none=True)
        structural = {"ok": True, "stats": {}, "errors": []}
    ontology_id = await resolve_draft_ontology_id(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), user_id=user_id
    )
    from services.modeling_operation_feedback import lock_modeling_write

    await lock_modeling_write(db, project_id, ontology_id)
    row = await _find_draft(db, ontology_id=int(ontology_id), draft_key=key)
    if row is not None and revision_conflict(
        expected_revision=int(expected_revision or 0),
        current_revision=int(row.revision or 1),
    ):
            # 冲突：不落库，把当前版本回给调用方（它重读合并后重试）
            return {
                "success": False,
                "conflict": True,
                "expected_revision": int(expected_revision),
                "draft": _draft_to_dict(row),
            }
    if row is None:
        row = OntologyModelingDraft(
            ontology_id=int(ontology_id),
            project_id=int(project_id),
            draft_key=key,
            revision=1,
            payload=payload,
            created_by=user_id,
            created_by_conversation_id=_text(conversation_id) or None,
            created_by_agent_run_id=_text(agent_run_id) or None,
        )
        db.add(row)
    else:
        current = dict(row.payload or {})
        if replace or not merge:
            next_payload = payload
        else:
            next_payload = _merge_draft_payload(current, payload)
        row.payload = next_payload
        row.revision = int(row.revision or 1) + 1
        row.updated_at = datetime.utcnow()
    if title:
        row.title = _text(title)[:400]
    # 结构性错误只记录、不落 status=failed：草稿本来就是"边写边改"的工作稿，
    # 真正的把关在 preview / apply（那时必须 ok 才允许落库）。
    row.summary = {**structural["stats"], "structural_ok": structural["ok"]}
    row.last_error = {"errors": structural["errors"]} if structural["errors"] else {}
    if row.status == DRAFT_STATUS_APPLIED:
        row.status = DRAFT_STATUS_DRAFT
    await db.commit()
    await db.refresh(row)
    return {
        "success": True,
        "draft": _draft_to_dict(row),
        "diagnosis": structural,
        "merge": bool(merge) and not replace,
    }


def _merge_draft_payload(current: Mapping[str, Any], incoming: Mapping[str, Any]) -> dict[str, Any]:
    """段内合并：对象按 class_name/table_name，域按 domain_key，其余键覆盖。"""
    merged = dict(current or {})

    def _object_key(item: Mapping[str, Any]) -> str:
        return _text(item.get("class_name") or item.get("existing_class_name") or item.get("table_name"))

    def _domain_key(item: Mapping[str, Any]) -> str:
        return _text(item.get("domain_key") or item.get("name"))

    for field, key_fn in (("objects", _object_key), ("domains", _domain_key)):
        if field not in incoming:
            continue
        existing = [_as_mapping(item) for item in _as_list(merged.get(field))]
        index = {key_fn(item): pos for pos, item in enumerate(existing) if key_fn(item)}
        for raw in _as_list(incoming.get(field)):
            item = _as_mapping(raw)
            key = key_fn(item)
            if key and key in index:
                existing[index[key]] = {**existing[index[key]], **item}
            else:
                if key:
                    index[key] = len(existing)
                existing.append(item)
        merged[field] = existing
    # 其余键覆盖（docstring 的口径，2026-10-01 修正）：
    # 原实现只放行了 include_relationships / scope_hash，**其余键被静默丢掉**——
    # 「决策清单」的裁决落在 `payload.decisions` 上，会因此在保存时无声消失
    # （`/modeling-drafts` 保存 → 合并 → 读回来还是空的）。这里按 docstring 补齐，
    # 未列出的键一律以 incoming 覆盖 current（objects/domains 已在上方段内合并）。
    for field, value in incoming.items():
        if field in ("objects", "domains"):
            continue
        merged[field] = value
    return merged


def _empty_draft_shell(*, ontology_id: int, project_id: int, draft_key: str) -> dict[str, Any]:
    """「还没有草稿」的**空壳**（读接口专用，不是数据库行）。

    为什么要返回空壳而不是 404（2026-10-19 用户报「拖到右侧画布报草稿不存在」）：
    画布每次打开/每次改动后都会先 **read** 一次未提交草稿（`loadWip` / `saveWipBackend`），
    而「项目还没有本体」「第一次拖东西还没落过草稿」都是**正常的初始态**，不是错误。
    原来 read 在存不到行时返回 `success:false`，REST 再翻成 HTTP 404，前端全局拦截器就弹一条
    「草稿不存在（该项目还没有本体）」的红色 toast —— 用户在 0→1 建模型的第一步先被骂一顿。
    现在统一返回 `success:true + 空 payload + revision=0`：调用方按「这份草稿还没写」处理，
    真正的懒创建发生在第一次 `save_draft`（它内部会 ensure 本体）。
    """
    return {
        "success": True,
        "draft": {
            "id": 0,
            "project_id": int(project_id or 0),
            "ontology_id": int(ontology_id or 0),
            "draft_key": _text(draft_key),
            "revision": 0,
            "title": "",
            "status": DRAFT_STATUS_DRAFT,
            "payload": {},
            "summary": {},
            "last_preview": {},
            "last_error": {},
            "created_by": None,
            "created_by_conversation_id": None,
            "created_by_agent_run_id": None,
            "applied_at": None,
            "created_at": None,
            "updated_at": None,
        },
        # 让调用方一眼分清「读到的空壳」和「真的存过一份草稿」，而不必比较 revision
        "draft_exists": False,
    }


async def read_draft(
    db: AsyncSession, *, ontology_id: int, draft_id: int = 0, draft_key: str = "", project_id: int = 0
) -> dict[str, Any]:
    resolved = await _resolve_existing_ontology_id(
        db, project_id=int(project_id or 0), ontology_id=int(ontology_id or 0)
    )
    if not resolved:
        # 项目还没有本体：读草稿是合法动作，按"空草稿"返回（首次保存时才 ensure 本体）
        return _empty_draft_shell(
            ontology_id=0, project_id=int(project_id or 0), draft_key=_text(draft_key)
        )
    row = await _find_draft(db, ontology_id=resolved, draft_id=draft_id, draft_key=draft_key)
    if row is None:
        return _empty_draft_shell(
            ontology_id=resolved, project_id=int(project_id or 0), draft_key=_text(draft_key)
        )
    return {"success": True, "draft": _draft_to_dict(row), "draft_exists": True}


async def discard_draft(
    db: AsyncSession, *, ontology_id: int, draft_id: int = 0, draft_key: str = "", project_id: int = 0
) -> dict[str, Any]:
    resolved = await _resolve_existing_ontology_id(
        db, project_id=int(project_id or 0), ontology_id=int(ontology_id or 0)
    )
    if not resolved:
        # 没有本体 ⇒ 也没有草稿可作废：幂等成功（不把"本来就没有"当错误）
        return {"success": True, "draft_id": 0, "status": "", "discarded": False}
    row = await _find_draft(
        db, ontology_id=resolved, draft_id=int(draft_id), draft_key=_text(draft_key)
    )
    if row is None:
        return {"success": True, "draft_id": 0, "status": "", "discarded": False}
    row.status = DRAFT_STATUS_DISCARDED
    row.updated_at = datetime.utcnow()
    await db.commit()
    return {"success": True, "draft_id": int(row.id), "status": row.status, "discarded": True}


async def compile_draft(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    draft_id: int = 0,
    draft_key: str = "",
    payload: Mapping[str, Any] | None = None,
    record_preview: bool = True,
) -> dict[str, Any]:
    """编译（只读）：结构诊断 + 计划 + 计划派生诊断 + 与当前本体的 diff。

    不写任何业务事实；`apply_ready=false` 时把"要怎么改"原样带回去。
    """
    row = None
    empty_draft = False
    if payload is None:
        ontology_id = await resolve_draft_ontology_id(
            db, project_id=int(project_id), ontology_id=int(ontology_id or 0)
        )
        row = await _find_draft(db, ontology_id=int(ontology_id), draft_id=int(draft_id), draft_key=draft_key)
        if row is None:
            # 还没存过草稿 = 合法初始态，不是 404（理由见 `_empty_draft_shell`）。
            # 按空草稿编译，并明确告诉调用方"它还是空的、不能落库"。
            empty_draft = True
            payload = {}
        else:
            payload = row.payload or {}

    if "joint_preparation" in payload:
        check = diagnose_draft_payload(payload)
        return {"success": check["ok"], "compile_ok": check["ok"], "apply_ready": False,
                "draft_kind": "joint_preparation", "errors": check["errors"], "warnings": [],
                "next_action": {"tool": "inspect_joint_extraction",
                                "arguments": {**payload["joint_preparation"], "mode": "preflight"}} if check["ok"] else None}

    if isinstance(payload.get("remapping"), dict):
        from services.ontology_remapping import remap_ontology

        try:
            impact = await remap_ontology(db, project_id=int(project_id), ontology_id=int(ontology_id),
                                          changes=payload["remapping"], actor=None, preview=True)
        except ValueError as exc:
            return {"success": False, "apply_ready": False, "error": str(exc)}
        return {"success": True, "apply_ready": True, "compile_ok": True, "ontology_id": ontology_id,
                "draft_id": int(row.id) if row else 0, "revision": int(row.revision) if row else 0,
                "preview": impact, "warnings": [], "errors": []}

    from services.manual_modeling_canvas import _build_plan, _public_plan

    structural = diagnose_draft_payload(payload)
    plan = await _build_plan(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id or 0),
        payload=payload or {},
    )
    resolved_ontology_id = int(plan.get("ontology_id") or ontology_id or 0)
    plan_issues = diagnose_plan(plan)
    entity_keys, attribute_keys, relationship_keys = await _load_existing_model_index(
        db, ontology_id=resolved_ontology_id
    )
    diff = diff_plan_against_model(
        plan,
        existing_entity_keys=entity_keys,
        existing_attribute_keys=attribute_keys,
        existing_relationship_keys=relationship_keys,
    )
    warnings = structural["warnings"] + plan_issues
    if empty_draft:
        # 空草稿不是错误，但**绝不能报成 apply_ready**：它没有任何可落库的对象。
        warnings = warnings + [
            _issue(LEVEL_WARNING, "empty_draft", "payload", "草稿还是空的：先把表或字段拖到右侧画布")
        ]
    compile_errors = structural["errors"] + [
        item for item in plan_issues if item["level"] == LEVEL_ERROR
    ]
    from services.modeling_identity_feedback import preview_identity_edits
    view = _public_plan(plan)
    result = {
        "success": True,
        "engine": ENGINE_KEY,
        "empty_draft": empty_draft,
        "ontology_id": resolved_ontology_id,
        "draft_id": int(row.id) if row is not None else int(draft_id or 0),
        "draft_key": str(row.draft_key) if row is not None else _text(draft_key),
        "revision": int(row.revision) if row is not None else 0,
        "compile_ok": not compile_errors,
        "apply_ready": not compile_errors and not warnings,
        "errors": compile_errors,
        "warnings": warnings,
        "plan_summary": plan.get("summary") or {},
        "diff": diff,
        "preview": {
            "identity_feedback": await preview_identity_edits(db, project_id, resolved_ontology_id,
                    [obj["entity"] for obj in plan.get("objects", []) if obj.get("entity", {}).get("identity_rule")]),
            "objects": view.get("objects") or [],
            "relationships": view.get("relationships") or [],
            "existing_relationships": view.get("existing_relationships") or [],
            "domains": view.get("domains") or [],
            "skipped_attributes": view.get("skipped_attributes") or [],
            "out_of_scope_tables": view.get("out_of_scope_tables") or [],
            "skipped_relationships": view.get("skipped_relationships") or [],
        },
    }
    if row is not None and record_preview:
        row.last_preview = {
            "revision": int(row.revision or 1),
            "compile_ok": result["compile_ok"],
            "apply_ready": result["apply_ready"],
            "error_count": len(compile_errors),
            "warning_count": len(warnings),
            "diff_summary": diff["summary"],
        }
        row.last_error = {"errors": compile_errors} if compile_errors else {}
        if row.status != DRAFT_STATUS_APPLIED:
            row.status = DRAFT_STATUS_PREVIEWED
        row.updated_at = datetime.utcnow()
        await db.commit()
    return result


async def apply_draft(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    user_id: int,
    draft_id: int = 0,
    draft_key: str = "",
    payload: Mapping[str, Any] | None = None,
    allow_skips: bool = False,
    expected_effect: str | None = None,
    confirm_identity=None,
) -> dict[str, Any]:
    """编译并通过门禁后**落库**（复用 `commit_canvas_modeling`：写门禁、建模范围、本体锁定全部照过）。

    默认**拒绝静默裁剪**：只要结构诊断有 error、或计划里出现被跳过/被裁掉的项，
    就直接拒绝并把这些项带回去，等调用方改草稿（`allow_skips=true` 才放行）。
    """
    compiled = await compile_draft(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        draft_id=int(draft_id),
        draft_key=draft_key,
        payload=payload,
    )
    if compiled.get("draft_kind") == "joint_preparation":
        return {**compiled, "success": False, "applied": False, "stage": "prepare_extraction",
                "message": "请从联合抽取预检进入试抽或正式执行。"}
    if compiled.get("success") is False:
        return compiled
    if not compiled["compile_ok"]:
        return {
            **compiled,
            "success": False,
            "stage": "compile",
            "error": f"草稿编译未通过：{len(compiled['errors'])} 处错误，改完再编译（errors 里有 path）",
            "applied": False,
        }
    if compiled["warnings"] and not allow_skips:
        skipped_attributes = compiled["preview"].get("skipped_attributes") or []
        out_of_scope = compiled["preview"].get("out_of_scope_tables") or []
        codes = sorted({str(item.get("code") or "") for item in compiled["warnings"] if item.get("code")})
        return {
            **compiled,
            "success": False,
            "stage": "gate",
            "error": (
                f"草稿里有 {len(compiled['warnings'])} 项需要先处理（{', '.join(codes) or '见 warnings'}）："
                f"属性会被跳过 {len(skipped_attributes)} 项、范围外来源表 {len(out_of_scope)} 项。"
                "默认不做静默裁剪：按 warnings 里的位置改草稿（或补 object_decisions），"
                "确认可接受时才显式 allow_skips=true"
            ),
            "applied": False,
        }

    # 编译结果给出的本体 id 才是权威的（调用方可能压根不知道 ontology_id，传的是 0）：
    # 草稿行与落库都必须用它，否则会"预览找得到草稿、落库却读不到正文"。
    resolved_ontology_id = int(compiled.get("ontology_id") or ontology_id or 0)
    row = await _find_draft(
        db, ontology_id=resolved_ontology_id, draft_id=int(draft_id), draft_key=draft_key
    )
    effective_payload = dict(payload) if payload is not None else dict((row.payload if row else {}) or {})
    if isinstance(effective_payload.get("remapping"), dict):
        from services.ontology_remapping import remap_ontology

        try:
            result = await remap_ontology(
                db, project_id=project_id, ontology_id=resolved_ontology_id,
                changes=effective_payload["remapping"], actor=user_id, preview=False,
                expected=expected_effect, confirm_identity=confirm_identity,
            )
        except ValueError as exc:
            return {"success": False, "applied": False, "error": str(exc), "stage": "gate"}
        if row is not None:
            row.status = DRAFT_STATUS_APPLIED
            row.applied_at = datetime.utcnow()
            row.updated_at = row.applied_at
            row.last_error = {}
        await db.commit()
        return {"success": True, "applied": True, **result}
    from services.manual_modeling_canvas import commit_canvas_modeling

    outcome = await commit_canvas_modeling(
        db,
        project_id=int(project_id),
        user_id=int(user_id),
        ontology_id=resolved_ontology_id,
        payload=effective_payload,
    )
    # 先落草稿状态再组装响应，否则响应里的 draft_status 会停在 previewed（真机踩过）
    if row is not None:
        if outcome.get("success") is False:
            row.last_error = {
                "stage": outcome.get("stage") or "apply",
                "error": outcome.get("error") or "落库失败",
            }
            row.status = DRAFT_STATUS_PREVIEWED
        else:
            row.status = DRAFT_STATUS_APPLIED
            row.applied_at = datetime.utcnow()
            row.last_error = {}
        row.updated_at = datetime.utcnow()
        await db.commit()
    return {
        "engine": ENGINE_KEY,
        "draft_id": int(row.id) if row is not None else int(draft_id or 0),
        "draft_key": str(row.draft_key) if row is not None else _text(draft_key),
        "draft_status": str(row.status) if row is not None else "",
        "diff": compiled.get("diff") or {},
        "warnings": compiled.get("warnings") or [],
        **outcome,
    }


__all__ = [
    "DRAFT_STATUS_APPLIED",
    "DRAFT_STATUS_DISCARDED",
    "DRAFT_STATUS_DRAFT",
    "DRAFT_STATUS_PREVIEWED",
    "ENGINE_KEY",
    "apply_draft",
    "build_draft_payload_from_tables",
    "build_object_draft_from_table",
    "compile_draft",
    "diff_plan_against_model",
    "diagnose_draft_payload",
    "diagnose_plan",
    "discard_draft",
    "generate_draft_from_tables",
    "list_drafts",
    "read_draft",
    "resolve_draft_class_name",
    "resolve_draft_ontology_id",
    "save_draft",
]

