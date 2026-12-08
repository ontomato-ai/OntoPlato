"""1:1 直映建模的确定性写入：把用户确认后的提案翻译成 upsert_ontology_* 工具链调用。

零 LLM：只把「表→对象、列→属性、外键→关系」的已确认候选翻译成写工具 payload，
复用现有本体写工具链（entities + source_field_batches + relationships + domains + commit）。
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger

logger = get_logger(__name__)


def _attach_structure_risk_to_decisions(
    decisions: list[dict[str, Any]],
    risk_codes: dict[str, list[str]],
) -> None:
    """把结构体检风险附进逐表对象边界决策理由（就地修改）。

    直映的边界决策默认是"表即对象、列即属性"，等于把默认当结论；把该表的实际
    结构风险（``A_IDENTITY_BUSINESS_CODE`` 等）写进 ``reason``，决策表才承载事实。
    幂等：同一条提示重复调用不会叠加。
    """

    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        table = _strip(
            decision.get("source_table") or decision.get("table_name")
        ).lower()
        codes = risk_codes.get(table) or []
        if not codes:
            continue
        hint = f"结构体检提示：{'、'.join(codes)}"
        reason = _strip(decision.get("reason"))
        if hint in reason:
            continue
        decision["reason"] = f"{reason}；{hint}" if reason else hint


def _strip(value: Any) -> str:
    return str(value or "").strip()


def _snake_key(value: str) -> str:
    """关系稳定键：英文 lower_snake，与 M3 归一化前保持一致。"""
    text = _strip(value)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    text = re.sub(r"[^0-9A-Za-z]+", "_", text).strip("_").lower()
    return text or "rel"


def _predicate_en(predicate_zh: str) -> str:
    """中文谓词 → 英文 lowerCamelCase 谓词（只做机械兜底，不臆造）。"""
    mapping = {
        "归属于": "belongsTo",
        "属于": "belongsTo",
        "拥有": "owns",
        "包含": "contains",
        "生成": "generates",
        "执行": "executes",
        "影响": "influences",
        "关联": "relatesTo",
        "依据": "basedOn",
    }
    return mapping.get(_strip(predicate_zh), "relatesTo")


def _is_ascii_predicate(value: str) -> bool:
    """是否是纯英文的关系谓词（区别于中文兜底「归属于」等）。

    关系 Sheet 的「关系名称」列是自由文本：接入方可能写英文动词（delivers /
    led_by / works_at），也可能写中文。英文声明必须进 `predicate_en`，否则会被当成
    `predicate_zh`，而 `predicate_en` 掉进 `_predicate_en` 的泛化兜底「relatesTo」，
    整批关系被「泛化兜底」拒写（项目 119 的「1对1建模样例」正是这样）。
    """
    text = _strip(value)
    return bool(text) and bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_.\-\s]*", text))


def _normalize_predicate_en(value: Any, predicate_zh: str) -> str:
    """英文谓词收敛成发布契约接受的形态。

    契约（`relationship_predicate_contract`）要求 predicate_en 是**英文业务谓词**：
    允许空格与大小写，**不允许下划线**等技术分隔符。关系弹框的英文名输入框用户
    很容易写成 `belongs_to`，这里机械地把 `_` 折成空格，不做语义改写；
    取不到值时仍用 `_predicate_en` 兜底（它可能被判为泛化名，交由写入校验给出
    明确报错，而不是在这里臆造一个业务谓词）。
    """
    text = _strip(value)
    if not text:
        return _predicate_en(predicate_zh)
    return re.sub(r"\s+", " ", text.replace("_", " ")).strip()


def _relationship_rule_from_candidate(
    candidate: dict[str, Any],
    *,
    datasource_id: int | None = None,
) -> dict[str, Any]:
    source_table = _strip(candidate.get("source_table"))
    source_field = _strip(candidate.get("source_field"))
    target_table = _strip(candidate.get("target_table"))
    target_field = _strip(candidate.get("target_field"))
    driver: dict[str, Any] = {
        "side": "from",
        "table": source_table,
        "reason": "1:1 直映确定性外键",
    }
    # 建模范围门禁按 relationship_rule.materialization_driver.{datasource_id,table} 收集
    # 来源引用（services/ontology_modeling_source_evidence.collect_source_refs）：缺
    # datasource_id 时，项目范围里存在数据源就会以 scope_target_stale 拒写。
    if datasource_id:
        driver["datasource_id"] = int(datasource_id)
    return {
        "version": "relationship_rule/v2",
        "join_condition": [
            {
                "from_table": source_table,
                "from_field": source_field,
                "to_table": target_table,
                "to_field": target_field,
            }
        ],
        "materialization_driver": driver,
        "null_handling": "skip",
        "orphan_handling": "report",
    }


def _edited_attribute_source_field(attr: dict[str, Any]) -> str:
    """还原被改过属性的**来源字段名**，取不到就返回空串。

    提案属性的候选键是 `attr_<表名>.<字段名>`（`direct_mapping_proposal._attr_key`），
    用户改的是本体属性名（`name_en` → attr_key），源字段绑定必须仍指向原字段。
    手动建模工作台从本体加载的底稿属性没有这个形状的候选键（`attr_<对象>.<属性>`，
    技术键与来源字段名常常不同名），**先认属性自己带的 source_field_name**；
    它标着 `existing_attribute=True` 时绝不拿候选键当来源字段（会引出一个不存在的字段）。
    手工新增的属性没有来源字段——这时**不能**回落到 `name_en` 去 exclude，
    否则批次里会去找一个不存在的源字段而整批被拒（`source_field_batch_field_not_found`）。
    """
    explicit = _strip(attr.get("source_field_name") or attr.get("source_field"))
    if explicit:
        return explicit
    if attr.get("existing_attribute") is True:
        return ""
    candidate_key = _strip(attr.get("candidate_key"))
    if candidate_key.startswith("attr_") and "." in candidate_key:
        field = candidate_key.split(".", 1)[1].strip()
        if field:
            return field
    return ""


def _ref_datasource_id(ref: dict[str, Any]) -> Any:
    """来源引用里的数据源 id。

    落库的属性来源引用有两种形状：普通字段引用把 `datasource_id` 放在顶层，
    平台自动生成的身份属性则把整份 `identity_rule` 嵌在引用里（`datasource_id`
    在 `identity_rule` 内）。两种都要认，否则写回时会变成「没有数据源的来源引用」，
    被范围门禁按 `source_ref_required` 整批拒写。
    """
    direct = ref.get("datasource_id") or ref.get("datasourceId")
    if direct:
        return direct
    identity_rule = ref.get("identity_rule")
    if isinstance(identity_rule, dict):
        return identity_rule.get("datasource_id") or None
    return None


def _attribute_source_field_ref(
    attr: dict[str, Any],
    *,
    datasource_id: int,
    table_name: str,
    source_field: str,
) -> dict[str, Any]:
    """被改过属性的来源字段引用：属性自己带着引用时原样复用。

    手动建模工作台的底稿属性带着落库时的 `source_field_refs`（可能是 dict，也可能是
    list）——它比「拿当前数据源 + 当前来源表重建」准确得多：底稿可能没有数据源上下文
    （datasource_id=0），多来源对象的属性也不一定属于主来源表。重建成 0 号数据源的
    引用会被写入门禁按「引用了当前项目 Schema 中不存在的源字段」整批拒写。
    """
    explicit = attr.get("source_field_refs")
    candidates = explicit if isinstance(explicit, list) else [explicit]
    for ref in candidates:
        if not isinstance(ref, dict):
            continue
        field_name = _strip(ref.get("field_name") or ref.get("field") or ref.get("column_name"))
        if not field_name:
            continue
        return {
            "datasource_id": _ref_datasource_id(ref),
            "table_name": _strip(ref.get("table_name") or ref.get("table")) or table_name,
            "field_name": field_name,
            "mapping_type": _strip(ref.get("mapping_type")) or "direct",
        }
    if not source_field or not datasource_id:
        # 没有数据源上下文时**不造**引用：`datasource_id=0` 的引用在范围门禁里定位不到
        # 任何来源，会被判成 source_ref_required 而整批拒写（手动建模底稿就是这种场景：
        # 对象可能来自多个源，属性自己的引用才是权威）。
        return {}
    return {
        "datasource_id": int(datasource_id),
        "table_name": table_name,
        "field_name": source_field,
        "mapping_type": "direct",
    }


def _is_manual_modeling_draft(entity: dict[str, Any]) -> bool:
    """是否是「从当前本体加载的底稿对象」。

    `materialize_source_fields=False` 由底稿加载器写入：对象/属性已经在库里，
    用户只是改名/补注释/调身份规则/加东西，没有要求按来源重新铺一遍字段。
    """
    return entity.get("materialize_source_fields") is False


def _attribute_needs_explicit_write(attr: dict[str, Any]) -> bool:
    """底稿里的属性要不要显式提交。

    - 用户在工作台里改过（`edited=True`）→ 要；
    - 不是本体里已有的属性（`existing_attribute` 不为 True，即工作台里新加的）→ 要；
    - 本体里已有且没改过 → 不要：库里已经有它，回写只会把别处刚改过的内容覆盖回去。
    """
    if attr.get("existing_attribute") is not True:
        return True
    return attr.get("edited") is True


def _optional_attribute_source_refs(attr: dict[str, Any]) -> dict[str, Any]:
    """属性自己带着来源字段引用时一并带上（没有就什么都不加）。"""
    ref = _attribute_source_field_ref(
        attr,
        datasource_id=0,
        table_name="",
        source_field="",
    )
    return {"source_field_refs": ref} if ref else {}


def _build_entity_payloads(entities: list[dict[str, Any]], datasource_id: int) -> tuple[
    list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]
]:
    """把提案实体翻译成 upsert_ontology_entities / attributes 的 payload。

    属性默认整表交给 `source_field_batches` 由数据源 Schema 确定性物化；
    **用户在确认弹框里改过的属性**（`attributes[].edited is True`）改走显式
    `attributes`，并在批次里 `exclude_field_names` 排除同名字段——否则物化的值会
    把用户改的中文名/英文名/类型覆盖回原样（`adapter_upsert_ontology_attributes`
    里 `attributes = [*attributes, *expanded_attributes]` 是拼接，不是合并）。

    Returns: (entities_payload, object_decisions, source_field_batches, attribute_payloads)
    """
    entity_payloads: list[dict[str, Any]] = []
    object_decisions: list[dict[str, Any]] = []
    field_batches: list[dict[str, Any]] = []
    attribute_payloads: list[dict[str, Any]] = []
    for entity in entities:
        class_name = _strip(entity.get("class_name") or entity.get("name_en"))
        table_name = _strip(entity.get("table_name") or entity.get("source_table"))
        identity_rule = entity.get("identity_rule") or {}
        draft_entity = _is_manual_modeling_draft(entity)
        entity_payloads.append({
            "entity_key": class_name,
            "name_zh": _strip(entity.get("name_zh")),
            "name_en": _strip(entity.get("name_en") or class_name),
            "description": _strip(entity.get("description")),
            "domain_key": _strip(entity.get("domain")),
            "identity_rule": identity_rule,
            "source_refs": entity.get("source_refs") or ([{
                "table_name": table_name,
                **({"datasource_id": int(datasource_id)} if datasource_id > 0 and not draft_entity else {}),
            }] if table_name else []),
        })
        # 无来源表 = 「空白开始」手动建的对象：没有 Schema 可以物化，属性只能显式提交，
        # 也不产生对象边界决策与字段映射批次（否则会给适配器一个空表名的批次）。
        if not table_name:
            for attr in (entity.get("attributes") or []):
                if not isinstance(attr, dict):
                    continue
                if draft_entity and not _attribute_needs_explicit_write(attr):
                    # 底稿对象已经在本体里：没改过的属性不重写（写了也只是原值回写，
                    # 还会把用户此后在其他页面调过的内容覆盖回去）。
                    continue
                attr_name_en = _strip(attr.get("name_en"))
                if not attr_name_en:
                    continue
                attribute_payloads.append({
                    "entity_key": class_name,
                    # 已经是本体属性时用它的技术键做身份：改的是业务名（name_en），
                    # 不是技术键；否则会新建一个重复属性而不是重命名。
                    "attr_key": _strip(attr.get("existing_attr_key")) or attr_name_en,
                    "name_zh": _strip(attr.get("name_zh")) or attr_name_en,
                    "name_en": attr_name_en,
                    "data_type": _strip(attr.get("governance_type") or attr.get("data_type")) or "string",
                    **_optional_attribute_source_refs(attr),
                })
            continue
        # 底稿对象不重记对象边界决策：它在本体里早就定过边界了，这次只是用户改内容。
        if not draft_entity:
            object_decisions.append({
                "source_table": table_name,
                "decision": "core_object",
                "reason": "1:1 直映建模：表即对象、列即属性，由用户在确认弹框中确认",
            })
        edited_attributes = [
            item for item in (entity.get("attributes") or [])
            if isinstance(item, dict)
            and item.get("edited") is True
            and (not draft_entity or _attribute_needs_explicit_write(item))
        ]
        excluded_fields: list[str] = []
        for attr in edited_attributes:
            name_en = _strip(attr.get("name_en"))
            if not name_en:
                continue
            source_field = _edited_attribute_source_field(attr)
            # 只有确实绑定到某个源字段时才从批次里排除；手工新增属性不排除，
            # 否则批次会去找一个不存在的源字段而整批被拒。
            if source_field:
                excluded_fields.append(source_field)
            payload: dict[str, Any] = {
                "entity_key": class_name,
                "attr_key": _strip(attr.get("existing_attr_key")) or name_en,
                "name_zh": _strip(attr.get("name_zh")) or name_en,
                "name_en": name_en,
                "data_type": _strip(attr.get("governance_type")) or "string",
            }
            # 属性契约要透传：派生属性（generation_spec.strategy="derived" + 表达式）与约束
            # 都是平台已有契约，但这里原来只挑 5 个键，用户在画布上配的派生会被静默丢掉。
            # 下游 upsert_attributes 会用 normalize_attribute_contract 校验，非法就整批报错。
            for contract_key in ("generation_spec", "constraint_spec"):
                contract_value = attr.get(contract_key)
                if isinstance(contract_value, dict) and contract_value:
                    payload[contract_key] = contract_value
            source_ref = _attribute_source_field_ref(
                attr,
                datasource_id=int(datasource_id),
                table_name=table_name,
                source_field=source_field,
            )
            if source_ref:
                payload["source_field_refs"] = source_ref
            attribute_payloads.append(payload)
        batch: dict[str, Any] = {
            "datasource_id": int(datasource_id),
            "table_name": table_name,
            "entity_key": class_name,
            "include_all_fields": True,
        }
        if excluded_fields:
            batch["exclude_field_names"] = excluded_fields
        # 手动建模工作台从**当前本体**加载的底稿（`materialize_source_fields=false`）：
        # 用户只是在改名字/注释/身份规则/指定属性，没有要求按来源重新铺一遍字段，
        # 这里跳过整表物化批次，避免把用户此前忽略/未映射的字段又建回来。
        if not draft_entity:
            field_batches.append(batch)
    return entity_payloads, object_decisions, field_batches, attribute_payloads


def _build_relationship_payloads(
    relationships: list[dict[str, Any]],
    entities: list[dict[str, Any]],
    *,
    datasource_id: int | None = None,
) -> list[dict[str, Any]]:
    # 只收「有来源表」的对象：`空白开始` 的无源对象没有表名，往表→对象索引里塞一个空串键
    # 会让**所有**空表候选都解析成同一个对象（真机 262 实测：客户→订单被写成
    # `sales_order_to_sales_order`，两端都变成订单）。没有表时按候选显式给的
    # source_class/target_class 解析。
    table_to_class: dict[str, str] = {}
    for entity in entities:
        table = _strip(entity.get("table_name") or entity.get("source_table"))
        class_name = _strip(entity.get("class_name") or entity.get("name_en"))
        if table and class_name:
            table_to_class[table] = class_name
    payloads: list[dict[str, Any]] = []
    for candidate in relationships:
        source_table = _strip(candidate.get("source_table"))
        source_field = _strip(candidate.get("source_field"))
        target_table = _strip(candidate.get("target_table"))
        target_field = _strip(candidate.get("target_field"))
        source_class = table_to_class.get(source_table, _strip(candidate.get("source_class")))
        target_class = table_to_class.get(target_table, _strip(candidate.get("target_class")))
        if not source_class or not target_class:
            continue
        # 关系谓词：契约（relationship_predicate_contract）要求 predicate_zh（中文展示名）
        # 与 predicate_en（英文业务谓词）**成对**且都不是泛化兜底。关系 Sheet 声明的
        # 「关系名称」可能是英文动词，也可能是中文兜底「归属于」——英文必须进
        # predicate_en，中文才走 zh→en 机械映射。显式给出 predicate_zh/predicate_en 时
        # 以它们为准（关系弹框保存回来的 payload）。
        raw_predicate = _strip(candidate.get("predicate"))
        explicit_zh = _strip(candidate.get("predicate_zh"))
        explicit_en = _strip(candidate.get("predicate_en") or candidate.get("edge_alias"))
        if explicit_zh or explicit_en:
            predicate_zh = explicit_zh or raw_predicate or "归属于"
            predicate_en = _normalize_predicate_en(explicit_en, predicate_zh)
        elif _is_ascii_predicate(raw_predicate):
            # 声明的英文关系名：进 predicate_en；中文展示名用机械兜底「归属于」
            # （1:1 直映是零 LLM 的确定性链路，无法把英文动词翻译成中文）。
            predicate_en = _normalize_predicate_en(raw_predicate, raw_predicate)
            predicate_zh = "归属于"
        else:
            predicate_zh = raw_predicate or "归属于"
            predicate_en = _normalize_predicate_en("", predicate_zh)
        relationship_key = _snake_key(candidate.get("relationship_key") or f"{source_class}_to_{target_class}")
        definition = candidate.get('relationship_definition') or {}
        explicit_mode = _strip(candidate.get("materialization_mode"))
        if explicit_mode not in {"source_backed", "semantic_only"}:
            explicit_mode = ""
        # 有来源表/连接字段才谈得上「根据来源数据生成」；「空白开始」手动建的关系没有
        # 来源，只能存语义说明（与关系弹框的 semantic_only 同口径），否则适配器会按
        # source_backed 去校验连接字段而整批拒写。
        has_source_join = bool(source_table and target_table)
        mode = explicit_mode or ("source_backed" if has_source_join else "semantic_only")
        payload: dict[str, Any] = {
            "relationship_key": relationship_key,
            "source_entity_key": source_class,
            "target_entity_key": target_class,
            "predicate_zh": predicate_zh[:12],
            "predicate_en": predicate_en,
            "description": _strip(candidate.get("description") or f"{source_class} 与 {target_class} 的关系"),
            "boundary_decision": "keep_as_relationship",
            "materialization_mode": mode,
            "semantic_strength": "strong" if candidate.get("inference_method") == "declared_foreign_key" else "medium",
            "decision_reason": _strip(candidate.get("reason") or "1:1 直映确定性外键候选"),
        }
        if definition:
            from services.ontology_relationship_lifecycle import normalize_relationship_lifecycle
            payload.update(normalize_relationship_lifecycle({'relationship_definition': definition}))
            payload['relationship_definition'] = definition
            if isinstance(candidate.get('relationship_mapping'), dict):
                payload['relationship_mapping'] = dict(candidate['relationship_mapping'])
            if _strip(candidate.get('cardinality')):
                payload['cardinality'] = _strip(candidate['cardinality'])
            payloads.append(payload)
            continue
        if _strip(candidate.get("cardinality")):
            payload["cardinality"] = _strip(candidate["cardinality"])
        # 已落库关系（手动建模底稿里的现有关系）带着自己的生成规则：原样复用。
        # 重造一份会把规则里的数据源/连接条件/端点身份表达式换成工作台上下文里的
        # 猜值（底稿可能没有数据源上下文，datasource_id=0），写入门禁会整批拒写。
        explicit_rule = candidate.get("relationship_rule")
        explicit_rule = explicit_rule if isinstance(explicit_rule, dict) else {}
        explicit_refs = [
            dict(item) for item in (candidate.get("source_field_refs") or [])
            if isinstance(item, dict)
        ] if isinstance(candidate.get("source_field_refs"), list) else []
        if explicit_rule:
            payload["relationship_rule"] = dict(explicit_rule)
            payload["materialization_status"] = _strip(candidate.get("materialization_status")) or "pending"
        elif mode == "source_backed":
            payload["relationship_rule"] = _relationship_rule_from_candidate(
                candidate, datasource_id=datasource_id
            )
            payload["materialization_status"] = _strip(candidate.get("materialization_status")) or "pending"
        else:
            payload["relationship_rule"] = {}
            payload["materialization_status"] = "not_required"
        if mode == "source_backed":
            # 来源引用必须带 datasource_id：范围门禁要能唯一定位数据源，后续「关联条件
            # 引用的表都已在 source_field_refs 里绑定 datasource_id」的校验也靠它。
            source_refs = explicit_refs or [
                {
                    "datasource_id": int(datasource_id),
                    "table_name": table,
                    "field_name": field,
                    "usage": "relationship_join",
                }
                for table, field in ((source_table, source_field), (target_table, target_field))
                if datasource_id and table and field
            ]
            if source_refs:
                payload["source_field_refs"] = source_refs
        payloads.append(payload)
    return payloads


async def _canonical_entity_keys_by_table(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> dict[str, str]:
    """回读刚落库对象的真实 entity_key，按**来源表名**建索引。

    写入适配器会把新键收敛成全小写 snake_case（`ontology_technical_identity`），
    而提案里的 `class_name` 是 PascalCase；属性/关系必须用落库键才能找到对象。
    """
    from app.models import OntologyEntity, OntologyModel

    model_id = (
        await db.execute(
            select(OntologyModel.id)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if model_id is None:
        return {}
    rows = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(model_id),
            )
        )
    ).scalars().all()
    mapping: dict[str, str] = {}
    for row in rows:
        entity_key = _strip(row.entity_key)
        if not entity_key:
            continue
        for ref in (row.source_refs if isinstance(row.source_refs, list) else []):
            if not isinstance(ref, dict):
                continue
            ref_datasource = ref.get("datasource_id")
            # datasource_id=0 是手动建模工作台的底稿（对象可能来自多个数据源）：
            # 这时不按数据源过滤，靠下面的 name/entity_key 兜底对齐。
            if datasource_id and ref_datasource is not None and int(ref_datasource or 0) != int(datasource_id):
                continue
            table = _strip(ref.get("table_name") or ref.get("table"))
            if table:
                mapping.setdefault(table.lower(), entity_key)
        # 兜底：提案的 class_name 与落库键只差大小写/分隔符时按 name_en 对齐
        for alias in (row.name_en, row.name_zh, entity_key):
            alias_text = _strip(alias)
            if alias_text:
                mapping.setdefault(alias_text.lower(), entity_key)
    return mapping


def _remap_entity_keys(
    canonical_by_table: dict[str, str],
    field_batches: list[dict[str, Any]],
    attribute_payloads: list[dict[str, Any]],
) -> None:
    """把批次/属性载荷里的实体键换成落库真实键（就地修改）。

    批次按来源表名对齐；「空白开始」手动建的对象没有来源表，只能按载荷里带的
    `entity_key`（= 提案的 class_name）去对，落到同一张规范化索引里。

    **载荷自己写明的对象键优先于按表名对齐**（2026-09-29 手动建模画布）：画布允许
    「一张表拆到两个对象」，这时同一张表对应两个对象键，按表名对齐会把拆出去的属性
    全并回第一个对象（真机回归：拆分的字段消失、全落到同一个对象上）。载荷能解析出
    自己的对象时以它为准，解析不到才退回按表名对齐。
    """
    if not canonical_by_table:
        return

    def canonical_for(table_name: str, entity_key: str) -> str:
        return (
            canonical_by_table.get(_strip(entity_key).lower())
            or canonical_by_table.get(_strip(table_name).lower())
            or ""
        )

    for batch in field_batches:
        canonical = canonical_for(batch.get("table_name"), batch.get("entity_key"))
        if canonical:
            batch["entity_key"] = canonical
    for attribute in attribute_payloads:
        table = (attribute.get("source_field_refs") or {}).get("table_name")
        canonical = canonical_for(table, attribute.get("entity_key"))
        if canonical:
            attribute["entity_key"] = canonical


def _remap_relationship_entity_keys(
    canonical_by_table: dict[str, str],
    relationship_payloads: list[dict[str, Any]],
) -> None:
    """把关系载荷的端点键换成落库真实键（就地修改）。

    和批次/属性同理：提案给的是 PascalCase `class_name`（`MilDeliverable`），落库键是
    snake_case（`mil_deliverable`）；先按调用方声明的端点和已落库别名对齐。
    多表连接的第一条子句可能是「桥表→端点」，不能据此改写业务关系两端。
    **必须做这一步**，否则后续按落库键查身份表达式会全部落空（多词表名
    尤其明显：`MilDeliverable`.lower() ≠ `mil_deliverable`）。
    """
    if not canonical_by_table:
        return
    for payload in relationship_payloads:
        if not isinstance(payload, dict):
            continue
        rule = payload.get("relationship_rule")
        rule = rule if isinstance(rule, dict) else {}
        joins = rule.get("join_condition")
        join = joins[0] if isinstance(joins, list) and joins and isinstance(joins[0], dict) else {}
        for key_field, table_field in (
            ("source_entity_key", "from_table"),
            ("target_entity_key", "to_table"),
        ):
            declared = _strip(payload.get(key_field))
            canonical = canonical_by_table.get(declared.lower()) or canonical_by_table.get(_snake_key(declared))
            # Legacy one-clause candidates can lack a canonical endpoint alias.
            # A multi-clause join never identifies the business endpoints by
            # clause position; leave unresolved declarations to write validation.
            if not canonical and isinstance(joins, list) and len(joins) == 1:
                table = _strip(join.get(table_field))
                canonical = canonical_by_table.get(table.lower()) if table else ""
            if canonical:
                payload[key_field] = canonical


async def _persisted_identity_rules_by_entity(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None = None,
) -> dict[str, dict[str, Any]]:
    """回读本体对象身份规则，保留多表身份的来源键。

    关系写入门禁要求 `relationship_rule.from/to_id_expression` **复用对象当前身份
    规则**（否则 `relationship_rule_identity_expression_mismatch` 整批拒写，用户看到
    「本体关系未通过写入前校验，未写入结构化事实源。」）。提案与提交载荷里的
    `class_name` 与落库键不同形（PascalCase/大小写/分隔符），所以必须按落库事实读；
    指定本体时只读该本体，否则取该项目最新本体。
    """
    from app.models import OntologyEntity, OntologyModel
    from services.ontology_identity_compatibility import effective_entity_identity

    model_id = ontology_id if ontology_id is not None else (
        await db.execute(
            select(OntologyModel.id)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if model_id is None:
        return {}
    rows = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(model_id),
            )
        )
    ).scalars().all()
    rules: dict[str, dict[str, Any]] = {}
    for row in rows:
        identity_rule = effective_entity_identity(row)
        expression = _strip(identity_rule.get("id_expression"))
        if not expression:
            continue
        for alias in (row.entity_key, row.name_en, row.name_zh):
            alias_text = _strip(alias)
            if alias_text:
                rules.setdefault(alias_text.lower(), identity_rule)
    return rules


def _fill_relationship_identity_expressions(
    identities_by_entity: dict[str, Any],
    relationship_payloads: list[dict[str, Any]],
) -> None:
    """给 source_backed 关系对齐端点 ID 表达式（就地修改）。

    端点对象的身份表达式以**库里的事实**为准：工作台底稿里带回来的生成规则可能是
    对象身份改过之前算的（手动建模允许改身份规则），照样会被
    `relationship_rule_identity_expression_mismatch` 整批拒写。所以这里不只补空值，
    也用当前身份表达式刷新过期值。多表对象已有的合法来源键保持原样。
    缺身份规则的对象保持原样，交由写入门禁按 `relationship_endpoint_identity_missing`
    如实报错，不在这里糊一个表达式。
    """
    from services.ontology_relationship_contract import relationship_endpoint_identity_expressions

    for payload in relationship_payloads:
        if str(payload.get("materialization_mode") or "").strip().lower() == "semantic_only":
            # 仅语义关系没有物化规则：往它那个空规则里补端点 ID 表达式会让
            # `relationship_rule` 变成**非空**，写入门禁 `semantic_only_relationship_rule_forbidden`
            # 就会把整批关系拒写（真机 262「空白开始 + 仅语义关系」实测）。
            continue
        rule = payload.get("relationship_rule")
        if not isinstance(rule, dict):
            continue
        for field, direction in (("from_id_expression", "source_entity_key"), ("to_id_expression", "target_entity_key")):
            endpoint = _strip(payload.get(direction))
            identity = identities_by_entity.get(endpoint.lower())
            if isinstance(identity, str):
                identity = {"id_expression": identity}
            accepted = relationship_endpoint_identity_expressions(identity, rule, field)
            if accepted and _strip(rule.get(field)) not in accepted:
                rule[field] = accepted[0]


async def commit_direct_mapping(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    user_id: int,
    entities: list[dict[str, Any]],
    relationships: list[dict[str, Any]],
    domains: list[dict[str, Any]],
    scope_hash: str = "",
    object_decisions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把用户确认后的 1:1 直映提案确定性写入本体。

    `scope_hash` 是提案读取时带上来的建模范围哈希：**2026-10-23 起只是可选对照信息**，
    写入侧由平台自己解析当前范围并按当前范围校验来源引用（旧行为"revision > 0 时缺 hash 直接拒写"
    已废止——那正是改表名/加数据源后范围版本自增导致全部本体写入被拒的死锁根因）。

    `object_decisions` 是**调用方自带的逐表对象边界决策**（生成式草稿必须带）：
    写门禁要求批量新增对象逐表说明为什么建成对象；草稿对象默认不产生决策，
    所以由草稿把它自己的判断传进来，与 `_build_entity_payloads` 生成的合并。
    """
    from services.tools.adapters.ontology import (
        adapter_commit_ontology_change_set,
        adapter_upsert_ontology_attributes,
        adapter_upsert_ontology_domains,
        adapter_upsert_ontology_entities,
        adapter_upsert_ontology_relationships,
    )

    conversation = SimpleNamespace(owner_user_id=user_id)
    scope_contract = {"scope_hash": _strip(scope_hash)} if _strip(scope_hash) else {}

    # 1) 业务域（domain_key 与对象 payload 的 domain_key 同口径：直接用域名）
    #    手动建模底稿带回来的域额外给了 domain_key（落库键）与 name_zh（展示名）：
    #    用户在界面上改的是展示名，归属必须仍按原来的键，否则会写出一个重名新域。
    domain_payload = {
        "project_id": int(project_id),
        "domains": [
            {
                "domain_key": _strip(item.get("domain_key") or item.get("name")),
                "name_zh": _strip(item.get("name_zh") or item.get("name")),
                "description": _strip(item.get("description")),
            }
            for item in domains
            if _strip(item.get("domain_key") or item.get("name"))
        ],
    }
    if domain_payload["domains"]:
        domain_result, _status, _ok = await adapter_upsert_ontology_domains(
            db, payload=domain_payload, conversation=conversation, session_id="direct-mapping"
        )
        if domain_result.get("success") is False and "blocked" in str(domain_result.get("error", "")):
            pass  # 域写入失败不阻断对象写入；继续

    # 2) 对象 + 对象边界决策
    # ⚠️ 先把调用方自带的决策存下来：下一行会把 `object_decisions` 重新绑定成
    # `_build_entity_payloads` 内部生成的那份（草稿对象默认是空的），
    # 直接遍历参数会遍历到空列表，决策就丢了（真机踩过）。
    caller_decisions = [
        dict(item) for item in (object_decisions or []) if isinstance(item, dict)
    ]
    entity_payloads, object_decisions, field_batches, attribute_payloads = _build_entity_payloads(entities, datasource_id)
    for item in caller_decisions:
        table = _strip(item.get("source_table") or item.get("table_name") or item.get("table"))
        if not table:
            continue
        if any(
            _strip(existing.get("source_table") or existing.get("table_name") or existing.get("table")) == table
            for existing in object_decisions
        ):
            continue
        object_decisions.append(item)
    # ── 结构体检（2026-11-01）：把确定性结构风险写进逐表对象边界决策理由 ──
    # 直映的边界决策此前统一是"表即对象、列即属性"，等于把默认当结论。这里附上该表
    # 的真实结构风险（业务编码身份 / 疑似连接表 / 多主体拆表），让决策表承载事实；
    # 体检失败只记日志，不阻断提交（它是提示，不是门禁）。
    structure_review: dict[str, Any] = {}
    try:
        from services.modeling_prescan import (
            build_scan_report,
            load_scan_tables,
            structure_risk_codes_by_table,
            summarize_structure_review,
        )

        scan_tables, _scan_truncated = await load_scan_tables(
            db, project_id=int(project_id), datasource_ids=[int(datasource_id)]
        )
        scan_report = build_scan_report(scan_tables)
        structure_review = summarize_structure_review(scan_report)
        _attach_structure_risk_to_decisions(
            object_decisions, structure_risk_codes_by_table(scan_report)
        )
    except Exception as error:  # noqa: BLE001 - 体检失败不阻断提交
        logger.warning("直映射提交结构体检失败: %s", error)

    if entity_payloads:
        entity_result, _status, _ok = await adapter_upsert_ontology_entities(
            db,
            payload={
                "project_id": int(project_id),
                "entities": entity_payloads,
                "object_decisions": object_decisions,
                **scope_contract,
            },
            conversation=conversation,
            session_id="direct-mapping",
        )
        if entity_result.get("success") is False:
            return {
                "success": False,
                "stage": "entities",
                "error": entity_result.get("error") or "写入对象失败",
                "detail": entity_result,
            }

    # 2b) 对象写入时平台会把 entity_key 规范化（PascalCase → 全小写 snake_case），
    #     属性和关系如果继续用 class_name（Orders）去找对象就会报
    #     「本体对象不存在：Orders」。这里回读一次真实键，把来源表映射到落库键。
    canonical_by_table = await _canonical_entity_keys_by_table(
        db, project_id=int(project_id), datasource_id=int(datasource_id)
    )
    _remap_entity_keys(canonical_by_table, field_batches, attribute_payloads)

    # 3) 属性 + 1:1 直连字段映射（source_field_batches 确定性物化）
    #    用户改过的属性随 attribute_payloads 显式提交（批次里已 exclude 同名字段），
    #    否则物化出的原值会把用户改的中文名/英文名/类型覆盖回去。
    if field_batches or attribute_payloads:
        attr_result, _status, _ok = await adapter_upsert_ontology_attributes(
            db,
            payload={
                "project_id": int(project_id),
                "attributes": attribute_payloads,
                "source_field_batches": field_batches,
                **scope_contract,
            },
            conversation=conversation,
            session_id="direct-mapping",
        )
        if attr_result.get("success") is False:
            return {
                "success": False,
                "stage": "attributes",
                "error": attr_result.get("error") or "写入属性/字段映射失败",
                "detail": attr_result,
            }

    # 4) 关系
    relationship_payloads = _build_relationship_payloads(
        relationships, entities, datasource_id=int(datasource_id)
    )
    relationship_feedback = {}
    if relationship_payloads:
        # 关系端点 ID 表达式必须复用对象当前身份规则：提案里虽然算了 identity_rule，
        # 但落库键/表达式以库内事实为准，这里先把端点键归一到落库键，再回读身份表达式补齐，
        # 避免整批关系被门禁拒写（relationship_rule_identity_expression_mismatch）。
        _remap_relationship_entity_keys(canonical_by_table, relationship_payloads)
        identity_rules = await _persisted_identity_rules_by_entity(
            db, project_id=int(project_id)
        )
        _fill_relationship_identity_expressions(identity_rules, relationship_payloads)
        rel_result, _status, _ok = await adapter_upsert_ontology_relationships(
            db,
            payload={
                "project_id": int(project_id),
                "relationships": relationship_payloads,
                # 确定性入口 = 用户填什么就写什么：纯谓词契约（谓词不能重复/拼接端点名词）是
                # 给 AI 生成用的质量约束，不在这里拦——写完用户自己会改，不改也不影响数据同步
                # （2026-09-21 用户口径：1:1 直映建模不要校验这个，其它校验照常）。
                "skip_predicate_contract": True,
                **scope_contract,
            },
            conversation=conversation,
            session_id="direct-mapping",
        )
        if rel_result.get("success") is False:
            return {
                "success": False,
                "stage": "relationships",
                "error": rel_result.get("error") or "写入关系失败",
                "detail": rel_result,
            }
        relationship_feedback = rel_result.get('binding_feedback') or {}

    # 5) 提交变更集
    commit_result, _status, _ok = await adapter_commit_ontology_change_set(
        db,
        payload={
            "project_id": int(project_id),
            "change_type": "modeling",
            "summary": f"1:1 直映建模：{len(entity_payloads)} 个对象、{len(relationship_payloads)} 条关系",
            "change_payload": {
                "source": "direct_mapping_commit",
                "entity_count": len(entity_payloads),
                "relationship_count": len(relationship_payloads),
                "field_batch_count": len(field_batches),
                "domain_count": len(domain_payload["domains"]),
            },
        },
        conversation=conversation,
        session_id="direct-mapping",
    )
    if commit_result.get("success") is False:
        return {
            "success": False,
            "stage": "commit",
            "error": commit_result.get("error") or "提交变更集失败",
            "detail": commit_result,
        }

    return {
        "success": True,
        "entity_count": len(entity_payloads),
        "field_batch_count": len(field_batches),
        "relationship_count": len(relationship_payloads),
        "relationship_binding_feedback": relationship_feedback,
        "domain_count": len(domain_payload["domains"]),
        # 结构体检回执：页面可在成功提示中带出"哪些表有结构风险、已在决策理由里留痕"。
        "structure_review": structure_review,
    }
