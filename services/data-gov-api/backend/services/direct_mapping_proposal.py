"""1:1 直映建模提案引擎（零 LLM，纯确定性）。

从已持久化的数据源 Schema（表/字段/主键/外键/注释）确定性生成「1:1 直映」建模提案：
表 → 对象、列 → 属性、主键 → 身份规则、外键/命名模式 → 关系候选、schema → 业务域。
不做对象边界推理、宽表拆合或语义推断，全部交给前端确认弹框让用户裁决。

对应架构文档：`docs/architecture/2026-09-12-deterministic-ontology-modeling-mode.md`
（本模块是该方案 P0 提案引擎在「1:1 直映」这一特例下的落地）。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models import DataSource, OntologyAttribute, OntologyEntity, TableSchema
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.synthetic_row_identity import is_synthetic_source_field

logger = get_logger(__name__)

ENGINE_KEY = "direct_mapping_proposal/v1"

# 关系候选「预期关联度」的受控样本规模与候选计分上限（只读采样，不写任何事实）。
# 与关系编辑弹框的「连接预期」同口径：命中率 = 源值去重后能在目标样本中找到的比例。
EXPECTED_MATCH_SAMPLE_SIZE = 200
EXPECTED_MATCH_MAX_CANDIDATES = 80

# 关系型/文件型结构化数据源类型（有持久化 TableSchema）
STRUCTURED_DATASOURCE_TYPES = LOCAL_STRUCTURED_SOURCE_TYPES | {
    "mysql", "polardb", "postgresql", "oracle", "sqlserver", "dm",
}

# 常见 SQL 类型 → 本体治理类型（1:1 直映只做同类型直连，不做转换）
# 已移除：类型归一化统一走 services.field_type_contract.canonical_governance_type，
# 不再在这里维护平行映射 + startswith 前缀匹配（2026-09-17）。

_IMPLIED_FK_SUFFIXES = ("_id", "_code", "_no", "_key", "_ref")

# 1:1 直映时对象身份规则的默认形态：单主键直连，联合键用稳定版本化哈希
_IDENTITY_STRATEGY = "single_table"


def _strip(value: Any) -> str:
    return str(value or "").strip()


def _column_name(column: dict[str, Any]) -> str:
    return _strip(column.get("name") or column.get("field_name") or column.get("column_name"))


def _column_comment(column: dict[str, Any]) -> str:
    return _strip(
        column.get("comment")
        or column.get("description")
        or column.get("column_comment")
        or column.get("field_comment")
    )


def _governance_type(raw_type: Any) -> str:
    """SQL/文件列类型 → 本体治理类型，委托唯一事实源；未识别时兜底 ``string``。

    2026-09-17：原来这里维护了一份平行映射表并用 ``startswith`` 前缀匹配
    （``decimal_extra`` 也会命中 ``decimal``）。类型归一化的事实源只有
    ``services.field_type_contract.canonical_governance_type``（精确别名表），
    这里直接委托，避免两套口径漂移（例如 NUMERIC 在那边已经是 ``decimal``）。
    """
    from services.field_type_contract import (
        UNKNOWN_TYPE_FALLBACK,
        canonical_governance_type,
    )

    return canonical_governance_type(raw_type) or UNKNOWN_TYPE_FALLBACK


def _class_name(table_name: str) -> str:
    """表名 → 对象技术键（canonical snake_case，与 L0 技术键同口径）。

    与数据接入（`technical_naming`）/本体 L0（`canonical_technical_key`）/M3 投影的
    归一化命名统一：直接产出跨库最兼容的 snake_case 技术键，不再生成 PascalCase 中间态。
    历史实现生成 PascalCase（`mil_project`→`MilProject`），落库时又被 `canonical_technical_key`
    折回 snake_case（= 原表名），绕一圈回到原点，还让字段映射 `target.class_name` 误匹配
    （见 docs/lessons/bugs.md 2026-09-15 条目）。
    """
    from services.ontology_technical_identity import normalize_technical_identifier

    return normalize_technical_identifier(_strip(table_name), force_fold=True) or "untitled"


def _entity_key(table_name: str) -> str:
    """稳定候选键：用表名做候选 key，避免同表多次生成产生漂移。"""
    return f"ent_{_strip(table_name)}"


def _attr_key(table_name: str, field_name: str) -> str:
    return f"attr_{_strip(table_name)}.{_strip(field_name)}"


def _build_identity_rule(
    table_name: str,
    primary_keys: list[str],
    *,
    datasource_id: int,
) -> dict[str, Any] | None:
    if not primary_keys:
        return None
    base = {
        "datasource_id": datasource_id,
        "primary_source_table": table_name,
        # 平台口径：source_key_fields 存**裸字段名**，表由 primary_source_table 承担；
        # 只有 id_expression 里才写 `{表.字段}` 表达式。写成 `表.字段` 会让
        # `ontology_modeling_source_evidence.collect_source_refs` 按字面找字段而
        # 在建模范围校验里报 not_found，1:1 直映的写入会被范围门禁直接拒掉。
        "source_key_fields": list(primary_keys),
    }
    if len(primary_keys) == 1:
        return {
            **base,
            "strategy": _IDENTITY_STRATEGY,
            "id_expression": f"{{namespace}}_{_class_name(table_name)}:{{{table_name}.{primary_keys[0]}}}",
        }
    return {
        **base,
        "strategy": "composite_key",
        "id_expression": (
            "hash_v1(" + ", ".join(f"{{{table_name}.{field}}}" for field in primary_keys) + ")"
        ),
    }


def _detect_implied_foreign_keys(
    table_name: str,
    columns: list[dict[str, Any]],
    declared_fk_columns: set[str] | None = None,
) -> list[dict[str, Any]]:
    """列名后缀 `_id/_code/_no/_key/_ref` 推断隐式外键候选（纯命名模式，无 AI）。

    **只推断「可能引用哪张表」，不推断目标字段**：早先这里硬编码
    `referenced_field_hint="id"`（"假设目标表主键叫 id"），对主键命名为
    `customer_code`/`order_no` 这类真实数据会产出一条目标字段根本不存在的候选，
    写入时被建模范围门禁判 `not_found` 整批拒写（项目 231 实测）。
    平台本来就有「指定主键」能力（模板导入时声明主键列、导入后编辑文件型数据源主键），
    所以目标字段一律取**目标表已声明的键**，取不到就不产出候选（2026-09-21 用户口径）。

    `declared_fk_columns`：已经有 DDL 外键的列**不再走命名推断**。否则同一列会产出一对一错
    两条关系（真机：`fk_to_unique.parent_code` 声明指向 `uniq_parent.code`，命名推断又造出
    `→ parent.id`；`fk_self.parent_id` 声明是自引用，命名推断造出 `→ parent.id`，
    而自引用候选后面会被丢弃，于是**只留下那条错的**）。
    """
    skip_columns = {
        str(name or "").strip().lower()
        for name in (declared_fk_columns or set())
        if str(name or "").strip()
    }
    implied: list[dict[str, Any]] = []
    for column in columns:
        if not isinstance(column, dict):
            continue
        name = _column_name(column).lower()
        if not name or column.get("primary_key"):
            continue
        if name in {"id", "uuid", "rid"}:
            continue
        if name in skip_columns:
            continue
        if any(name.endswith(suffix) for suffix in _IMPLIED_FK_SUFFIXES):
            stem = re.sub(rf"({'|'.join(_IMPLIED_FK_SUFFIXES)})$", "", name)
            if not stem:
                continue
            implied.append({
                "source_table": table_name,
                "source_field": _column_name(column),
                "referenced_table_hint": stem,
                "inference_method": "naming_pattern",
            })
    return implied


def _suggest_predicate(source_table: str, target_table: str) -> str:
    """关系谓词兜底：外键/命名模式候选默认「归属于」（FK 语义：从表归属于主表）。

    这是机械兜底（"orders.customer_id -> customers" 读作「订单归属于客户」），
    具体谓词仍由用户在确认弹框里改；不做更激进的语义臆造。
    """
    return "归属于"


def _candidate_predicate(fk: dict[str, Any], source_table: str, target_table: str) -> str:
    """关系候选谓词：**声明的「关系名称」优先**，没有声明才用兜底「归属于」。

    关系 Sheet 的「关系中文名 / 关系英文名」（或旧「关系名称」）列就是给这件事用的。
    写法不合谓词契约的声明交给写入层收敛，这里不做语义改写也不臆造。
    """
    declared = _strip(
        fk.get("relation_name") or fk.get("relationship_name") or fk.get("name")
    )
    return declared or _suggest_predicate(source_table, target_table)


def _candidate_predicate_pair(
    fk: dict[str, Any], source_table: str, target_table: str
) -> dict[str, str]:
    """从关系 Sheet 读出一对「中文名 + 英文名」。

    优先「关系中文名 / 关系英文名」两列；旧模板只有「关系名称」一列时按内容判断中英文
    （历史上那一列有人填英文动词、有人填中文兜底），英文进 predicate_en、中文进
    predicate_zh。只填了一个时另一侧用机械兜底，交给 `_build_relationship_payloads` 收敛。
    """
    declared_zh = _strip(fk.get("relation_name_zh") or "")
    declared_en = _strip(fk.get("relation_name_en") or "")
    legacy = _strip(
        fk.get("relation_name") or fk.get("relationship_name") or fk.get("name") or ""
    )
    # 关系 Sheet 的「中文名」列历史上有人误填英文动词（delivers/submitted_by/led_by…）：
    # 英文一律路由到 predicate_en，中文槽用机械兜底，否则英文掉进 predicate_zh，
    # 提交时 predicate_en 被 _predicate_en 兜底成泛化「relatesTo」整批被拒写。
    def _looks_english(value: str) -> bool:
        return bool(value) and bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_.\-\s]*", value))
    if declared_zh and _looks_english(declared_zh):
        declared_en = declared_en or declared_zh
        declared_zh = ""
    if declared_zh or declared_en:
        return {
            "predicate_zh": declared_zh or _suggest_predicate(source_table, target_table),
            "predicate_en": declared_en,
        }
    if legacy:
        if _looks_english(legacy):
            # 旧「关系名称」列填的是英文动词（delivers/led_by…）：进英文槽，中文兜底
            return {
                "predicate_zh": _suggest_predicate(source_table, target_table),
                "predicate_en": legacy,
            }
        return {"predicate_zh": legacy, "predicate_en": ""}
    return {"predicate_zh": _suggest_predicate(source_table, target_table), "predicate_en": ""}


async def _load_tables(db: AsyncSession, datasource_id: int) -> list[TableSchema]:
    result = await db.execute(
        select(TableSchema)
        .where(TableSchema.data_source_id == int(datasource_id))
        .order_by(TableSchema.schema_name.asc().nullsfirst(), TableSchema.table_name.asc())
    )
    return list(result.scalars().all())


async def attach_expected_match_rates(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    relationships: list[dict[str, Any]],
    sample_size: int = EXPECTED_MATCH_SAMPLE_SIZE,
) -> dict[str, Any]:
    """为每个关系候选附「预期关联度」（受控样本命中率）。

    与关系编辑弹框的「连接预期」同口径，但**只读**：直接采样两张端点表各一次
    并在内存里算命中率，不走 `verify_relationship_candidates`（那条路会把不达标
    候选写入人工复核队列，属于提交动作，提案预览不该触发）。

    命中率 = 源字段去重值中能在目标字段样本里找到的比例；按表缓存样本，
    成本与「涉及的表数」成正比而不是候选数。
    """
    from services.source_data_reader import SourceDataReader

    if not relationships:
        return {"scored": 0, "unavailable": 0}

    def _endpoint_fields(role: str) -> dict[str, set[str]]:
        fields: dict[str, set[str]] = {}
        for item in relationships:
            table_name = _strip(item.get(f"{role}_table"))
            field_name = _strip(item.get(f"{role}_field"))
            if table_name and field_name:
                fields.setdefault(table_name, set()).add(field_name)
        return fields

    source_fields = _endpoint_fields("source")
    target_fields = _endpoint_fields("target")
    needed: dict[str, set[str]] = {}
    for table_name, field_names in source_fields.items():
        needed.setdefault(table_name, set()).update(field_names)
    for table_name, field_names in target_fields.items():
        needed.setdefault(table_name, set()).update(field_names)

    reader = SourceDataReader(db)
    samples: dict[str, dict[str, list[str]]] = {}
    for table_name, field_names in needed.items():
        try:
            sample = await reader.read_table_sample(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_name=table_name,
                limit=int(sample_size),
                purpose="direct_mapping_expected_match",
                strategy="spread",
            )
        except Exception as exc:  # noqa: BLE001 - 采样不可用只影响关联度展示
            logger.info(
                "expected match sampling unavailable ds=%s table=%s reason=%s",
                datasource_id,
                table_name,
                str(exc)[:200],
            )
            samples[table_name] = {}
            continue
        values_by_field: dict[str, list[str]] = {name: [] for name in field_names}
        for row in list(getattr(sample, "rows", None) or []):
            for field_name in field_names:
                raw = row.get(field_name)
                if raw is None:
                    continue
                text = str(raw).strip()
                if text:
                    values_by_field[field_name].append(text)
        samples[table_name] = values_by_field

    scored = 0
    unavailable = 0
    for item in relationships:
        source_table = _strip(item.get("source_table"))
        source_field = _strip(item.get("source_field"))
        target_table = _strip(item.get("target_table"))
        target_field = _strip(item.get("target_field"))
        source_values = samples.get(source_table, {}).get(source_field) or []
        target_values = samples.get(target_table, {}).get(target_field) or []
        if not source_values or not target_values:
            unavailable += 1
            item["expected_match"] = {
                "available": False,
                "reason": "no_controlled_sample",
            }
            continue
        source_distinct = set(source_values)
        target_distinct = set(target_values)
        matched = source_distinct & target_distinct
        item["expected_match"] = {
            "available": True,
            "match_rate": round(len(matched) / len(source_distinct), 4),
            "source_sample_distinct_count": len(source_distinct),
            "matched_source_distinct_count": len(matched),
            "target_distinct_count": len(target_distinct),
            "target_unique_in_sample": len(target_values) == len(target_distinct),
            "sample_size": int(sample_size),
        }
        scored += 1
    return {"scored": scored, "unavailable": unavailable}


async def _load_existing_entities(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    datasource_id: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """读取本体里已存在的对象，供提案做「新增 / 已存在（更新）」判定。

    返回 (按来源表名索引, 按 entity_key 索引)。按表名索引优先：同一个表在本体里
    已经建模成某个对象时，再跑一次 1:1 直映必须复用它，而不是按表名重新生成一个
    新对象（否则会在本体里留下两份同源对象）。
    """
    by_table: dict[str, Any] = {}
    by_key: dict[str, Any] = {}
    rows = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    for row in rows:
        by_key[str(row.entity_key or "").strip()] = row
        refs = row.source_refs if isinstance(row.source_refs, list) else []
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            ref_datasource = ref.get("datasource_id")
            if ref_datasource is not None and int(ref_datasource or 0) != int(datasource_id):
                continue
            table = _strip(ref.get("table_name") or ref.get("table"))
            if table:
                by_table.setdefault(table.lower(), row)
    return by_table, by_key


async def _load_existing_attributes(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    entity_ids: list[int],
) -> dict[int, dict[str, Any]]:
    """读取已存在对象的属性，按 `entity_id -> {规范化 attr_key: 属性}` 索引。

    用途：提案里某个来源字段在本体里**已经是一个属性**时，才能把它交给本体建模页
    的真实属性弹框（`WorkbenchAttributeEditModal`）去改——那里的保存是直接写库的，
    提案态还不存在的属性没有可写目标。
    """
    if not entity_ids:
        return {}
    rows = (
        await db.execute(
            select(OntologyAttribute).where(
                OntologyAttribute.ontology_id == int(ontology_id),
                OntologyAttribute.entity_id.in_([int(item) for item in entity_ids]),
            )
        )
    ).scalars().all()
    by_entity: dict[int, dict[str, Any]] = {}
    for row in rows:
        bucket = by_entity.setdefault(int(row.entity_id), {})
        # 提案侧的键是**来源字段名**，所以优先按 source_field_refs 里的 field_name 对齐；
        # attr_key/name_en/name_zh 作为补充（本体属性被改过名时仍能找到）。
        field_names: list[str] = []
        refs = row.source_field_refs
        candidates = refs if isinstance(refs, list) else [refs]
        for ref in candidates:
            if not isinstance(ref, dict):
                continue
            field_names.append(_strip(ref.get("field_name") or ref.get("field")))
            nested = ref.get("fields")
            for item in (nested if isinstance(nested, list) else []):
                if isinstance(item, dict):
                    field_names.append(_strip(item.get("field_name") or item.get("field")))
        for alias in (row.attr_key, row.name_en, row.name_zh, *field_names):
            text = _strip(alias).lower()
            if text:
                bucket.setdefault(text, row)
    return by_entity


def _existing_identity_rule(source_refs: Any) -> dict[str, Any]:
    """对象身份规则存在 source_refs 里（`crud._identity_rule_from_source_refs` 同口径）。"""

    if isinstance(source_refs, dict):
        rule = source_refs.get("identity_rule")
        return dict(rule) if isinstance(rule, dict) else {}
    for ref in (source_refs if isinstance(source_refs, list) else []):
        if isinstance(ref, dict) and isinstance(ref.get("identity_rule"), dict):
            return dict(ref["identity_rule"])
    return {}


async def generate_direct_mapping_proposal(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    ontology_id: int | None = None,
    include_expected_match: bool = True,
) -> dict[str, Any]:
    """生成 1:1 直映建模提案（只读，不写入）。

    传 `ontology_id` 时会读取本体里已存在的对象：同源对象复用其 `class_name` /
    中文名 / 身份规则并标 `existing=True`，避免重复运行直映在本体里堆出重复对象。
    """
    from services.table_identity import resolve_table_identity

    datasource = (
        await db.execute(select(DataSource).where(DataSource.id == int(datasource_id)))
    ).scalar_one_or_none()
    if datasource is None:
        return {"success": False, "error": "数据源不存在"}
    if datasource.project_id != int(project_id):
        return {"success": False, "error": "数据源不属于当前项目"}

    source_type = _strip(datasource.type).lower()
    if source_type not in STRUCTURED_DATASOURCE_TYPES:
        return {
            "success": False,
            "error": f"数据源类型 {source_type or '未知'} 不支持 1:1 直映建模（仅支持结构化数据源）",
        }

    tables = await _load_tables(db, datasource_id)
    if not tables:
        return {"success": False, "error": "该数据源尚未识别表结构，请先执行「识别结构」"}

    existing_by_table: dict[str, Any] = {}
    existing_by_key: dict[str, Any] = {}
    if ontology_id:
        existing_by_table, existing_by_key = await _load_existing_entities(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            datasource_id=int(datasource_id),
        )

    existing_attributes: dict[int, dict[str, Any]] = {}
    if ontology_id and existing_by_table:
        existing_attributes = await _load_existing_attributes(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            entity_ids=[
                int(row.id)
                for row in {id(item): item for item in [*existing_by_table.values(), *existing_by_key.values()]}.values()
                if getattr(row, "id", None) is not None
            ],
        )

    entities: list[dict[str, Any]] = []
    relationship_candidates: list[dict[str, Any]] = []
    table_name_set = {_strip(table.table_name) for table in tables}
    # 每张表**已声明的主键列**（模板导入时声明的「主键列」/ 导入后编辑的主键）：
    # 只认单列主键；没声明或复合主键记为 ""，命名模式的外键候选就不产出（不猜 id）。
    # 必须先对**全部表**清点一遍：命名模式候选要跨表取目标表的主键，边遍历边填的话，
    # 表顺序（table_name 升序）里排在前面的引用表取不到排在后面的目标键，候选会整条漏掉
    # （项目 231 实测：contract.opportunity_code → opportunity 消失）。
    primary_key_by_table: dict[str, str] = {}
    for table in tables:
        table_name = _strip(table.table_name)
        columns = [
            column for column in (table.columns or [])
            if isinstance(column, dict) and _column_name(column)
            and not is_synthetic_source_field(column)
        ]
        if not table_name or not columns:
            continue
        # 身份口径统一走 table_identity（用户确认业务键 > 表级声明主键 > 列级标记）：
        # 只读列级 primary_key 会漏掉"用户在页面/对话里确认的业务键"，
        # 于是配了业务键仍生成不出 identity_rule（conv_6115f5f237e6 的 8 个对象）。
        identity = resolve_table_identity(
            table,
            config=datasource.config if isinstance(datasource.config, dict) else {},
        )
        primary_keys = list(identity["fields"])
        primary_key_by_table[table_name] = primary_keys[0] if len(primary_keys) == 1 else ""
    # schema_name → 业务域分组；没有 schema 的表归入默认域
    domain_names: set[str] = set()
    schema_entity_map: dict[str, list[str]] = {}

    for table in tables:
        table_name = _strip(table.table_name)
        columns = [
            column for column in (table.columns or [])
            if isinstance(column, dict) and _column_name(column)
            # 平台合成列（__datagov_row_key / __datagov_join_*）是存储簿记字段，
            # 不是业务来源字段：不参与属性候选、主键推断、隐式外键与关系候选。
            and not is_synthetic_source_field(column)
        ]
        if not table_name or not columns:
            continue

        # 身份字段同样走统一解析：`is_identity` 属性标记与 identity_rule 用的必须是同一套
        # 字段，否则"属性上标了身份、对象却没有身份规则"。
        identity = resolve_table_identity(
            table,
            config=datasource.config if isinstance(datasource.config, dict) else {},
        )
        primary_keys = list(identity["fields"])
        schema_name = _strip(table.schema_name) or "默认域"
        domain_names.add(schema_name)
        schema_entity_map.setdefault(schema_name, []).append(table_name)

        attributes: list[dict[str, Any]] = []
        for column in columns:
            field_name = _column_name(column)
            attributes.append({
                "candidate_key": _attr_key(table_name, field_name),
                "name_en": field_name,
                "name_zh": _column_comment(column) or field_name,
                "governance_type": _governance_type(column.get("type") or column.get("data_type")),
                "raw_type": _strip(column.get("type") or column.get("data_type")),
                "is_identity": field_name in primary_keys,
                "nullable": bool(column.get("nullable", True)),
                "mapping_type": "direct",
            })

        entity_key = _entity_key(table_name)
        generated_class_name = _class_name(table_name)
        # 同一张表在本体里已建模过时复用它，避免重复运行直映堆出重复对象
        existing = existing_by_table.get(table_name.lower()) or existing_by_key.get(generated_class_name)
        existing_identity_rule = _existing_identity_rule(existing.source_refs) if existing else {}
        generated_identity_rule = _build_identity_rule(
            table_name, primary_keys, datasource_id=int(datasource_id)
        )
        # 已存在对象上「已经是本体属性」的来源字段：标 existing_attribute，
        # 前端据此把它交给本体建模页的真实属性弹框（能直接写库 + 映射桥接）。
        known_attributes = existing_attributes.get(int(existing.id), {}) if existing else {}
        for attribute in attributes:
            hit = known_attributes.get(_strip(attribute.get("name_en")).lower())
            attribute["existing_attribute"] = hit is not None
            attribute["existing_attr_key"] = _strip(hit.attr_key) if hit is not None else ""
        entities.append({
            "candidate_key": entity_key,
            "table_name": table_name,
            "class_name": _strip(existing.entity_key) if existing else generated_class_name,
            "name_en": table_name,
            "name_zh": (
                _strip(existing.name_zh) if existing and _strip(existing.name_zh)
                else (_strip(table.table_comment) or _strip(table.table_ref) or table_name)
            ),
            "description": (
                _strip(existing.description) if existing and _strip(existing.description)
                else (_strip(table.table_comment) or "")
            ),
            "domain": schema_name,
            # 本体里已有对象时以其身份规则为准（它是当前已发布的真相），
            # 生成不出身份规则的表仍保持 None，交给用户在弹框里补。
            "identity_rule": existing_identity_rule or generated_identity_rule,
            "primary_keys": primary_keys,
            "source_table": table_name,
            "source_refs": [
                {
                    "datasource_id": int(datasource_id),
                    "datasource_name": _strip(datasource.name),
                    "table_name": table_name,
                }
            ],
            "attributes": attributes,
            "confidence": 1.0,
            "existing": bool(existing),
            "existing_class_name": _strip(existing.entity_key) if existing else "",
            "generated_class_name": generated_class_name,
        })

        # 1) 声明外键（关系 Sheet 必须同时给出目标表与目标字段，缺一即跳过——不猜）
        for fk in (table.foreign_keys or []):
            if not isinstance(fk, dict):
                continue
            referenced_table = _strip(fk.get("referenced_table") or fk.get("table"))
            source_field = _strip(fk.get("column") or fk.get("name") or fk.get("source_field"))
            referenced_field = _strip(fk.get("referenced_column") or fk.get("referenced_field"))
            if not referenced_table or not source_field or not referenced_field:
                continue
            if referenced_table not in table_name_set:
                continue
            predicate_pair = _candidate_predicate_pair(fk, table_name, referenced_table)
            relationship_candidates.append({
                "candidate_key": f"rel_{table_name}.{source_field}->{referenced_table}.{referenced_field}",
                "source_table": table_name,
                "source_field": source_field,
                "target_table": referenced_table,
                "target_field": referenced_field,
                "predicate": _candidate_predicate(fk, table_name, referenced_table),
                "predicate_zh": predicate_pair["predicate_zh"],
                "predicate_en": predicate_pair["predicate_en"],
                "inference_method": "declared_foreign_key",
                "confidence": 0.95,
                "evidence": [
                    {"signal": "foreign_key", "detail": f"{table_name}.{source_field} -> {referenced_table}.{referenced_field}"},
                ],
            })

        # 2) 隐式外键（命名模式）：只推「引用哪张表」；目标字段取**该表已声明的主键列**
        #    （模板导入时声明的「主键列」/ 导入后编辑的主键）——没有声明主键就没有这条候选。
        #    **已经声明 DDL 外键的列不再推断**，否则同一列会一对错（见函数注释）。
        declared_fk_columns = {
            _strip(fk.get("column") or fk.get("name") or fk.get("source_field"))
            for fk in (table.foreign_keys or [])
            if isinstance(fk, dict)
        }
        for implied in _detect_implied_foreign_keys(
            table_name, columns, declared_fk_columns=declared_fk_columns
        ):
            referenced_table = implied["referenced_table_hint"]
            if referenced_table not in table_name_set:
                continue
            target_field = primary_key_by_table.get(referenced_table) or ""
            if not target_field:
                continue
            relationship_candidates.append({
                "candidate_key": f"rel_{implied['source_table']}.{implied['source_field']}->{referenced_table}.{target_field}",
                "source_table": implied["source_table"],
                "source_field": implied["source_field"],
                "target_table": referenced_table,
                "target_field": target_field,
                "predicate": _suggest_predicate(implied["source_table"], referenced_table),
                "predicate_zh": _suggest_predicate(implied["source_table"], referenced_table),
                "predicate_en": "",
                "inference_method": implied["inference_method"],
                "confidence": 0.7,
                "evidence": [
                    {"signal": "naming_pattern", "detail": f"{implied['source_table']}.{implied['source_field']} 后缀命中外键命名模式"},
                ],
            })

    # 关系候选去重（同 source_field→target_table 只保留置信度最高的一条）
    declared_sources = {
        (candidate["source_table"], candidate["source_field"])
        for candidate in relationship_candidates
        if candidate["inference_method"] == "declared_foreign_key"
    }
    deduped_relationships: dict[str, dict[str, Any]] = {}
    for candidate in relationship_candidates:
        # DDL 外键是硬证据，命名推断是猜测：同一列有声明外键时，猜的那条一律丢掉
        # （否则会像真机那样同一列产出一对一错两条关系）。
        if (
            candidate["inference_method"] == "naming_pattern"
            and (candidate["source_table"], candidate["source_field"]) in declared_sources
        ):
            continue
        key = f"{candidate['source_table']}.{candidate['source_field']}->{candidate['target_table']}"
        existing = deduped_relationships.get(key)
        if existing is None or candidate["confidence"] > existing["confidence"]:
            deduped_relationships[key] = candidate
    relationships = list(deduped_relationships.values())

    # 自引用关系在直映里默认不建（对象还没定，谓词方向要用户裁决）
    # 但不能**静默**丢掉：丢了之后用户只看到"没有这条关系"，不知道是"需要裁决"。
    skipped_relationships = [
        {
            "source_table": item["source_table"],
            "source_field": item["source_field"],
            "target_table": item["target_table"],
            "target_field": item["target_field"],
            "inference_method": item["inference_method"],
            "confidence": item["confidence"],
            "reason": "self_reference_needs_user_decision",
            "message": "自引用外键（树/层级）：直映不自动建关系，父子谓词方向需要用户裁决",
        }
        for item in relationships
        if item["source_table"] == item["target_table"]
    ]
    relationships = [item for item in relationships if item["source_table"] != item["target_table"]]

    domains = [
        {
            "name": domain_name,
            "description": "由数据源 schema 确定性归组",
            "tables": schema_entity_map.get(domain_name, []),
        }
        for domain_name in sorted(domain_names)
    ]

    # 每个关系候选的「预期关联度」：受控样本命中率（只读采样，不写复核队列）。
    # 候选很多时按上限截断计分，未计分的候选在 UI 里显示"未计算"而不是假分数。
    expected_match_summary: dict[str, Any] = {"scored": 0, "unavailable": 0, "skipped": 0}
    if include_expected_match and relationships:
        scored_scope = relationships[:EXPECTED_MATCH_MAX_CANDIDATES]
        expected_match_summary.update(
            await attach_expected_match_rates(
                db,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                relationships=scored_scope,
            )
        )
        expected_match_summary["skipped"] = len(relationships) - len(scored_scope)

    # 建模范围哈希：**可选对照信息**（2026-10-23 起不再强制）。写入侧由平台自己解析当前范围
    # 并按当前范围校验来源引用，因此用户在「建模范围」里改过任何一项后，1:1 直映仍然写得进去。
    scope_hash = ""
    try:
        from services.ontology_modeling_scope import OntologyModelingScopeService

        scope_hash = str(
            (await OntologyModelingScopeService(db).resolve_project(int(project_id))).scope_hash or ""
        )
    except Exception as error:  # noqa: BLE001 - 范围不可读时不阻断只读提案
        logger.warning("读取建模范围哈希失败: %s", error)

    # ── 结构体检（2026-11-01）：直映不再只是"表→对象照抄"，写入前先把确定性结构风险
    # 算出来随提案返回（与 scan_modeling_scope 同一份判据集）。只读、不阻断：
    # 页面弹框据此提示，用户在确认时逐条处置。
    structure_review: dict[str, Any] = {}
    try:
        from services.modeling_prescan import build_scan_report, summarize_structure_review

        structure_review = summarize_structure_review(
            build_scan_report(
                [
                    {
                        "datasource_id": int(datasource_id),
                        "datasource_name": _strip(datasource.name),
                        "table_name": _strip(table.table_name),
                        "table_comment": _strip(
                            getattr(table, "table_comment", "")
                            or getattr(table, "table_ref", "")
                        ),
                        "columns": table.columns or [],
                        "foreign_keys": table.foreign_keys or [],
                        "row_count": getattr(table, "row_count", 0) or 0,
                    }
                    for table in tables
                ]
            )
        )
    except Exception as error:  # noqa: BLE001 - 体检失败不阻断只读提案
        logger.warning("直映提案结构体检失败: %s", error)

    # 桥表"不建对象"建议（2026-11-01）：纯连接表建成本体对象后，目标端会多出一个
    # 只有两个外键的类，且容易把 N:M 拆成两个 N:1。这里把"每列都是键且都落到目标列"
    # 的连接表标出来，让确认弹框 / 调用方决定是否跳过建对象、直接写两端 many_to_many。
    bridge_targets_by_table: dict[str, list[str]] = {}
    for risk in (structure_review.get("risk_tables") or []):
        if not isinstance(risk, dict):
            continue
        table_key = _strip(risk.get("table_name")).lower()
        for signal in risk.get("signals") or []:
            if (
                isinstance(signal, dict)
                and signal.get("code") == "A_BRIDGE_TABLE"
                and signal.get("recommended_object_decision")
            ):
                bridge_targets_by_table[table_key] = [
                    str(item) for item in (signal.get("linked_tables") or []) if str(item or "").strip()
                ]
    for entity in entities:
        targets = bridge_targets_by_table.get(_strip(entity.get("table_name")).lower())
        if not targets:
            continue
        entity["suggest_skip_object"] = True
        entity["bridge_targets"] = targets
        entity["suggested_object_decision"] = "relationship_evidence_only"

    return {
        "success": True,
        "engine": ENGINE_KEY,
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "ontology_id": int(ontology_id) if ontology_id else None,
        "scope_hash": scope_hash,
        "datasource_name": _strip(datasource.name),
        "datasource_type": source_type,
        "entities": entities,
        "relationships": relationships,
        "skipped_relationships": skipped_relationships,
        "domains": domains,
        "summary": {
            "table_count": len(tables),
            "entity_count": len(entities),
            "existing_entity_count": sum(1 for item in entities if item.get("existing")),
            "attribute_count": sum(len(item["attributes"]) for item in entities),
            "relationship_candidate_count": len(relationships),
            "domain_count": len(domains),
            "expected_match": expected_match_summary,
            "structure_review_risk_table_count": int(
                (structure_review or {}).get("risk_table_count") or 0
            ),
        },
        "structure_review": structure_review,
    }
