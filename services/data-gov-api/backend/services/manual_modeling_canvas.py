"""手动建模画布：把「拖进对象桶」的结果确定性写进本体（零 LLM）。

画布交互产出的是**用户裁决过的**事实：
- 对象桶 = 一个本体对象（新建，或复用本体里已有的对象）；
- 拖进桶里的表/字段 = 该对象的属性（每个属性显式带来源字段引用，落库即生成字段映射）；
- 对象桶挂在业务域下 = 域的归属。

写入仍然复用唯一事实源 `services.direct_mapping_commit.commit_direct_mapping`：
对象/属性/域/关系走同一套适配器与写入门禁，画布不新造第二套落库路径。

与「一键直映」的关键差别只有一个，而且是有意的：
**对象带 `materialize_source_fields=False`，只写用户拖进来的字段**——画布的表达力就在
「一张表拆到两个对象」「两张表并进一个对象」「某些字段不要」，整表物化会把这些裁决抹平。

写入后调用 `finalize_ontology_write` 做确定性收尾（补字段映射 → 编译规则 → 定向校验），
让画布写完的对象与手动建模工作台写完的一样「直接可发布」。
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.direct_mapping_commit import commit_direct_mapping
from services.direct_mapping_proposal import (
    _build_identity_rule,
    _class_name,
    generate_direct_mapping_proposal,
)
from services.table_identity import IDENTITY_SOURCE_USER_CONFIRMED, resolve_table_identity
from services.quick_table_mapping import (
    _classify_scope,
    _load_existing_relationship_pairs,
    _norm_key,
    _resolve_ontology_id,
    _text,
    normalize_selections,
)

ENGINE_KEY = "manual_modeling_canvas/v1"


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _source_ref_of(attribute: Mapping[str, Any]) -> dict[str, Any]:
    """属性携带的来源字段引用（画布用 `source`，底稿回传时是 `source_field_refs`）。"""
    for key in ("source", "source_field_refs", "source_field_ref"):
        raw = attribute.get(key)
        for item in _as_list(raw):
            if not isinstance(item, Mapping):
                continue
            field_name = _text(item.get("field_name") or item.get("field") or item.get("column_name"))
            if not field_name:
                continue
            try:
                datasource_id = int(item.get("datasource_id") or 0)
            except (TypeError, ValueError):
                datasource_id = 0
            return {
                "datasource_id": datasource_id,
                "table_name": _text(item.get("table_name") or item.get("table")),
                "field_name": field_name,
                "mapping_type": _text(item.get("mapping_type")) or "direct",
            }
    return {}


def _origin_tables_of(obj: Mapping[str, Any]) -> list[dict[str, Any]]:
    """对象的来源表清单：显式 `origin_tables` 优先，其次从属性来源与 `source_refs` 推导。"""
    tables: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()

    def push(datasource_id: Any, table_name: Any) -> None:
        text = _text(table_name)
        try:
            source_id = int(datasource_id or 0)
        except (TypeError, ValueError):
            source_id = 0
        if not text or source_id <= 0:
            return
        key = (source_id, text)
        if key in seen:
            return
        seen.add(key)
        tables.append({"datasource_id": source_id, "table_name": text})

    for item in _as_list(obj.get("origin_tables")):
        if isinstance(item, Mapping):
            push(item.get("datasource_id"), item.get("table_name") or item.get("table"))
    for attribute in _as_list(obj.get("attributes")):
        if isinstance(attribute, Mapping):
            ref = _source_ref_of(attribute)
            if ref:
                push(ref.get("datasource_id"), ref.get("table_name"))
    for item in _as_list(obj.get("source_refs")):
        if isinstance(item, Mapping):
            push(item.get("datasource_id"), item.get("table_name") or item.get("table"))
    if not tables:
        push(obj.get("datasource_id"), obj.get("table_name"))
    return tables


_FieldIndex = dict[tuple[int, str, str], dict[str, Any]]
_TableKeys = dict[tuple[int, str], list[str] | None]


async def _load_schema_field_index(
    db: AsyncSession,
    *,
    project_id: int,
) -> tuple[_FieldIndex, _TableKeys]:
    """Load real columns and complete ordered identity keys in a single project-scoped query."""
    from app.models import DataSource, TableSchema

    rows = (
        await db.execute(
            select(TableSchema, DataSource)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == int(project_id))
        )
    ).all()
    return _schema_indexes(rows)


def _schema_indexes(rows) -> tuple[_FieldIndex, _TableKeys]:
    index: dict[tuple[int, str, str], dict[str, Any]] = {}
    # None means the canvas's unqualified table reference is ambiguous.
    keys: dict[tuple[int, str], list[str] | None] = {}
    for schema, datasource in rows:
        table_name = _text(schema.table_name)
        binding = (int(datasource.id), table_name)
        identity = resolve_table_identity(schema, config=datasource.config or {})
        fields = identity["fields"]
        pk = [_text(name) for name in _as_list(schema.primary_key)]
        if binding in keys:
            keys[binding] = None
        elif identity["excluded"] or identity["dropped_fields"] or (
            pk and identity["source"] != IDENTITY_SOURCE_USER_CONFIRMED and pk != fields
        ):
            keys[binding] = []
        else:
            keys[binding] = fields
        for column in schema.columns or []:
            if not isinstance(column, Mapping):
                continue
            field_name = _text(column.get("name") or column.get("field_name") or column.get("column_name"))
            if not table_name or not field_name:
                continue
            index[(int(datasource.id), table_name, field_name)] = dict(column)
    return index, keys


def _normalize_attribute(
    attribute: Mapping[str, Any],
    *,
    field_index: dict[tuple[int, str, str], dict[str, Any]],
) -> tuple[dict[str, Any] | None, str]:
    """把画布/底稿属性收敛成 `commit_direct_mapping` 能吃的显式属性。

    Returns: (属性负载 | None, 跳过原因)
    """
    name_en = _text(attribute.get("name_en") or attribute.get("name"))
    if not name_en:
        return None, "属性缺少英文技术名"
    ref = _source_ref_of(attribute)
    if not ref:
        return None, "属性没有绑定来源字段（画布只写有来源的属性）"
    column = field_index.get((int(ref["datasource_id"]), _text(ref["table_name"]), _text(ref["field_name"])))
    if column is None:
        return None, (
            f"来源字段不存在：数据源 {ref['datasource_id']} / {ref['table_name']}."
            f"{ref['field_name']}（可能结构已变更，请重新识别结构）"
        )
    payload: dict[str, Any] = {
        "name_en": name_en,
        "name_zh": _text(attribute.get("name_zh") or attribute.get("alias")) or name_en,
        "governance_type": _text(
            attribute.get("governance_type")
            or attribute.get("data_type")
            or column.get("type")
            or column.get("data_type")
        ) or "varchar",
        "is_identity": bool(attribute.get("is_identity")),
        # 显式提交标记：`_build_entity_payloads` 只写 edited=True 的属性，
        # 也因为对象带 materialize_source_fields=False，不会被整表物化覆盖。
        "edited": True,
        "existing_attribute": bool(attribute.get("existing_attribute")),
        "source_field_refs": {
            "datasource_id": int(ref["datasource_id"]),
            "table_name": _text(ref["table_name"]),
            "field_name": _text(ref["field_name"]),
            "mapping_type": _text(ref.get("mapping_type")) or "direct",
        },
    }
    if attribute.get("existing_attr_key"):
        payload["existing_attr_key"] = _text(attribute.get("existing_attr_key"))
    # 画布派生属性：把 generation_spec 原样透传（strategy=derived + expression 由表达式计算）。
    # 平台早有派生属性契约（ontology_attributes.generation_spec.strategy == "derived"，
    # 且明确「派生属性不接受种子值」），但这里原来只挑固定几个键，用户在画布上做的
    # 文本结构化拆分会在落库时被静默丢掉。下游 upsert_attributes 会用
    # normalize_attribute_contract 校验它，非法就整批报错，不会写坏。
    generation_spec = attribute.get("generation_spec")
    if isinstance(generation_spec, Mapping) and generation_spec:
        normalized_generation = {
            str(key): value
            for key, value in generation_spec.items()
            if value not in (None, "", [], {})
        }
        if normalized_generation:
            payload["generation_spec"] = normalized_generation
    return payload, ""


def _normalize_object(
    obj: Mapping[str, Any],
    *,
    field_index: dict[tuple[int, str, str], dict[str, Any]],
    table_keys: _TableKeys,
) -> tuple[dict[str, Any] | None, list[dict[str, str]], str]:
    """把画布对象收敛成 commit 实体。

    Returns: (实体 | None, 被跳过的属性, 对象级跳过原因)
    """
    origin_tables = _origin_tables_of(obj)
    primary_table = _text(obj.get("table_name")) or (origin_tables[0]["table_name"] if origin_tables else "")
    class_name = _text(obj.get("class_name") or obj.get("existing_class_name"))
    if not class_name and primary_table:
        class_name = _class_name(primary_table)
    if not class_name:
        return None, [], "对象既没有技术名也没有来源表，无法落库"

    skipped: list[dict[str, str]] = []
    attributes: list[dict[str, Any]] = []
    for attribute in _as_list(obj.get("attributes")):
        if not isinstance(attribute, Mapping):
            continue
        payload, reason = _normalize_attribute(attribute, field_index=field_index)
        if payload is None:
            skipped.append({
                "name_en": _text(attribute.get("name_en") or attribute.get("name")),
                "reason": reason,
            })
            continue
        attributes.append(payload)

    refs = [item for item in _as_list(obj.get("source_refs")) if isinstance(item, Mapping)]
    identity_rule = _as_mapping(obj.get("identity_rule")) or next(
        (_as_mapping(ref["identity_rule"]) for ref in refs if ref.get("identity_rule")), {}
    )
    existing = bool(obj.get("existing") or obj.get("existing_class_name"))
    bindings = {(int(t["datasource_id"]), t["table_name"]) for t in origin_tables}
    def keys_exist(binding, fields):
        return (binding in bindings and table_keys.get(binding) is not None
                and all((*binding, field) in field_index for field in fields))

    invalid_keys = "来源身份字段不存在或无法唯一定位来源表，请检查来源表和字段"
    if identity_rule and not existing and identity_rule.get("strategy") == "composite_key":
        # Canvas submits multi-column selections as a ready-made rule; validate every component.
        table = _text(identity_rule.get("primary_source_table"))
        source_id = identity_rule.get("datasource_id")
        candidates = [k for k in bindings if k[1] == table and (not source_id or str(k[0]) == str(source_id))]
        fields = _as_list(identity_rule.get("source_key_fields") or identity_rule.get("source_columns"))
        if len(candidates) != 1 or not fields or not keys_exist(candidates[0], fields):
            return None, skipped, invalid_keys
    if not identity_rule:
        identity = _as_mapping(obj.get("identity"))
        fields = [_text(f) for f in _as_list(identity.get("field_names") or identity.get("field_name"))]
        binding = None
        if fields:
            table = _text(identity.get("table_name")) or primary_table
            candidates = [k for k in bindings if k[1] == table and (
                not identity.get("datasource_id") or str(k[0]) == str(identity["datasource_id"]))]
            binding = candidates[0] if len(candidates) == 1 else None
        elif not existing:
            # Use physical field names, not the (possibly renamed) object attributes.
            marked = [_source_ref_of(attr) for attr in _as_list(obj.get("attributes"))
                      if isinstance(attr, Mapping) and attr.get("is_identity")]
            if marked:
                marked_bindings = {(ref.get("datasource_id"), ref.get("table_name")) for ref in marked}
                binding = next(iter(marked_bindings)) if len(marked_bindings) == 1 else None
                fields = [ref.get("field_name") for ref in marked]
            elif len(bindings) == 1:
                binding = next(iter(bindings))
                fields = table_keys.get(binding) or []
        if fields:
            if not keys_exist(binding, fields):
                return None, skipped, invalid_keys
            identity_rule = _build_identity_rule(binding[1], fields, datasource_id=binding[0]) or {}

    # Keep the physical binding even when it shares a source_ref with the nested rule.
    source_refs = [
        {k: v for k, v in ref.items() if k != "identity_rule" and not (
            k in {"datasource_id", "data_source_id", "datasourceId"} and (v == 0 or str(v).strip() == "0")
        )}
        for ref in refs
    ]
    source_refs = [ref for ref in source_refs if ref]
    # 同表有明确物理来源时，画布旧占位行不应挡住这条来源。
    bound_tables = {item["table_name"] for item in origin_tables}
    source_refs = [ref for ref in source_refs if not (
        set(ref) == {"table_name"} and ref["table_name"] in bound_tables
    )]
    if not source_refs:
        source_refs = [
            {"datasource_id": int(item["datasource_id"]), "table_name": item["table_name"]}
            for item in origin_tables
            if item["table_name"]
        ]

    entity: dict[str, Any] = {
        "candidate_key": _text(obj.get("candidate_key")) or f"canvas_{class_name}",
        "table_name": primary_table,
        "class_name": class_name,
        "name_en": _text(obj.get("name_en")) or class_name,
        "name_zh": _text(obj.get("name_zh")) or _text(obj.get("name_en")) or class_name,
        "description": _text(obj.get("description")),
        "domain": _text(obj.get("domain") or obj.get("domain_key")),
        "identity_rule": identity_rule,
        "source_refs": source_refs,
        "attributes": attributes,
        # 画布只写用户裁决过的字段：不按来源整表物化（这是与「一键直映」的唯一差别）
        "materialize_source_fields": False,
        "existing": existing,
    }
    return entity, skipped, ""


def _build_relationship_payloads(
    *,
    objects: Sequence[Mapping[str, Any]],
    proposals: Sequence[Mapping[str, Any]],
    existing_pairs: set[tuple[str, str]],
    declared_relations: Sequence[Mapping[str, Any]] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """按对象来源表裁剪直映提案里的外键候选。

    规则（都为了「自动推导的关系不许把用户拖出来的对象写坏」）：
    1. 两端都得**会存在**：本次画布里的对象，或本体里已有的对象；
    2. 端点的对象必须**唯一**——同一张表这一次既建了新对象、本体里又有旧对象，
       或者这张表被拆到了两个对象上时，外键该连哪一个是不确定的，这种候选一律不自动建，
       如实记进 `skipped` 让用户自己拉一条关系；
    3. 同一对对象只保留一条关系（按置信度取最高），反向重复的也去掉
       （写入门禁的 `duplicate_m3_relationship_key` / `bidirectional_duplicate_relationships` 就是这么判的）；
    4. 已存在的同名关系不重写。

    Returns: (要建的关系, 已存在的关系, 被跳过的候选)
    """
    classes_by_table: dict[tuple[int, str], set[str]] = {}
    existing_tables: set[tuple[int, str]] = set()
    for obj in objects:
        entity = obj.get("entity") or {}
        class_name = _text(entity.get("class_name"))
        for item in obj.get("origin_tables") or []:
            key = (int(item["datasource_id"]), _text(item["table_name"]))
            if class_name:
                classes_by_table.setdefault(key, set()).add(class_name)
            if obj.get("existing"):
                existing_tables.add(key)
    for proposal in proposals:
        datasource_id = int(proposal.get("datasource_id") or 0)
        for entity in proposal.get("entities") or []:
            class_name = _text(entity.get("class_name"))
            table_name = _text(entity.get("table_name"))
            if not class_name or not table_name:
                continue
            # 只认同「本次真的会存在」的对象：画布里的对象 + 本体里已有的对象。
            # 提案里 existing=False 的实体只是一份 schema 候选，不会由这次提交创建，
            # 把它们算进端点候选会让每张表都「有两个对象」→ 所有关系都被判成端点歧义。
            if not entity.get("existing"):
                continue
            classes_by_table.setdefault((datasource_id, table_name), set()).add(class_name)
            existing_tables.add((datasource_id, table_name))

    def unique_class(key: tuple[int, str]) -> str:
        classes = classes_by_table.get(key) or set()
        return next(iter(classes)) if len(classes) == 1 else ""

    selected_keys = {
        (int(item["datasource_id"]), _text(item["table_name"]))
        for obj in objects
        for item in obj.get("origin_tables") or []
    }
    relationships: list[dict[str, Any]] = []
    existing_relationships: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    ordered_candidates: list[dict[str, Any]] = []
    for proposal in proposals:
        datasource_id = int(proposal.get("datasource_id") or 0)
        for candidate in proposal.get("relationships") or []:
            payload = dict(candidate)
            payload["_datasource_id"] = datasource_id
            ordered_candidates.append(payload)
    # 置信度高的先处理：同一对对象只保留最可信的那条
    ordered_candidates.sort(key=lambda item: float(item.get("confidence") or 0), reverse=True)
    for candidate in ordered_candidates:
        datasource_id = int(candidate.get("_datasource_id") or 0)
        source_key = (datasource_id, _text(candidate.get("source_table")))
        target_key = (datasource_id, _text(candidate.get("target_table")))
        source_class = unique_class(source_key)
        target_class = unique_class(target_key)
        if not source_class or not target_class:
            if classes_by_table.get(source_key) or classes_by_table.get(target_key):
                skipped.append({
                    "source_table": _text(candidate.get("source_table")),
                    "target_table": _text(candidate.get("target_table")),
                    "reason": "两端的对象不唯一（同表既有旧对象又被拆到别的对象），未自动建关系",
                })
            continue
        if source_key not in selected_keys and target_key not in selected_keys:
            continue
        source_ok = source_key in selected_keys or source_key in existing_tables
        target_ok = target_key in selected_keys or target_key in existing_tables
        if not (source_ok and target_ok):
            continue
        pair_key = (_norm_key(source_class), _norm_key(target_class))
        reverse_key = (pair_key[1], pair_key[0])
        if pair_key in seen_pairs or reverse_key in seen_pairs:
            skipped.append({
                "source_table": _text(candidate.get("source_table")),
                "target_table": _text(candidate.get("target_table")),
                "reason": "同一对对象已有关系（含反向），未重复建",
            })
            continue
        payload = dict(candidate)
        payload.pop("_datasource_id", None)
        payload["source_class"] = source_class
        payload["target_class"] = target_class
        if pair_key in existing_pairs:
            existing_relationships.append(payload)
            seen_pairs.add(pair_key)
            continue
        relationships.append(payload)
        seen_pairs.add(pair_key)
    # 用户在画布上**手连的关系**（用户 2026-10-10 十七次反馈：右侧画布要和关系图谱一样能"连接关系"）。
    # 画布把这些当**草稿关系**收着，提交时显式带过来；这里与自动推导的关系合并，口径一致：
    #  - 端点必须真的会存在（本次画布对象 或 本体已有对象），否则丢掉并记 skipped；
    #  - 同一对对象（含反向）只留一条：自动推导的那条优先，用户手连的补空缺；
    #  - 来源记为 `human`，理由写清"用户在画布上连的"，便于留痕与门禁追溯。
    for raw in declared_relations or []:
        if not isinstance(raw, Mapping):
            continue
        from_class = _text(raw.get("from_class") or raw.get("source_class"))
        to_class = _text(raw.get("to_class") or raw.get("target_class"))
        alias = _text(raw.get("edge_alias") or raw.get("name_zh") or raw.get("name"))
        if not from_class or not to_class or from_class == to_class:
            continue
        pair_key = (_norm_key(from_class), _norm_key(to_class))
        reverse_key = (pair_key[1], pair_key[0])
        if pair_key in seen_pairs or reverse_key in seen_pairs:
            skipped.append({
                "source_class": from_class,
                "target_class": to_class,
                "reason": "这对对象已经有关系了（含反向），你连的这条没有重复建",
            })
            continue
        if pair_key in existing_pairs:
            existing_relationships.append({
                "source_class": from_class,
                "target_class": to_class,
                "edge_alias": alias,
                "source": "human",
            })
            seen_pairs.add(pair_key)
            continue
        relationships.append({
            "source_class": from_class,
            "target_class": to_class,
            # 写库侧认 `predicate_zh/predicate_en`，画布侧认 `edge_alias/edge_name` —— 两个都给，别让任一侧读空
            "predicate_zh": alias or "关联",
            "predicate_en": _text(raw.get("edge_name")),
            "edge_alias": alias or "关联",
            "edge_name": _text(raw.get("edge_name")),
            "confidence": 1.0,
            "source": "human",
            "reason": "用户在建模画布上手动连接的关系",
        })
        seen_pairs.add(pair_key)
    return relationships, existing_relationships, skipped


async def _build_plan(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """只读地把画布裁决折算成落库实体 + 关系（不写库）。"""
    field_index, table_keys = await _load_schema_field_index(db, project_id=int(project_id))
    resolved_ontology_id = await _resolve_ontology_id(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0)
    )
    # 建模范围哈希：画布不带时按项目当前范围补（预览与写入同一口径用）。
    # 2026-10-23 起只作对照信息，缺失/过期都不再拒写（范围由写入侧自己解析）。
    scope_hash = _text(payload.get("scope_hash"))
    if not scope_hash:
        from services.manual_modeling_draft import _resolve_scope_hash

        scope_hash = await _resolve_scope_hash(db, project_id=int(project_id))

    objects: list[dict[str, Any]] = []
    skipped_attributes: list[dict[str, Any]] = []
    blocked_tables: list[dict[str, Any]] = []
    for raw in _as_list(payload.get("objects")):
        if not isinstance(raw, Mapping):
            continue
        entity, skipped, reason = _normalize_object(raw, field_index=field_index, table_keys=table_keys)
        label = _text(raw.get("name_zh")) or _text(raw.get("class_name")) or _text(raw.get("table_name"))
        if entity is None:
            blocked_tables.append({"object": label, "reason": reason})
            continue
        origin_tables = _origin_tables_of(raw)
        for item in skipped:
            skipped_attributes.append({"object": label, **item})
        objects.append({
            "entity": entity,
            "origin_tables": origin_tables,
            "existing": entity["existing"],
        })

    # 建模范围：范围外来源表的属性不能写（写入侧会整批拒），预览就如实标出来
    by_datasource: dict[int, list[str]] = {}
    for obj in objects:
        for item in obj["origin_tables"]:
            by_datasource.setdefault(int(item["datasource_id"]), []).append(_text(item["table_name"]))
    out_of_scope: list[dict[str, Any]] = []
    in_scope_tables: dict[int, set[str]] = {}
    for datasource_id, table_names in by_datasource.items():
        scoped, blocked = await _classify_scope(
            db,
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            table_names=table_names,
            scope_hash=scope_hash,
        )
        in_scope_tables[int(datasource_id)] = scoped
        for table_name, reason in blocked.items():
            out_of_scope.append({
                "datasource_id": int(datasource_id),
                "table_name": table_name,
                "reason": reason,
            })
    if out_of_scope:
        for obj in objects:
            entity = obj["entity"]
            kept_attributes = []
            for attribute in entity.get("attributes") or []:
                ref = _source_ref_of(attribute) or _as_mapping(attribute.get("source_field_refs"))
                datasource_id = int(ref.get("datasource_id") or 0)
                table_name = _text(ref.get("table_name"))
                if table_name and table_name not in in_scope_tables.get(datasource_id, set()):
                    skipped_attributes.append({
                        "object": entity.get("name_zh") or entity.get("class_name"),
                        "name_en": attribute.get("name_en"),
                        "reason": "来源表不在建模范围内",
                    })
                    continue
                kept_attributes.append(attribute)
            entity["attributes"] = kept_attributes
        objects = [obj for obj in objects if obj["entity"].get("attributes") or obj["existing"]]

    relationships: list[dict[str, Any]] = []
    existing_relationships: list[dict[str, Any]] = []
    skipped_relationships: list[dict[str, Any]] = []
    # ⚠️ `include_relationships` 只管**自动推导**（外键直映提案）那一路；
    # 用户在画布上**手连的关系**（`payload.relationships`）必须独立处理 ——
    # 关掉自动推导也得把手连的写进去（这个坑是单测抓到的：原来整块被 `include_relationships` 一起跳过）。
    if (payload.get("include_relationships", True) or payload.get("relationships")) and objects:
        proposals = []
        include_auto = payload.get("include_relationships", True)
        for datasource_id in (by_datasource if include_auto else []):
            proposal = await generate_direct_mapping_proposal(
                db,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                ontology_id=resolved_ontology_id or None,
                include_expected_match=False,
            )
            if proposal.get("success") is not False:
                proposals.append(proposal)
        existing_pairs = await _load_existing_relationship_pairs(db, project_id=int(project_id))
        relationships, existing_relationships, skipped_relationships = _build_relationship_payloads(
            objects=objects,
            proposals=proposals,
            existing_pairs=existing_pairs,
            # 用户在画布上手连的关系（草稿）——独立于 include_relationships
            declared_relations=payload.get("relationships") or [],
        )

    domains: list[dict[str, Any]] = []
    seen_domains: set[str] = set()
    for raw in _as_list(payload.get("domains")):
        if not isinstance(raw, Mapping):
            continue
        domain_key = _text(raw.get("domain_key") or raw.get("name"))
        if not domain_key or domain_key in seen_domains:
            continue
        seen_domains.add(domain_key)
        domains.append({
            "domain_key": domain_key,
            "name_zh": _text(raw.get("name_zh") or raw.get("name")) or domain_key,
            "description": _text(raw.get("description")),
        })

    entities = [obj["entity"] for obj in objects]
    # 对象边界决策：写门禁对「≥3 个一表一对象的新增批次」强制要求逐表说明为什么建成对象
    # （`missing_object_boundary_decisions`）。画布/草稿里的对象**默认都是
    # `materialize_source_fields=False` 的"底稿对象"**，`_build_entity_payloads` 会因此
    # 跳过自动决策 —— 于是「在画布上拖 3 张以上的新表并提交」今天会被整批拒绝。
    #
    # 这里为**本次真正新建**的对象补上决策，理由记录的是**实际发生的判断与来源**：
    # - 草稿自带 `object_decisions` 的，原样采信（AI 生成路径给的是扫描判据）；
    # - 画布交互路径没有逐表理由时，用「用户在画布上把该表建成对象」+ 表注释作为事实记录，
    #   不编造业务论证（业务理由应由用户在对象上补充，见 preview 里的提示）。
    declared_tables = {
        _text(item.get("source_table") or item.get("table_name") or item.get("table")): item
        for item in (
            _as_mapping(raw) for raw in _as_list(payload.get("object_decisions"))
        )
        if _text(item.get("source_table") or item.get("table_name") or item.get("table"))
    }
    object_decisions: list[dict[str, Any]] = [dict(item) for item in declared_tables.values()]
    # 只有**人工画布**路径（`human_confirmed`）才自动补决策：那确实是人在画布上确认的边界。
    # AI/草稿路径不补——它必须自带 `object_decisions`（`generate` 会自动带），
    # 否则写门禁照旧拦；绝不给 AI 编一个"人在画布上确认过"的理由。
    if payload.get("human_confirmed") is True:
        for obj in objects:
            entity = obj["entity"]
            if entity.get("existing"):
                continue
            origin_tables = obj.get("origin_tables") or []
            # ⚠️ 判据必须按**去重后的表名**数，不能按 `len(origin_tables)`：
            # `_origin_tables_of` 按 `(datasource_id, table_name)` 去重，而画布属性里只要有一条
            # `datasource_id` 缺失/为 0，同一张物理表就会出现两条（`(0, t)` 与 `(420, t)`）⇒
            # `len(...) == 1` 不成立 ⇒ **一行决策都不补** ⇒ 写门禁整批拒绝
            # （2026-10-10 走查实测：项目 349 的 9 个一表一对象全部卡在这里，提交恒返回 code 400）。
            # 门禁侧（`_validate_object_boundary_decisions`）本来就是按表名比较的，这里与之对齐。
            table_names = {_text(item.get("table_name")) for item in origin_tables if _text(item.get("table_name"))}
            table_name = _text(origin_tables[0]["table_name"]) if len(table_names) == 1 else ""
            if not table_name or table_name in declared_tables or table_name.lower() in declared_tables:
                continue
            table_comment = _text(origin_tables[0].get("table_comment")) if origin_tables else ""
            object_decisions.append({
                "source_table": table_name,
                "decision": "core_object",
                "reason": (
                    f"在建模画布上把来源表 `{table_name}`"
                    + (f"（{table_comment}）" if table_comment else "")
                    + "建成对象并确认写入（对象边界由人工在画布确认；业务理由可在对象说明里补充）"
                ),
            })
    summary = {
        "object_count": len(entities),
        "create_object_count": sum(1 for entity in entities if not entity.get("existing")),
        "reuse_object_count": sum(1 for entity in entities if entity.get("existing")),
        "attribute_count": sum(len(entity.get("attributes") or []) for entity in entities),
        "relationship_count": len(relationships),
        "existing_relationship_count": len(existing_relationships),
        "skipped_attribute_count": len(skipped_attributes),
        "out_of_scope_table_count": len(out_of_scope),
        "skipped_relationship_count": len(skipped_relationships),
        "domain_count": len(domains),
    }
    return {
        "success": True,
        "engine": ENGINE_KEY,
        "ontology_id": int(resolved_ontology_id or 0),
        "scope_hash": scope_hash,
        "entities": entities,
        "relationships": relationships,
        "existing_relationships": existing_relationships,
        "domains": domains,
        "objects": objects,
        "object_decisions": object_decisions,
        "skipped_attributes": skipped_attributes,
        "out_of_scope_tables": out_of_scope,
        "skipped_relationships": skipped_relationships,
        "summary": summary,
    }


def _public_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    """给前端的预览视图：不吐内部组装细节，只给用户要看的裁决结果。"""
    objects = []
    for obj in plan.get("objects") or []:
        entity = obj.get("entity") or {}
        objects.append({
            "class_name": _text(entity.get("class_name")),
            "name_zh": _text(entity.get("name_zh")),
            "domain": _text(entity.get("domain")),
            "existing": bool(entity.get("existing")),
            "attribute_count": len(entity.get("attributes") or []),
            "origin_tables": [
                f"{item['table_name']}" for item in (obj.get("origin_tables") or [])
            ],
        })
    return {
        "success": True,
        "engine": plan.get("engine"),
        "ontology_id": plan.get("ontology_id"),
        "objects": objects,
        "relationships": [
            {
                "source_table": _text(item.get("source_table")),
                "source_field": _text(item.get("source_field")),
                "target_table": _text(item.get("target_table")),
                "target_field": _text(item.get("target_field")),
                "predicate_zh": _text(item.get("predicate_zh") or item.get("predicate") or item.get("edge_alias")),
                "predicate_en": _text(item.get("predicate_en") or item.get("edge_name")),
                # 对象口径（用户 2026-10-10 十七次反馈）：**用户在画布上手连的关系没有源表**，
                # 只暴露 source_table/target_table 的话前端看不到"连了哪两个对象"。
                "source_class": _text(item.get("source_class")),
                "target_class": _text(item.get("target_class")),
                "source": _text(item.get("source")) or "auto",
            }
            for item in plan.get("relationships") or []
        ],
        "existing_relationships": [
            {
                "source_table": _text(item.get("source_table")),
                "target_table": _text(item.get("target_table")),
                "source_class": _text(item.get("source_class")),
                "target_class": _text(item.get("target_class")),
            }
            for item in plan.get("existing_relationships") or []
        ],
        "domains": [item.get("domain_key") for item in plan.get("domains") or []],
        "skipped_attributes": plan.get("skipped_attributes") or [],
        "out_of_scope_tables": plan.get("out_of_scope_tables") or [],
        "skipped_relationships": plan.get("skipped_relationships") or [],
        "summary": plan.get("summary") or {},
    }


async def preview_canvas_modeling(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int = 0,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """只读预览：画布上的这些裁决会写成什么（新建/复用对象、属性、关系、被跳过的）。"""
    plan = await _build_plan(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), payload=payload or {}
    )
    view = _public_plan(plan)
    from services.modeling_identity_feedback import preview_identity_edits
    view["identity_feedback"] = await preview_identity_edits(db, project_id, plan.get("ontology_id"),
                                    [obj["entity"] for obj in plan.get("objects", []) if obj.get("entity", {}).get("identity_rule")])
    if not view["objects"]:
        view["success"] = False
        view["error"] = "没有可写入的对象：请把表或字段拖进右侧的对象桶后再确认"
    return view


async def commit_canvas_modeling(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int,
    ontology_id: int = 0,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """把画布裁决确定性写入本体，并做确定性收尾（补映射 → 编译 → 定向校验）。

    事务边界（有意与「一键直映」不同）：**对象/属性/域先原子写入，关系单独一步**。
    画布是一次拖拽几十个字段的重交互，自动推导出来的外键关系不该让整批对象写入作废；
    关系这一步失败时回滚关系、保留对象，并把 `relationship_warning` 如实带给用户。
    """
    request_payload = payload or {}
    plan = await _build_plan(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), payload=request_payload
    )
    if not plan["entities"]:
        return {"success": False, "error": "没有可写入的对象：请把表或字段拖进右侧的对象桶后再确认"}

    # 画布可能跨数据源：commit 的 datasource_id 只用于兜底来源引用，
    # 真正的来源由每个属性的 source_field_refs 决定（多来源对象不会被记到单一数据源上）。
    fallback_datasource_id = 0
    for obj in plan["objects"]:
        for item in obj.get("origin_tables") or []:
            fallback_datasource_id = int(item["datasource_id"])
            break
        if fallback_datasource_id:
            break
    scope_hash = _text(plan.get("scope_hash")) or _text(request_payload.get("scope_hash"))

    # 0) 身份变更先对齐到依赖它的关系端点（同事务、不提交）：
    #    写入门禁要求「对象身份变更必须与关系端点在同一次提交里」，而画布是"先对象、后关系"两步；
    #    不预对齐的话，任何身份改动都会被整批拒写（2026-10-19 画布自动保存踩到，提示还是 AI 工具口径）。
    planned_identities: dict[str, dict[str, Any]] = {}
    for item in plan.get("entities") or []:
        if not isinstance(item, Mapping):
            continue
        rule = item.get("identity_rule") if isinstance(item.get("identity_rule"), Mapping) else {}
        expression = str(rule.get("id_expression") or "").strip()
        key = str(item.get("class_name") or item.get("entity_key") or item.get("name_en") or "").strip()
        if expression and key:
            planned_identities[key] = dict(rule)
    if planned_identities:
        try:
            from services.relationship_identity_alignment import (
                align_relationship_endpoints_to_expressions,
            )

            await align_relationship_endpoints_to_expressions(
                db,
                project_id=int(project_id),
                ontology_id=int(plan.get("ontology_id") or ontology_id or 0),
                identities_by_entity=planned_identities,
            )
        except Exception as exc:  # noqa: BLE001 - 预对齐失败不阻断，交给写入门禁如实报错
            import logging

            logging.getLogger(__name__).warning(
                "画布写入前的身份/关系端点预对齐失败（继续写入）：project=%s ontology=%s error=%s",
                project_id, plan.get("ontology_id") or ontology_id, exc,
            )

    # 第一步：对象 + 属性 + 业务域（原子；失败则整批不落库）
    result = await commit_direct_mapping(
        db,
        project_id=int(project_id),
        datasource_id=fallback_datasource_id,
        user_id=int(user_id),
        entities=plan["entities"],
        relationships=[],
        domains=plan["domains"],
        scope_hash=scope_hash,
        object_decisions=plan.get("object_decisions") or [],
    )
    if result.get("success") is False:
        await db.rollback()
        return {
            "success": False,
            "stage": "entities",
            "error": result.get("error") or "写入对象失败",
            "detail": result,
        }
    await db.commit()

    # 第二步：自动推导出来的关系（失败只回滚关系，不动已写入的对象）
    relationship_warning: dict[str, Any] | None = None
    written_relationship_count = 0
    if plan["relationships"]:
        relationship_result = await commit_direct_mapping(
            db,
            project_id=int(project_id),
            datasource_id=fallback_datasource_id,
            user_id=int(user_id),
            entities=[],
            relationships=plan["relationships"],
            domains=[],
            scope_hash=scope_hash,
        )
        if relationship_result.get("success") is False:
            await db.rollback()
            relationship_warning = {
                "count": len(plan["relationships"]),
                "error": _text(relationship_result.get("error")) or "关系未通过写入前校验",
                "detail": relationship_result,
            }
        else:
            await db.commit()
            written_relationship_count = int(relationship_result.get("relationship_count") or 0)

    # 确定性收尾：属性来源引用物化字段映射 → 编译规则。
    # 失败不阻断写入（与页面手写本体同一口径），把摘要挂回响应即可。
    #
    # 这里**不传** relationship_keys/entity_keys：与页面手写本体的收尾调用完全一致。
    # 2026-09-30 实测 `finalize_ontology_write(entity_keys=...)` 的身份校验分支会抛
    # `greenlet_spawn has not been called`（详见 docs/lessons/bugs.md），先不启用；
    # 映射物化与规则编译不受影响，写完的对象照常可发布。
    finalize_summary = None
    try:
        from app.api.ontology._common import finalize_ontology_write

        finalize_summary = await finalize_ontology_write(
            db,
            project_id=int(project_id),
            ontology_id=int(plan.get("ontology_id") or ontology_id or 0),
        )
        await db.commit()
    except Exception as error:  # noqa: BLE001 - 收尾失败不推翻已写入的对象
        await db.rollback()
        finalize_summary = {"error": _text(error) or error.__class__.__name__}

    view = _public_plan(plan)
    message = "已按画布写入本体：{} 个对象、{} 条关系".format(
        plan["summary"]["object_count"], written_relationship_count
    )
    if relationship_warning:
        message = "已写入 {} 个对象；{} 条自动关系未通过校验（原因见提示），对象与字段映射不受影响".format(
            plan["summary"]["object_count"], relationship_warning["count"]
        )
    view.update({
        "success": True,
        "message": message,
        "written": {
            "entity_count": int(result.get("entity_count") or 0),
            "relationship_count": written_relationship_count,
            "field_batch_count": int(result.get("field_batch_count") or 0),
            "domain_count": int(result.get("domain_count") or 0),
        },
        "relationship_warning": relationship_warning,
        "finalize": finalize_summary,
    })
    # 关系这一步失败时 `_public_plan` 里仍带着「计划要建」的关系，要如实纠正成「没建成」
    if relationship_warning:
        view["relationships"] = []
    return view


__all__ = [
    "ENGINE_KEY",
    "commit_canvas_modeling",
    "normalize_selections",
    "preview_canvas_modeling",
]
