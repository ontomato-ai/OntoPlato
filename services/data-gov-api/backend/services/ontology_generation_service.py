"""Deterministic sample data generation bound to an ontology snapshot."""

from __future__ import annotations

import ast
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import math
import random
import re
from typing import Any, Iterator

from services.ontology_contracts import normalize_attribute_contract, validate_attribute_value
from services.source_identity import canonical_source_token
from services.target_dialect_contract import canonical_temporal_value


GENERATOR_CONTRACT_VERSION = "ontology_synthetic/v4"
# v4（2026-10-14，用户拍板）：删除「快速模式」的全部值编造层（内置语义池、组合式素材、
# 自由文本模板、按语义的数值区间、近两年时间区间、布尔默认比例、同行语义联动）。
# 平台只保证结构与闭环；语义值必须由本体依据、生成计划、字典、种子行或来源样例提供，
# 给不出就留空并记为 missing_evidence（见 summarize_semantic_coverage）。
# 上限按「每对象 10 万」设计；单次总量上限用于 fan-out 预估前置校验，超限显式拒绝。
DEFAULT_MAX_ROWS_PER_ENTITY = 100000
DEFAULT_MAX_ROWS_PER_RUN = 1000000
DEFAULT_CHUNK_SIZE = 1000
# 未显式声明的关系延伸分布：允许「父无子」（更贴近真实业务），上限 5。
DEFAULT_FANOUT: dict[str, Any] = {"distribution": "uniform", "min": 0, "max": 5}
_ORPHAN_POLICIES = {"require_root"}
_VALID_MODES = {"business_sample", "boundary_test", "mixed"}

# 数值分布形态：金额、数量这类业务值通常是长尾而非均匀。
_NUMERIC_DISTRIBUTIONS = {"uniform", "normal", "lognormal", "exponential", "pareto"}

_NON_VALUE_MARKERS = {
    "-",
    "--",
    "n/a",
    "na",
    "null",
    "none",
    "unknown",
    "未提供",
    "未知",
    "无",
}

def _contains_cjk(value: Any) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in str(value or ""))


def _semantic_text(attr: dict[str, Any]) -> str:
    constraints = attr.get("constraint_spec") if isinstance(attr.get("constraint_spec"), dict) else {}
    generation = attr.get("generation_spec") if isinstance(attr.get("generation_spec"), dict) else {}
    raw = attr.get("raw") if isinstance(attr.get("raw"), dict) else {}
    parts = [
        attr.get("attr_key"),
        attr.get("name_en"),
        attr.get("name_zh"),
        attr.get("description"),
        attr.get("semantic_type"),
        constraints.get("semantic_type"),
        generation.get("semantic_type"),
        generation.get("semantic_hint"),
        raw.get("semantic_type"),
        raw.get("description"),
    ]
    source_refs = attr.get("source_field_refs")
    refs = source_refs.get("fields") if isinstance(source_refs, dict) else source_refs
    if isinstance(source_refs, dict):
        refs = [source_refs, *(source_refs.get("fields") or [])]
    for ref in refs or []:
        if isinstance(ref, dict):
            parts.extend((ref.get("field_name"), ref.get("display_name"), ref.get("comment")))
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", " ".join(str(item or "") for item in parts).casefold()).strip()


@lru_cache(maxsize=256)
def _keyword_pattern(keyword: str) -> re.Pattern[str] | None:
    """英文关键词的边界匹配正则（编译一次复用；CJK 关键词返回 None）。"""
    token = str(keyword or "").casefold()
    if not token or _contains_cjk(token):
        return None
    return re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])")


def _has_semantic_keyword(text: str, *keywords: str) -> bool:
    for keyword in keywords:
        token = str(keyword or "").casefold()
        if not token:
            continue
        if _contains_cjk(token):
            if token in text:
                return True
            continue
        pattern = _keyword_pattern(token)
        if pattern is not None and pattern.search(text):
            return True
    return False


def _semantic_kind(attr: dict[str, Any]) -> str:
    constraints = attr.get("constraint_spec") if isinstance(attr.get("constraint_spec"), dict) else {}
    generation = attr.get("generation_spec") if isinstance(attr.get("generation_spec"), dict) else {}
    explicit = str(
        generation.get("semantic_type")
        or constraints.get("semantic_type")
        or attr.get("semantic_type")
        or ""
    ).strip().casefold().replace("-", "_")
    # 语义判定按属性文本缓存：逐行生成时同一属性会被判定上万次，
    # 每次重新做几十轮关键词匹配会让大数据量生成慢一个数量级。
    return _semantic_kind_for_text(_semantic_text(attr), explicit)


@lru_cache(maxsize=8192)
def _semantic_kind_for_text(text: str, explicit: str) -> str:
    aliases = {
        "identifier": "identifier",
        "id": "identifier",
        "code": "identifier",
        "person": "person_name",
        "name": "person_name",
        "email_address": "email",
        "phone_number": "phone",
        "mobile": "phone",
        "organization": "department",
        "team": "team_name",
        "employee_type": "employment_type",
        "employment": "employment_type",
        "percent": "percentage",
        "ratio": "percentage",
        "money": "amount",
        "currency_amount": "amount",
        "quantity": "quantity",
    }
    if explicit:
        return aliases.get(explicit, explicit)

    if _has_semantic_keyword(text, "email", "邮箱", "电子邮件"):
        return "email"
    if _has_semantic_keyword(text, "phone", "mobile", "telephone", "手机号", "手机", "电话"):
        return "phone"
    if _has_semantic_keyword(text, "姓名", "person name", "full name", "联系人", "负责人", "责任人", "经办人", "申请人", "审批人", "填报人") and not _has_semantic_keyword(text, "id", "code", "编号", "编码"):
        return "person_name"
    if _has_semantic_keyword(text, "team", "团队", "组名", "所属团队"):
        return "team_name"
    if _has_semantic_keyword(text, "department", "部门", "组织", "机构"):
        return "department"
    if _has_semantic_keyword(text, "employment status", "在职状态", "员工状态", "雇佣状态", "离职", "在职") and not _has_semantic_keyword(text, "status code", "状态码", "status id"):
        return "employment_status"
    if _has_semantic_keyword(text, "状态", "status", "state") and not _has_semantic_keyword(text, "status code", "状态码", "status id"):
        return "status"
    if _has_semantic_keyword(text, "employment type", "用工类型", "雇佣类型"):
        return "employment_type"
    # 密级必须先于「等级」判断：保密等级含「等级」二字，会被误当成资深等级。
    if _has_semantic_keyword(text, "密级", "保密等级", "涉密等级", "security clearance", "security level", "classification level"):
        return "security_level"
    # 信用/资信等级要先于「等级」判断，否则会被资深等级池（初级/中级/高级/专家）劫持。
    if _has_semantic_keyword(text, "信用等级", "信用级别", "资信等级", "信用评级", "credit rating", "credit grade"):
        return "credit_rating"
    if _has_semantic_keyword(text, "seniority level", "资深等级", "职级", "等级"):
        return "seniority_level"
    # 职称/职务：跨行业标准序列。带「类型/类别」时按类别处理（如「岗位类型」）。
    if _has_semantic_keyword(text, "职称", "职务", "岗位", "职位", "job title", "position") and not _has_semantic_keyword(text, "类型", "类别", "type", "category"):
        return "job_title"
    if _has_semantic_keyword(text, "service level", "服务等级", "服务级别"):
        return "service_level"
    # 用户 2026-09-30：数据频率与计量单位有明显现实取值域，先于泛化的「状态/类别」判定，
    # 避免它们落到「属性展示名 + 序号」的兜底模板（生成出 `价格行情数据频率1427` 这类假值）。
    if _has_semantic_keyword(text, "数据频率", "频率", "频度", "更新周期", "data frequency", "frequency"):
        return "data_frequency"
    if _has_semantic_keyword(text, "计量单位", "价格单位", "单位", "measure unit", "unit of measure") and not _has_semantic_keyword(text, "单位名称", "单位编码", "单位号"):
        return "unit"
    if _has_semantic_keyword(text, "gender", "性别"):
        return "gender"
    if _has_semantic_keyword(text, "city", "城市"):
        return "city"
    if _has_semantic_keyword(text, "province", "省份"):
        return "province"
    if _has_semantic_keyword(text, "country", "国家", "国籍", "国别", "nationality"):
        return "country"
    if _has_semantic_keyword(text, "category", "type", "类别", "分类", "类型"):
        return "category"
    if _has_semantic_keyword(text, "product name", "商品名称", "产品名称"):
        return "product_name"
    if _has_semantic_keyword(text, "service name", "服务名称", "服务项目"):
        return "service_name"
    if _has_semantic_keyword(text, "company name", "公司名称", "企业名称"):
        return "company_name"
    if _has_semantic_keyword(text, "名称", "name"):
        return "generic_name"
    if _has_semantic_keyword(text, "address", "地址", "住址", "籍贯", "注册地", "所在地", "通讯地址", "联系地址", "居住地", "收货地址", "发货地址"):
        return "address"
    if _has_semantic_keyword(text, "url", "链接", "网址"):
        return "url"
    if _has_semantic_keyword(text, "description", "comment", "remark", "note", "说明", "描述", "备注", "意见", "摘要", "结论", "原因", "建议", "措施"):
        return "free_text"
    if _has_semantic_keyword(text, "percentage", "percent", "rate", "ratio", "百分比", "比例", "率", "完成度", "进度", "占比", "折扣", "税率", "达成率", "覆盖率", "增长率"):
        return "percentage"
    if _has_semantic_keyword(text, "confidence", "置信度", "可信度"):
        return "confidence"
    if _has_semantic_keyword(text, "score", "评分", "分数"):
        return "score"
    if _has_semantic_keyword(text, "currency", "币种", "货币"):
        return "currency_code"
    if _has_semantic_keyword(text, "amount", "price", "cost", "fee", "money", "金额", "价格", "费用", "预算", "造价", "经费", "价款", "租金", "薪资", "工资", "成本", "单价", "总价", "合同额"):
        return "amount"
    if _has_semantic_keyword(text, "age", "年龄"):
        return "age"
    if _has_semantic_keyword(text, "year", "years", "年限", "年数", "工龄", "资历", "学制", "服役年限"):
        return "years"
    # 版本号有自己稳定的形态（v1.0 / 第1版），比通用编号更贴切；带 id/编号 时仍按标识处理。
    if _has_semantic_keyword(text, "版本", "version", "版次", "revision") and not _has_semantic_keyword(text, "id", "标识", "编号"):
        return "version"
    if _has_semantic_keyword(
        text,
        "id", "code", "number", "no",
        "编号", "编码", "单号", "工号", "标识",
        "isbn", "issn", "税号", "信用代码", "证件号", "护照号", "学号", "卡号",
        "邮编", "邮政编码", "流水号", "序号", "批号", "备案号", "注册号", "车牌号",
    ):
        return "identifier"
    if _has_semantic_keyword(text, "count", "quantity", "数量", "次数", "件数", "人数", "台数", "套数", "时长", "工期", "天数", "月数"):
        return "quantity"
    return "generic"


def _entity_label(entity: dict[str, Any]) -> str:
    return str(
        entity.get("name_zh")
        or entity.get("class_alias")
        or entity.get("nickname")
        or entity.get("alias")
        or entity.get("label")
        or entity.get("name")
        or entity.get("name_en")
        or entity.get("entity_key")
        or "对象"
    ).strip()


def _entity_prefix(entity: dict[str, Any]) -> str:
    name = str(entity.get("entity_key") or entity.get("name_en") or "entity").strip()
    known_prefixes = {
        "customer": "CUST",
        "customerservice": "CS",
        "order": "ORD",
        "product": "SKU",
        "deliveryperson": "DSP",
        "serviceorder": "SO",
        "serviceitem": "SVC",
        "session": "SES",
        "auditrecord": "AUD",
        "evidence": "EVD",
        "reason": "RSN",
    }
    known = known_prefixes.get(re.sub(r"[^a-z0-9]", "", name.casefold()))
    if known:
        return known
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|[0-9]+", name)
    if len(words) > 1:
        return "".join(word[0] for word in words).upper()[:6]
    return re.sub(r"[^A-Za-z0-9]", "", name).upper()[:6] or "DATA"


def _observed_values(attr: dict[str, Any]) -> list[Any]:
    values: list[Any] = []
    raw = attr.get("raw") if isinstance(attr.get("raw"), dict) else {}
    containers = [attr, raw]
    for container in containers:
        for key in ("sample_values", "observed_values", "value_examples", "examples"):
            candidate = container.get(key)
            if isinstance(candidate, list):
                values.extend(candidate)
        for evidence_key in ("type_evidence", "field_type_evidence", "evidence"):
            evidence = container.get(evidence_key)
            if isinstance(evidence, dict):
                candidate = evidence.get("sample_values") or evidence.get("observed_values")
                if isinstance(candidate, list):
                    values.extend(candidate)
    source_refs = attr.get("source_field_refs")
    refs = source_refs.get("fields") if isinstance(source_refs, dict) else source_refs
    if isinstance(source_refs, dict):
        refs = [source_refs, *(source_refs.get("fields") or [])]
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        for key in ("sample_values", "observed_values", "value_examples", "examples"):
            candidate = ref.get(key)
            if isinstance(candidate, list):
                values.extend(candidate)
        for evidence_key in ("type_evidence", "field_type_evidence", "evidence"):
            evidence = ref.get(evidence_key)
            if isinstance(evidence, dict):
                candidate = evidence.get("sample_values") or evidence.get("observed_values")
                if isinstance(candidate, list):
                    values.extend(candidate)
    result: list[Any] = []
    for value in values:
        if isinstance(value, (dict, list, tuple, set)):
            continue
        if value in (None, "") or str(value).strip().casefold() in _NON_VALUE_MARKERS or value in result:
            continue
        result.append(value)
        if len(result) >= 50:
            break
    return result


# 种子行消费方式：P0 只支持「抽列成池」。整行保骨架（preserve_rows）留待后续，
# 现在显式拒绝而不是猜——原样复制种子行会撞唯一键、破坏引用闭环。
SEED_ROW_MODES = {"extract_columns"}


def _seed_row_overrides(
    snapshot: dict[str, Any],
    raw_seed_rows: Any,
    *,
    explicit_plans: dict[tuple[str, str], dict[str, Any]],
) -> tuple[dict[tuple[str, str], dict[str, Any]], list[dict[str, Any]]]:
    """把「种子行」抽成属性候选池，返回 (覆盖项, 问题清单)。

    不变量：身份属性、引用属性、派生属性**永不**从种子行取值——身份由编码生成、
    引用由关系图绑定、派生由表达式计算；这些列被跳过时如实记 issue，不静默丢弃。
    显式 ``attribute_plans`` 优先于种子行（同属性已有显式计划时不覆盖）。
    """
    overrides: dict[tuple[str, str], dict[str, Any]] = {}
    issues: list[dict[str, Any]] = []
    items = raw_seed_rows if isinstance(raw_seed_rows, list) else []
    entities = {_entity_key(entity): entity for entity in _classes(snapshot)}
    collected: dict[tuple[str, str], list[Any]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            issues.append({"code": "seed_row_invalid", "message": f"seed_rows[{index}] 必须是对象"})
            continue
        entity_key = str(item.get("entity_key") or "").strip()
        entity = entities.get(entity_key)
        if entity is None:
            issues.append({
                "code": "seed_row_unknown_entity",
                "message": f"seed_rows[{index}] 的对象不存在于本体：{entity_key or '<empty>'}",
            })
            continue
        mode = str(item.get("mode") or "extract_columns").strip().lower()
        if mode not in SEED_ROW_MODES:
            issues.append({
                "code": "seed_row_mode_unsupported",
                "message": (
                    f"种子行模式 {mode} 暂不支持（当前只支持 extract_columns）。"
                    "整行保骨架会与原样复制一样破坏身份唯一与引用闭环，需要显式声明可扰动列后才可用。"
                ),
            })
            continue
        rows = [row for row in (item.get("rows") or []) if isinstance(row, dict)]
        if not rows:
            issues.append({
                "code": "seed_row_empty",
                "message": f"seed_rows[{index}]（{entity_key}）没有可用的样例行",
            })
            continue
        attr_by_name: dict[str, dict[str, Any]] = {}
        for attr in _attributes(entity):
            for name in (attr.get("attr_key"), attr.get("name_en"), attr.get("name")):
                text = str(name or "").strip()
                if text:
                    attr_by_name.setdefault(text, attr)
        identity_keys = _identity_attribute_keys(entity)
        for row in rows:
            for raw_name, raw_value in row.items():
                name = str(raw_name or "").strip()
                if not name or raw_value in (None, ""):
                    continue
                attr = attr_by_name.get(name)
                if attr is None:
                    issues.append({
                        "code": "seed_row_unknown_attribute",
                        "message": f"{entity_key}.{name} 不是该对象的属性，种子值被忽略",
                    })
                    continue
                attribute_key = _attribute_key(attr)
                if attribute_key in identity_keys:
                    issues.append({
                        "code": "seed_row_ignored_identity",
                        "message": f"{entity_key}.{attribute_key} 是身份属性，不接受种子值（由平台生成唯一编码）",
                    })
                    continue
                if _is_reference(attr):
                    issues.append({
                        "code": "seed_row_ignored_reference",
                        "message": f"{entity_key}.{attribute_key} 是引用属性，不接受种子值（由关系延伸绑定父行）",
                    })
                    continue
                contract = _contract(attr)
                if str(contract["generation_spec"].get("strategy") or "").strip().lower() == "derived":
                    issues.append({
                        "code": "seed_row_ignored_derived",
                        "message": f"{entity_key}.{attribute_key} 是派生属性，不接受种子值（由表达式计算）",
                    })
                    continue
                if (entity_key, attribute_key) in explicit_plans:
                    issues.append({
                        "code": "seed_row_overridden_by_plan",
                        "message": f"{entity_key}.{attribute_key} 已有显式取值计划，种子值不生效（显式计划优先）",
                    })
                    continue
                try:
                    value = _coerce_value(raw_value, contract["data_type"])
                except (TypeError, ValueError):
                    issues.append({
                        "code": "seed_row_value_uncoercible",
                        "message": f"{entity_key}.{attribute_key} 的种子值 {raw_value!r} 无法转换为 {contract['data_type']}",
                    })
                    continue
                if validate_attribute_value(value, contract["data_type"], contract["constraint_spec"]):
                    issues.append({
                        "code": "seed_row_value_rejected",
                        "message": f"{entity_key}.{attribute_key} 的种子值 {raw_value!r} 不满足属性约束，已丢弃",
                    })
                    continue
                bucket = collected.setdefault((entity_key, attribute_key), [])
                if value not in bucket:
                    bucket.append(value)
    for (entity_key, attribute_key), values in collected.items():
        if values:
            overrides[(entity_key, attribute_key)] = {"candidate_values": values}
    # 同一原因会逐行重复命中，按 (code, message) 去重，报告保持可读。
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for issue in issues:
        identity = (str(issue.get("code") or ""), str(issue.get("message") or ""))
        if identity in seen:
            continue
        seen.add(identity)
        deduped.append(issue)
    return overrides, deduped


def _attribute_plan_overrides(plan_snapshot: dict[str, Any] | None) -> dict[tuple[str, str], dict[str, Any]]:
    source = plan_snapshot if isinstance(plan_snapshot, dict) else {}
    raw_plans = (
        source.get("attribute_plans")
        or source.get("attributes")
        or (source.get("generation_plan") or {}).get("attribute_plans")
        or []
    )
    overrides: dict[tuple[str, str], dict[str, Any]] = {}
    if isinstance(raw_plans, dict):
        for entity_key, entity_plans in raw_plans.items():
            if not isinstance(entity_plans, dict):
                continue
            for attribute_key, item in entity_plans.items():
                if isinstance(item, dict):
                    overrides[(str(entity_key).strip(), str(attribute_key).strip())] = dict(item)
        return overrides
    for item in raw_plans if isinstance(raw_plans, list) else []:
        if not isinstance(item, dict):
            continue
        entity_key = str(item.get("entity_key") or item.get("class_name") or "").strip()
        attribute_key = str(item.get("attribute_key") or item.get("attr_key") or item.get("name_en") or "").strip()
        if entity_key and attribute_key:
            overrides[(entity_key, attribute_key)] = dict(item)
    return overrides


# attribute_plans 条目的「定位字段」：只用于找到要覆盖哪个属性，不进入 generation_spec。
_ATTRIBUTE_PLAN_IDENTITY_FIELDS = {
    "entity_key",
    "class_name",
    "attribute_key",
    "attr_key",
    "name_en",
}


def _apply_attribute_plan(
    attr: dict[str, Any],
    *,
    entity_key: str,
    overrides: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    key = _attribute_key(attr)
    override = overrides.get((entity_key, key)) or {}
    if not override:
        return attr
    result = dict(attr)
    generation = dict(attr.get("generation_spec") or {})
    proposed_generation = override.get("generation_spec")
    if isinstance(proposed_generation, dict):
        generation.update(proposed_generation)
    # 全量合并：attribute_plans 就是「属性生成的覆盖项」，schema 里声明过的每个字段都必须
    # 生效。2026-09-21 之前这里只回填 8 个字段，`expression` / `distribution` /
    # `use_observed_values` 被静默丢弃（文档承诺可用、实际不生效），模型按文档传了参数
    # 却拿不到效果，只能反复试——契约与实现必须一致。
    for field, value in override.items():
        if field in _ATTRIBUTE_PLAN_IDENTITY_FIELDS:
            continue
        generation[field] = value
    result["generation_spec"] = generation
    return result


def _dictionary_binding(generation: dict[str, Any]) -> tuple[str, str] | None:
    """读属性上的字典绑定：``strategy=dictionary`` + ``dictionary_key`` + ``dictionary_column``。

    这是「同一行几个字段必须整组一致」的唯一表达方式（型号名↔车身形式↔动力类型、
    物料名↔类别↔计量单位）：它们各自独立采样永远无法联动，只能整行取自字典的同一行。
    """
    if not isinstance(generation, dict):
        return None
    strategy = str(generation.get("strategy") or "").strip().lower()
    dict_key = str(generation.get("dictionary_key") or "").strip()
    column = str(generation.get("dictionary_column") or "").strip()
    if strategy != "dictionary" and not dict_key:
        return None
    return dict_key, column


def _dictionary_value(
    dictionaries: dict[str, dict[str, Any]],
    *,
    dictionary_key: str,
    column: str,
    choices: dict[str, int],
    entity_key: str,
    attribute_key: str,
) -> Any:
    table = dictionaries.get(dictionary_key)
    if table is None:
        raise ValueError(
            f"属性 {entity_key}.{attribute_key} 引用了未定义的字典: {dictionary_key or '<empty>'}"
        )
    columns = table["columns"]
    if column not in columns:
        raise ValueError(
            f"属性 {entity_key}.{attribute_key} 的 dictionary_column "
            f"{column or '<empty>'} 不在字典 {dictionary_key} 的列 {columns} 中"
        )
    row_index = choices.get(dictionary_key)
    if row_index is None:
        raise ValueError(f"字典 {dictionary_key} 未选中任何行")
    return table["rows"][row_index][columns.index(column)]


def _select_dictionary_choices(
    effective_attrs: list[dict[str, Any]],
    dictionaries: dict[str, dict[str, Any]],
    *,
    entity_key: str,
    index: int,
    rng: random.Random,
    boundary: bool,
    unique_keys: set[str],
    unique_values: dict[str, set[Any]],
) -> dict[str, int]:
    """为「本行用到的每个字典」选一行，同一字典的多个属性共用这一行。

    唯一性优先：若字典里某个被绑定属性要求唯一，则优先挑一条不与已用值冲突的字典行，
    避免「字典行随机 → 唯一约束撞车 → 生成失败」。
    """
    members: dict[str, list[tuple[str, str]]] = {}
    for attr in effective_attrs:
        binding = _dictionary_binding(attr.get("generation_spec") or {})
        if binding is None:
            continue
        members.setdefault(binding[0], []).append((binding[1], _attribute_key(attr)))
    choices: dict[str, int] = {}
    for dictionary_key, bindings in members.items():
        table = dictionaries.get(dictionary_key)
        if table is None:
            raise ValueError(
                f"对象 {entity_key} 的属性计划引用了未定义的字典: {dictionary_key or '<empty>'}"
            )
        columns = table["columns"]
        rows = table["rows"]
        order = list(range(len(rows)))
        if boundary:
            offset = index % len(order) if order else 0
            order = order[offset:] + order[:offset]
        else:
            rng.shuffle(order)
        chosen: int | None = None
        for candidate in order:
            conflict = False
            for column, attribute_key in bindings:
                if attribute_key not in unique_keys:
                    continue
                if column not in columns:
                    continue
                if rows[candidate][columns.index(column)] in unique_values.get(attribute_key, set()):
                    conflict = True
                    break
            if not conflict:
                chosen = candidate
                break
        choices[dictionary_key] = chosen if chosen is not None else order[0]
    return choices


def _normalize_dictionaries(
    raw: Any,
    *,
    by_key: dict[str, dict[str, Any]],
    attribute_plans: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """归一化「同行整组一致」的取值字典，并校验属性计划里的字典引用。

    字典是唯一能表达「同一行几个字段必须整组一致」的手段（型号名↔车身形式↔动力类型、
    物料名↔类别↔计量单位）：属性各自独立采样永远无法联动。契约写错时**显式报错**，
    不要静默忽略（否则模型以为联动生效、用户拿到的是自相矛盾的数据）。
    """
    dictionaries: dict[str, dict[str, Any]] = {}
    if raw is not None:
        if not isinstance(raw, list):
            raise ValueError("dictionaries 必须是数组，每项形如 {key, columns, rows}")
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("dictionaries 的每一项必须是 {key, columns, rows} 对象")
            dictionary_key = str(item.get("key") or "").strip()
            if not dictionary_key:
                raise ValueError("dictionaries 的每一项都必须有 key")
            if dictionary_key in dictionaries:
                raise ValueError(f"dictionaries 存在重复 key: {dictionary_key}")
            raw_columns = item.get("columns")
            if not isinstance(raw_columns, list) or not raw_columns:
                raise ValueError(f"字典 {dictionary_key} 必须声明非空 columns")
            columns = [str(column).strip() for column in raw_columns]
            if any(not column for column in columns):
                raise ValueError(f"字典 {dictionary_key} 的 columns 不能有空列名")
            if len(set(columns)) != len(columns):
                raise ValueError(f"字典 {dictionary_key} 的 columns 不能重复")
            raw_rows = item.get("rows")
            if not isinstance(raw_rows, list) or not raw_rows:
                raise ValueError(f"字典 {dictionary_key} 必须提供非空 rows")
            rows: list[list[Any]] = []
            for row in raw_rows:
                if not isinstance(row, list) or len(row) != len(columns):
                    raise ValueError(
                        f"字典 {dictionary_key} 的每一行都必须与 columns 等长（{len(columns)} 列）"
                    )
                rows.append(list(row))
            dictionaries[dictionary_key] = {"columns": columns, "rows": rows}

    for (entity_key, attribute_key), override in attribute_plans.items():
        binding = _dictionary_binding(override)
        if binding is None:
            continue
        dictionary_key, column = binding
        table = dictionaries.get(dictionary_key)
        if table is None:
            raise ValueError(
                f"属性 {entity_key}.{attribute_key} 引用了未定义的字典 {dictionary_key or '<empty>'}；"
                "请先在 plan.dictionaries 里声明它"
            )
        if column not in table["columns"]:
            raise ValueError(
                f"属性 {entity_key}.{attribute_key} 的 dictionary_column {column or '<empty>'} "
                f"不在字典 {dictionary_key} 的列 {table['columns']} 中"
            )
        entity = by_key.get(entity_key)
        if entity is None:
            raise ValueError(f"attribute_plans 包含未知对象: {entity_key}")
        known = {_attribute_key(attr) for attr in _attributes(entity)}
        if attribute_key not in known:
            # 用户 2026-09-30（真机证据 conv_1b8b6ad70656）：模型猜错属性名时原来只说"不存在属性"，
            # 它只能再猜一轮。改成**可执行**：直接列出该对象真实可用的属性名。
            available = "、".join(sorted(known)[:24]) or "（该对象暂无属性）"
            raise ValueError(
                f"对象 {entity_key} 不存在属性 {attribute_key}；该对象可用属性：{available}。"
                "请改用上面列出的属性名（attribute_plans 里不要写不存在的属性）。"
            )
    return dictionaries


def _generation_source(attr: dict[str, Any]) -> str:
    """值来源：explicit_contract / source_sample / missing_evidence。

    2026-10-14（用户拍板）：**平台不再自己编值**。「快速模式」的内置语义池、
    组合式素材（姓名/企业/地名/产品）、自由文本模板、按语义给的数值区间与
    「近两年」时间区间、布尔默认 true_rate 全部删除。值只能来自：
    本体声明的枚举/范围/取值、显式生成计划（候选值/模板/字典/派生/分布）、
    种子行，或来源里的真实样例；都给不出就是 ``missing_evidence``（留空）。
    """
    constraints = attr.get("constraint_spec") if isinstance(attr.get("constraint_spec"), dict) else {}
    generation = attr.get("generation_spec") if isinstance(attr.get("generation_spec"), dict) else {}
    if constraints.get("enum") or _candidate_values(generation):
        return "explicit_contract"
    if _safe_observed_values(attr):
        return "source_sample"
    # 身份/唯一属性由平台给稳定编码（结构依据）；声明了可确定生成的正则也算依据。
    if _attribute_key(attr) == "id" or (constraints.get("cardinality") or {}).get("unique"):
        return "explicit_contract"
    if (constraints.get("format") or {}).get("pattern"):
        return "explicit_contract"
    strategy = str(generation.get("strategy") or "").strip().lower()
    if strategy in {"template_sequence", "reference", "dictionary", "derived", "enum_choice"}:
        return "explicit_contract"
    bounds = constraints.get("range") if isinstance(constraints.get("range"), dict) else {}
    if strategy in {"uniform", "boolean_weighted"}:
        if bounds.get("min") is not None and bounds.get("max") is not None:
            return "explicit_contract"
        if strategy == "boolean_weighted" and "true_rate" in generation:
            return "explicit_contract"
    if bounds.get("min") is not None and bounds.get("max") is not None:
        return "explicit_contract"
    return "missing_evidence"


def _coerce_value(value: Any, data_type: str) -> Any:
    if value is None:
        return None
    if data_type in {"varchar", "text"}:
        return str(value)
    if data_type in {"int", "bigint"}:
        if isinstance(value, bool):
            raise ValueError("布尔值不能作为整数样例")
        parsed = int(value)
        if float(value) != parsed:
            raise ValueError("样例值不是整数")
        return parsed
    if data_type in {"double", "decimal"}:
        if isinstance(value, bool):
            raise ValueError("布尔值不能作为数值样例")
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("样例值必须是有限数值")
        return parsed
    if data_type == "boolean":
        if isinstance(value, bool):
            return value
        text = str(value).strip().casefold()
        # 只认平台类型契约里的布尔文本（field_type_contract._TRUE_TEXT/_FALSE_TEXT 同口径）。
        # 「启用/在职/停用/离职」这类业务词**不在这里猜**：它们要靠显式枚举映射表达，
        # 猜错的代价是往目标写一个语义不明的布尔值（2026-09-17 审计）。
        if text in {"true", "t", "yes", "y", "1", "是", "真"}:
            return True
        if text in {"false", "f", "no", "n", "0", "否", "假"}:
            return False
        raise ValueError("样例值不是布尔值")
    if data_type in {"date", "timestamp"}:
        # 日期/时间样例必须能按规范格式解析：旧实现直接 str(value) 透传，
        # 「2024年1月5日」这种样例会被原样写进生成数据，到同步端才炸。
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, date):
            if data_type == "date":
                return value.isoformat()
            parsed = datetime(value.year, value.month, value.day)
        else:
            text = str(value).strip()
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(f"样例值 {value!r} 不是规范日期/时间") from exc
        if data_type == "date":
            return parsed.date().isoformat()
        return canonical_temporal_value(parsed, target_type="timestamp")
    return str(value)


#: 个人标识类语义：来源里的真实样例**默认不复制**（隐私），必须由计划显式
#: `use_observed_values: true` 才采用；未显式授权时该属性留空（也不编造）。
_PERSONAL_SAMPLE_KINDS = {"person_name", "phone", "email", "id_card"}


def _safe_observed_values(attr: dict[str, Any]) -> list[Any]:
    """本体/来源已经给出的真实取值——唯一「有依据」的值来源，直接采用。

    2026-10-14：删掉内置语义池后，原先「只有白名单语义才允许用真实样例」的限制
    必须撤掉；否则连真实样例都被挡在门外，属性只能留空（那与"让 AI 提供值"矛盾）。
    保留一条**隐私护栏**：个人标识类（姓名/电话/邮箱/证件号）默认不复制来源样例，
    需要显式 opt-in —— 既不编假名字，也不把真实个人信息带进样例数据。
    """
    generation = attr.get("generation_spec") if isinstance(attr.get("generation_spec"), dict) else {}
    if generation.get("use_observed_values") is True:
        return _observed_values(attr)
    if _semantic_kind(attr) in _PERSONAL_SAMPLE_KINDS:
        return []
    return _observed_values(attr)


def _valid_candidates(attr: dict[str, Any], data_type: str, constraints: dict[str, Any], generation: dict[str, Any]) -> list[Any]:
    raw_candidates = [*_candidate_values(generation), *_safe_observed_values(attr)]
    result: list[Any] = []
    for raw_value in raw_candidates:
        try:
            value = _coerce_value(raw_value, data_type)
        except (TypeError, ValueError):
            continue
        if validate_attribute_value(value, data_type, constraints):
            continue
        if value not in result:
            result.append(value)
    return result


def _regex_sequence_value(pattern: str, index: int) -> str | None:
    body = str(pattern or "").strip()
    if body.startswith("^"):
        body = body[1:]
    if body.endswith("$"):
        body = body[:-1]
    match = re.fullmatch(
        r"(?P<prefix>[A-Za-z0-9_:/.-]*)(?:\\d|\[0-9\])\{(?P<width>\d+)\}(?P<suffix>[A-Za-z0-9_:/.-]*)",
        body,
    )
    if not match:
        return None
    width = int(match.group("width"))
    return f"{match.group('prefix')}{index + 1:0{width}d}{match.group('suffix')}"


def _classes(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in snapshot.get("classes") or [] if isinstance(item, dict)]


def _attributes(entity: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in entity.get("attributes") or [] if isinstance(item, dict)]


def _entity_key(entity: dict[str, Any]) -> str:
    return str(entity.get("entity_key") or entity.get("class_name") or entity.get("name_en") or "").strip()


def _attribute_key(attr: dict[str, Any]) -> str:
    return str(attr.get("attr_key") or attr.get("name_en") or attr.get("name") or "field").strip()


def _source_ref_records(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict) and isinstance(value.get("fields"), list):
        raw_items = [value, *value.get("fields", [])]
    elif isinstance(value, dict):
        raw_items = [value]
    elif isinstance(value, list):
        raw_items = value
    else:
        raw_items = []
    return [dict(item) for item in raw_items if isinstance(item, dict)]


def _attribute_source_field_hints(attr: dict[str, Any]) -> list[dict[str, str]]:
    hints: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in _source_ref_records(attr.get("source_field_refs") or attr.get("source_field")):
        table_name = str(item.get("table_name") or item.get("table") or item.get("source_table") or "").strip()
        field_name = str(item.get("field_name") or item.get("source_field") or item.get("column_name") or item.get("name") or "").strip()
        if not field_name:
            continue
        identity = (table_name.casefold(), field_name.casefold())
        if identity in seen:
            continue
        seen.add(identity)
        hints.append({"table_name": table_name, "field_name": field_name})
    return hints


def _entity_source_table_hints(entity: dict[str, Any]) -> list[str]:
    candidates: list[Any] = []
    for key in ("source_table", "source_tables"):
        value = entity.get(key)
        candidates.extend(value if isinstance(value, list) else [value])
    identity_rule = entity.get("identity_rule") if isinstance(entity.get("identity_rule"), dict) else {}
    candidates.append(identity_rule.get("primary_source_table"))
    for attr in _attributes(entity):
        candidates.extend(item.get("table_name") for item in _attribute_source_field_hints(attr))
    result: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = (
                candidate.get("table_name")
                or candidate.get("table")
                or candidate.get("name")
                or candidate.get("source_table")
            )
        table_name = str(candidate or "").strip()
        if not table_name or table_name.casefold() in seen:
            continue
        seen.add(table_name.casefold())
        result.append(table_name)
    return result


def _contract(attr: dict[str, Any]) -> dict[str, Any]:
    return normalize_attribute_contract(
        attr.get("data_type") or attr.get("type") or "string",
        attr.get("constraint_spec") or {},
        attr.get("generation_spec") or {},
        required=bool(attr.get("required")),
    )


def _normalize_fanout_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """归一化关系延伸分布声明（uniform / poisson / fixed）。"""
    distribution = str(spec.get("distribution") or "uniform").strip().lower()
    if distribution not in {"uniform", "poisson", "fixed"}:
        raise ValueError(
            f"fanout.distribution 只支持 uniform/poisson/fixed，收到 {distribution}"
        )
    normalized: dict[str, Any] = {"distribution": distribution}
    if distribution == "fixed":
        raw_n = spec.get("n", spec.get("count"))
        try:
            value = int(raw_n)
        except (TypeError, ValueError) as exc:
            raise ValueError("fanout.distribution=fixed 需要整数 n") from exc
        if value < 0:
            raise ValueError("fanout 的 n 不能为负")
        normalized["n"] = value
        return normalized
    if distribution == "poisson":
        try:
            mean = float(spec.get("mean", 1.0))
        except (TypeError, ValueError) as exc:
            raise ValueError("fanout.distribution=poisson 需要数值 mean") from exc
        if mean < 0:
            raise ValueError("fanout 的 mean 不能为负")
        normalized["mean"] = mean
        normalized["min"] = max(0, int(spec.get("min") or 0))
        return normalized
    raw_min = spec.get("min")
    raw_max = spec.get("max")
    minimum = 0 if raw_min is None else int(raw_min)
    maximum = max(minimum, 5) if raw_max is None else int(raw_max)
    if minimum < 0 or maximum < 0:
        raise ValueError("fanout 的 min/max 不能为负")
    if minimum > maximum:
        minimum, maximum = maximum, minimum
    normalized["min"] = minimum
    normalized["max"] = maximum
    return normalized


def _fanout_mean(spec: dict[str, Any]) -> float:
    distribution = str(spec.get("distribution") or "uniform")
    if distribution == "fixed":
        return float(spec.get("n") or 0)
    if distribution == "poisson":
        return max(float(spec.get("min") or 0), float(spec.get("mean") or 0.0))
    return (float(spec.get("min") or 0) + float(spec.get("max") or 0)) / 2.0


def _poisson_sample(rng: random.Random, mean: float) -> int:
    """Knuth 算法；mean 较大时切换正态近似，避免长循环。"""
    if mean <= 0:
        return 0
    if mean > 30:
        return max(0, int(round(rng.gauss(mean, math.sqrt(mean)))))
    threshold = math.exp(-mean)
    count = 0
    product = 1.0
    while True:
        count += 1
        product *= rng.random()
        if product <= threshold:
            return count - 1


def _sample_fanout(rng: random.Random, spec: dict[str, Any]) -> int:
    distribution = str(spec.get("distribution") or "uniform")
    if distribution == "fixed":
        return int(spec.get("n") or 0)
    if distribution == "poisson":
        return max(
            int(spec.get("min") or 0),
            _poisson_sample(rng, float(spec.get("mean") or 0.0)),
        )
    minimum = int(spec.get("min") or 0)
    maximum = int(spec.get("max") or minimum)
    if maximum < minimum:
        minimum, maximum = maximum, minimum
    return rng.randint(minimum, maximum)


def normalize_generation_plan(
    snapshot: dict[str, Any],
    plan: dict[str, Any] | None,
) -> dict[str, Any]:
    """归一化生成计划：主对象（roots）+ 关系延伸（fanout）。

    规模只由主对象决定；非主对象沿本体关系图 fan-out 延伸行数，
    因此不存在「手工给每张表指定行数导致关系断点」的问题。
    """
    source = plan if isinstance(plan, dict) else {}
    mode = str(source.get("mode") or "business_sample").strip()
    if mode not in _VALID_MODES:
        raise ValueError("mode 只能是 business_sample、boundary_test 或 mixed")

    by_key: dict[str, dict[str, Any]] = {}
    for entity in _classes(snapshot):
        entity_key = _entity_key(entity)
        if not entity_key:
            raise ValueError("本体修订中存在缺少 entity_key 的对象")
        if entity_key in by_key:
            raise ValueError(f"本体修订中存在重复对象: {entity_key}")
        by_key[entity_key] = entity
        for attr in _attributes(entity):
            _contract(attr)

    raw_roots = source.get("roots")
    if not isinstance(raw_roots, list) or not raw_roots:
        raise ValueError("必须至少指定一个主对象（roots）：规模由主对象 + 关系延伸决定")
    roots: dict[str, int] = {}
    for item in raw_roots:
        if not isinstance(item, dict):
            raise ValueError("roots 的每一项必须是 {entity_key, count} 对象")
        entity_key = str(item.get("entity_key") or "").strip()
        if entity_key not in by_key:
            raise ValueError(f"roots 包含未知对象: {entity_key or '<empty>'}")
        raw_count = item.get("count")
        if isinstance(raw_count, bool):
            raise ValueError(f"主对象 {entity_key} 的行数必须是整数")
        try:
            count = int(raw_count)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"主对象 {entity_key} 的行数必须是整数") from exc
        if count < 0 or count > DEFAULT_MAX_ROWS_PER_ENTITY:
            raise ValueError(
                f"主对象 {entity_key} 的行数必须在 0 到 {DEFAULT_MAX_ROWS_PER_ENTITY} 之间"
            )
        roots[entity_key] = count

    # 生成范围：可以只造一部分对象（如某个业务域、某几条主链路），
    # 未纳入范围的对象既不生成、也不参与「必须可达」的校验。
    raw_scope = source.get("scope")
    scope_entity_keys: set[str] | None = None
    if isinstance(raw_scope, dict) and raw_scope.get("entity_keys"):
        candidate_keys = raw_scope.get("entity_keys")
        if not isinstance(candidate_keys, list):
            raise ValueError("scope.entity_keys 必须是对象标识数组")
        scope_entity_keys = set()
        for item in candidate_keys:
            text = str(item or "").strip()
            if text not in by_key:
                raise ValueError(f"scope 包含未知对象: {text or '<empty>'}")
            scope_entity_keys.add(text)
        out_of_scope = sorted(key for key in roots if key not in scope_entity_keys)
        if out_of_scope:
            raise ValueError(
                "主对象不在生成范围内：" + "、".join(out_of_scope)
                + "。请把它们加入 scope.entity_keys，或移除对应锚点。"
            )

    fanout: dict[str, dict[str, Any]] = {}
    raw_fanout = source.get("fanout")
    if isinstance(raw_fanout, dict):
        for key, spec in raw_fanout.items():
            if isinstance(spec, dict):
                fanout[str(key)] = _normalize_fanout_spec(spec)
    raw_default = source.get("default_fanout")
    default_fanout = _normalize_fanout_spec(
        raw_default if isinstance(raw_default, dict) else dict(DEFAULT_FANOUT)
    )
    orphan_policy = str(source.get("orphan_policy") or "require_root").strip()
    if orphan_policy not in _ORPHAN_POLICIES:
        raise ValueError(f"orphan_policy 只支持 {sorted(_ORPHAN_POLICIES)}")

    # 值来源优先级：显式 attribute_plans > 种子行抽列 > 内置语义池。
    # 种子行只提供「这个属性可能取什么值」，不参与行结构，因此不可能破坏闭环。
    attribute_plans = _attribute_plan_overrides(source)
    seed_overrides, seed_issues = _seed_row_overrides(
        snapshot, source.get("seed_rows"), explicit_plans=attribute_plans
    )
    for plan_key, override in seed_overrides.items():
        attribute_plans.setdefault(plan_key, override)

    dictionaries = _normalize_dictionaries(
        source.get("dictionaries"),
        by_key=by_key,
        attribute_plans=attribute_plans,
    )

    return {
        "contract_version": GENERATOR_CONTRACT_VERSION,
        "mode": mode,
        "seed": int(source.get("seed") or 0),
        "roots": roots,
        "fanout": fanout,
        "default_fanout": default_fanout,
        "orphan_policy": orphan_policy,
        "scope_entity_keys": sorted(scope_entity_keys) if scope_entity_keys else None,
        "attribute_plans": attribute_plans,
        "dictionaries": dictionaries,
        # 种子行如实回报：生效了哪些属性、哪些值被丢弃或忽略及原因。
        "seed_summary": {
            "applied": [
                {"entity_key": entity_key, "attribute_key": attribute_key,
                 "value_count": len(override.get("candidate_values") or [])}
                for (entity_key, attribute_key), override in sorted(seed_overrides.items())
            ],
            "issues": seed_issues,
        },
    }


def _should_generate_null(
    *,
    required: bool,
    constraints: dict[str, Any],
    generation: dict[str, Any],
    index: int,
    boundary: bool,
    rng: random.Random,
) -> bool:
    if required or constraints.get("null_policy", {}).get("allowed") is False:
        return False
    if "null_rate" in generation:
        return rng.random() < float(generation.get("null_rate") or 0)
    return boundary and index % 4 == 3


def _candidate_values(generation: dict[str, Any]) -> list[Any]:
    for key in ("candidate_values", "value_pool", "values", "value_examples", "examples"):
        values = generation.get(key)
        if isinstance(values, list) and values:
            return list(values)
    return []


def _identity_attribute_keys(entity: dict[str, Any]) -> set[str]:
    """该对象的「身份属性」：主键字段与 ``id``。

    身份属性必须逐行唯一，否则造出来的数据无法区分行——真实本体里
    ``constraint_spec`` 往往是空的（``{}``），所以不能只看 ``unique`` 约束。
    """
    keys: set[str] = set()
    fields: list[str] = []
    for source in (
        entity.get("primary_key_fields"),
        (entity.get("identity_rule") or {}).get("source_key_fields"),
        (entity.get("primary_key") or {}).get("source_key_fields"),
    ):
        if isinstance(source, list):
            fields.extend(str(item) for item in source)
    attributes = _attributes(entity)
    if "id" in {_attribute_key(attr) for attr in attributes}:
        keys.add("id")
    for field in fields:
        name = str(field or "").strip()
        if not name:
            continue
        keys.add(name)
        for attr in attributes:
            if str(attr.get("source_field") or "").strip() == name:
                keys.add(_attribute_key(attr))
    return keys


def _identity_code(entity: dict[str, Any], index: int, maximum: int | None = None) -> str:
    """身份编码：``<对象缩写><序号>``，如 ``MC00001``。

    业务系统的主键都是这种「常量前缀 + 递增序号」形态；这里不取语义池，
    因为语义池是按语义给的有限候选，多行必然重复。
    """
    parts = [part for part in re.split(r"[^0-9A-Za-z]+", _entity_key(entity)) if part]
    prefix = "".join(part[0] for part in parts)[:4].upper() or "ID"
    digits = f"{index + 1:05d}"
    if maximum is not None:
        room = max(1, int(maximum) - len(digits))
        prefix = prefix[:room]
    return f"{prefix}{digits}"


def _string_value(
    key: str,
    constraints: dict[str, Any],
    generation: dict[str, Any],
    index: int,
    rng: random.Random,
    boundary: bool,
    *,
    attr: dict[str, Any] | None = None,
    entity: dict[str, Any] | None = None,
) -> str | None:
    enum_values = constraints.get("enum") or []
    attr = attr or {"attr_key": key}
    entity = entity or {"entity_key": "Entity"}
    candidates = _valid_candidates(attr, "varchar", constraints, generation)
    strategy = str(generation.get("strategy") or "").strip().lower()
    if enum_values:
        return str(enum_values[index % len(enum_values)] if boundary else rng.choice(enum_values))
    if candidates:
        return str(candidates[index % len(candidates)] if boundary else rng.choice(candidates))
    if strategy == "template_sequence":
        template = str(generation.get("template") or f"{key}-{{sequence}}")
        try:
            value = template.format(sequence=index)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"属性 {key} 的序列模板无效") from exc
    elif (
        (
            _attribute_key(attr) in _identity_attribute_keys(entity)
            # 声明了唯一约束的属性同样属于「结构依据」：平台必须给出稳定唯一的编码，
            # 否则多行无法区分（2026-10-14 删除语义池后，这条是唯一还能产码的依据）。
            or bool((
                _contract(attr)["constraint_spec"].get("cardinality") or {}
            ).get("unique"))
        )
        and not (constraints.get("format") or {}).get("pattern")
    ):
        # 身份属性优先给稳定唯一编码；声明了正则契约时交给下面的正则分支处理。
        value = _identity_code(
            entity,
            index,
            maximum=(constraints.get("physical") or {}).get("max_length"),
        )
    else:
        # 2026-10-14：枚举 / 候选值 / 序列模板 / 身份依据都没有时**不编造**。
        # 旧行为是落到内置语义池与组合式素材（姓名、企业名、地名、状态池…），
        # 生成出来的值与本体语义无关，用户判定为"没有意义的数据"。
        # 唯一例外是**本体显式声明的正则格式**（那是依据）：能按 `前缀+定长序号`
        # 形状确定生成时照写；其余一律留空，由覆盖统计报成 missing_evidence。
        declared_pattern = (constraints.get("format") or {}).get("pattern")
        if declared_pattern:
            patterned_value = _regex_sequence_value(str(declared_pattern), index)
            if patterned_value is not None and re.fullmatch(str(declared_pattern), patterned_value):
                return patterned_value
        return None

    physical = constraints.get("physical") or {}
    minimum = physical.get("min_length")
    maximum = physical.get("max_length")
    if minimum is not None and len(value) < int(minimum):
        value += "x" * (int(minimum) - len(value))
    if maximum is not None and len(value) > int(maximum):
        value = value[: int(maximum)]
    pattern = (constraints.get("format") or {}).get("pattern")
    if pattern and re.fullmatch(str(pattern), value) is None:
        patterned_value = _regex_sequence_value(str(pattern), index)
        if patterned_value is not None:
            value = patterned_value
        if re.fullmatch(str(pattern), value) is None:
            raise ValueError(f"属性 {key} 的生成策略无法满足正则格式，请配置匹配的序列模板或候选值")
    return value


def _integer_bounds(bounds: dict[str, Any]) -> tuple[int, int]:
    minimum = int(bounds.get("min") if bounds.get("min") is not None else 0)
    maximum = int(bounds.get("max") if bounds.get("max") is not None else minimum + 100)
    if bounds.get("min") is not None and not bounds.get("min_inclusive", True):
        minimum += 1
    if bounds.get("max") is not None and not bounds.get("max_inclusive", True):
        maximum -= 1
    if minimum > maximum:
        raise ValueError("整数范围在应用开闭区间后没有合法值")
    return minimum, maximum


def _float_bounds(bounds: dict[str, Any]) -> tuple[float, float]:
    minimum = float(bounds.get("min") if bounds.get("min") is not None else 0.0)
    maximum = float(bounds.get("max") if bounds.get("max") is not None else minimum + 100.0)
    if bounds.get("min") is not None and not bounds.get("min_inclusive", True):
        minimum = math.nextafter(minimum, math.inf)
    if bounds.get("max") is not None and not bounds.get("max_inclusive", True):
        maximum = math.nextafter(maximum, -math.inf)
    if minimum > maximum:
        raise ValueError("数值范围在应用开闭区间后没有合法值")
    return minimum, maximum


def _sample_distribution(
    rng: random.Random,
    spec: dict[str, Any],
    minimum: float,
    maximum: float,
) -> float:
    """按声明的分布形态抽样，并截断到约束区间内。

    业务数值很少是均匀分布：金额多为长尾（少数大额），数量常呈指数/泊松形态。
    长尾分布**必须截断**，否则会越出约束区间。
    """
    kind = str(spec.get("kind") or spec.get("distribution") or "uniform").strip().lower()
    if kind not in _NUMERIC_DISTRIBUTIONS:
        raise ValueError(
            f"不支持的数值分布：{kind or '<empty>'}（可选 {sorted(_NUMERIC_DISTRIBUTIONS)}）"
        )
    if kind == "uniform":
        return minimum + rng.random() * (maximum - minimum)
    span = maximum - minimum
    if kind == "normal":
        center = float(spec.get("mean", minimum + span / 2))
        sigma = float(spec.get("stddev", span / 6)) or 1e-9
        value = rng.gauss(center, sigma)
    elif kind == "lognormal":
        median = float(spec.get("median", minimum + span / 4))
        sigma = float(spec.get("sigma", 1.0))
        value = rng.lognormvariate(math.log(max(median, 1e-9)), max(sigma, 1e-9))
    elif kind == "exponential":
        mean = float(spec.get("mean", minimum + span / 4))
        value = minimum + rng.expovariate(1.0 / max(mean, 1e-9))
    else:  # pareto：幂律，少数样本占据大部分量级
        alpha = float(spec.get("alpha", 1.5))
        scale = float(spec.get("scale", max(minimum, 1e-9)))
        value = scale * rng.paretovariate(max(alpha, 1.01))
    return min(max(value, minimum), maximum)


def _number_value(
    data_type: str,
    constraints: dict[str, Any],
    index: int,
    rng: random.Random,
    boundary: bool,
    *,
    semantic_kind: str = "generic",
    distribution: dict[str, Any] | None = None,
) -> int | float | None:
    bounds = dict(constraints.get("range") or {})
    # 2026-10-14：删除「按语义给默认区间」（年龄 18-80 / 金额 100-10000 / 数量 1-100 / 分数 0-100 …）。
    # 没有显式范围就没有取值依据 —— 留空并如实报 missing_evidence，而不是造一个"看起来像"的数。
    # 必须 min 与 max 都给：只给一端时另一端仍是平台编的。
    if bounds.get("min") is None or bounds.get("max") is None:
        return None
    if data_type in {"int", "bigint"}:
        minimum, maximum = _integer_bounds(bounds)
        if boundary:
            return minimum if index % 2 == 0 else maximum
        if distribution:
            sampled = _sample_distribution(
                rng, distribution, float(minimum), float(maximum)
            )
            return int(round(sampled))
        return rng.randint(minimum, maximum)
    minimum, maximum = _float_bounds(bounds)
    if boundary:
        return _quantize_within_bounds(
            minimum if index % 2 == 0 else maximum, semantic_kind, minimum, maximum
        )
    if distribution:
        return _quantize_within_bounds(
            _sample_distribution(rng, distribution, minimum, maximum),
            semantic_kind,
            minimum,
            maximum,
        )
    if minimum == maximum:
        return _quantize_within_bounds(minimum, semantic_kind, minimum, maximum)
    return _quantize_within_bounds(
        minimum + rng.random() * (maximum - minimum), semantic_kind, minimum, maximum
    )


def _parse_timestamp(value: Any, fallback: datetime) -> datetime:
    if value in (None, ""):
        return fallback
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed


def _temporal_value(
    data_type: str,
    constraints: dict[str, Any],
    index: int,
    rng: random.Random,
    boundary: bool,
) -> str | None:
    bounds = constraints.get("range") or {}
    # 2026-10-14：不再默认「近两年 / 当下」这类时间区间（那是平台编的时间依据）。
    # 只认显式声明，且 min 与 max 都要给；否则留空并计入 missing_evidence。
    if bounds.get("min") in (None, "") or bounds.get("max") in (None, ""):
        return None
    today = date.today()
    if data_type == "date":
        start = date.fromisoformat(
            str(bounds.get("min") or (today - timedelta(days=730)).isoformat())
        )
        end = date.fromisoformat(str(bounds.get("max") or today.isoformat()))
        if bounds.get("min") is not None and not bounds.get("min_inclusive", True):
            start += timedelta(days=1)
        if bounds.get("max") is not None and not bounds.get("max_inclusive", True):
            end -= timedelta(days=1)
        if start > end:
            raise ValueError("日期范围在应用开闭区间后没有合法值")
        span = (end - start).days
        offset = 0 if boundary and index % 2 == 0 else span if boundary else rng.randint(0, span)
        return (start + timedelta(days=offset)).isoformat()

    now = datetime.now(timezone.utc)
    start = _parse_timestamp(bounds.get("min"), now - timedelta(days=730))
    end = _parse_timestamp(bounds.get("max"), now)
    if (start.tzinfo is None) != (end.tzinfo is None):
        raise ValueError("timestamp 范围的时区语义必须一致")
    if bounds.get("min") is not None and not bounds.get("min_inclusive", True):
        start += timedelta(microseconds=1)
    if bounds.get("max") is not None and not bounds.get("max_inclusive", True):
        end -= timedelta(microseconds=1)
    if start > end:
        raise ValueError("timestamp 范围在应用开闭区间后没有合法值")
    span_microseconds = int((end - start).total_seconds() * 1_000_000)
    offset = 0 if boundary and index % 2 == 0 else span_microseconds if boundary else rng.randint(0, span_microseconds)
    return (start + timedelta(microseconds=offset)).isoformat()


def _non_reference_value(
    attr: dict[str, Any],
    index: int,
    rng: random.Random,
    boundary: bool,
    *,
    entity: dict[str, Any] | None = None,
) -> Any:
    key = _attribute_key(attr)
    contract = _contract(attr)
    data_type = contract["data_type"]
    constraints = contract["constraint_spec"]
    generation = contract["generation_spec"]
    semantic_kind = _semantic_kind(attr)
    if _should_generate_null(
        required=bool(attr.get("required")),
        constraints=constraints,
        generation=generation,
        index=index,
        boundary=boundary,
        rng=rng,
    ):
        return None
    enum_values = constraints.get("enum") or []
    if enum_values and data_type not in {"varchar", "text"}:
        return enum_values[index % len(enum_values)] if boundary else rng.choice(enum_values)
    candidates = _valid_candidates(attr, data_type, constraints, generation)
    if candidates:
        return candidates[index % len(candidates)] if boundary else rng.choice(candidates)
    if data_type in {"varchar", "text"}:
        return _string_value(
            key,
            constraints,
            generation,
            index,
            rng,
            boundary,
            attr=attr,
            entity=entity,
        )
    # decimal 是本体的合法数值类型（ontology_contracts._NUMERIC_TYPES），必须与 double
    # 同路径生成：2026-09-21 之前这里漏了 decimal，生成器直接抛「不支持的本体属性类型」，
    # 会话里只能把本体属性 decimal→float 才能造数——那是改本体事实去迁就生成器，属于
    # 错误边界的兜底（发布修订与工作稿会因此不一致）。
    if data_type in {"int", "bigint", "double", "decimal"}:
        raw_distribution = generation.get("distribution")
        return _number_value(
            data_type,
            constraints,
            index,
            rng,
            boundary,
            semantic_kind=semantic_kind,
            distribution=(
                raw_distribution if isinstance(raw_distribution, dict) else None
            ),
        )
    if data_type == "boolean":
        # 2026-10-14：不再默认 50% 真假（那是平台编的取值依据）。必须由计划显式给 true_rate。
        if "true_rate" not in generation:
            return None
        true_rate = float(generation.get("true_rate"))
        if not 0 <= true_rate <= 1:
            raise ValueError(f"属性 {key} 的 true_rate 必须在 0 到 1 之间")
        return bool(index % 2) if boundary else rng.random() < true_rate
    if data_type in {"date", "timestamp"}:
        return _temporal_value(data_type, constraints, index, rng, boundary)
    raise ValueError(f"不支持的本体属性类型: {data_type}")


def _is_reference(attr: dict[str, Any]) -> bool:
    generation = attr.get("generation_spec") or {}
    return str(generation.get("strategy") or "").strip().lower() == "reference"


def _effective_attributes(
    entity: dict[str, Any],
    attribute_plans: dict[tuple[str, str], dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    entity_key = _entity_key(entity)
    return [
        _apply_attribute_plan(
            attr,
            entity_key=entity_key,
            overrides=attribute_plans or {},
        )
        for attr in _attributes(entity)
    ]


def _entity_column_defs(
    entity: dict[str, Any],
    effective_attrs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    entity_key = _entity_key(entity)
    return [
        {
            "name": _attribute_key(attr),
            "data_type": attr.get("data_type") or attr.get("type") or "string",
            "display_name": attr.get("name_zh") or _attribute_key(attr),
            "semantic_name": attr.get("name_zh") or _attribute_key(attr),
            "semantic_description": attr.get("description")
            or f"{entity_key} 的 {attr.get('name_zh') or _attribute_key(attr)}",
            "source_field_hints": _attribute_source_field_hints(attr),
        }
        for attr in effective_attrs
    ]


def _entity_semantic_sources(effective_attrs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "attribute": _attribute_key(attr),
            "semantic_type": _semantic_kind(attr),
            "source": _generation_source(attr),
        }
        for attr in effective_attrs
    ]


def _reference_value(
    attr: dict[str, Any],
    *,
    rng: random.Random,
    key_pools: dict[tuple[str, str], list[Any]],
    fixed_references: dict[str, Any] | None,
    target: tuple[str, str] | None = None,
) -> Any:
    """reference 属性取值：优先固定值（fan-out 的父键），否则从父键池随机取。

    fan-out 场景下父键是确定的，因此子行外键与父行构成真实因果；
    只有「主对象引用了更上游对象」（如码表）时才走值池随机分配。

    ``target`` 由关系图显式给出（关系级外键的属性上未必声明 reference 策略）。
    """
    key = _attribute_key(attr)
    if fixed_references and key in fixed_references:
        return fixed_references[key]
    if target is None:
        generation = attr.get("generation_spec") or {}
        target = (
            str(generation.get("target_entity") or "").strip(),
            str(generation.get("target_attribute") or "id").strip(),
        )
    pool = key_pools.get(target) or []
    if not pool:
        return None
    return pool[rng.randrange(len(pool))]


def _generate_entity_row(
    entity: dict[str, Any],
    effective_attrs: list[dict[str, Any]],
    index: int,
    label: str,
    *,
    seed: int,
    rng: random.Random,
    unique_values: dict[str, set[Any]],
    key_pools: dict[tuple[str, str], list[Any]],
    reference_targets: dict[str, tuple[str, str]] | None = None,
    unique_offset_base: int = 1,
    fixed_references: dict[str, Any] | None = None,
    dictionaries: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成单行。引用属性在生成时即取值，接线不再是事后随机。

    ``reference_targets`` 覆盖属性级 reference 与关系级外键两种来源，
    保证「关系只有物化规则、外键属性未声明 reference 策略」时同样接线。

    ``dictionaries`` 承载「同行整组一致」的取值字典（型号名↔车身↔动力、物料名↔单位）：
    同一字典的多个属性在**本行**共用同一个字典行，跨行仍各自随机。
    """
    entity_key = _entity_key(entity)
    targets = reference_targets or {}
    identity_keys = _identity_attribute_keys(entity)
    row: dict[str, Any] = {"_generation_label": label, "_seed": seed}
    # 2026-10-14：删除「同行语义值」联动（省份跟随城市、地址跟随城市…）——那是
    # 平台按内置素材编出来的行内一致性；值现在只能来自有依据的来源，不再需要它。
    # 派生属性（如 金额 = 数量 × 单价）延后到同行其他属性生成后再求解。
    derived_pending: list[tuple[dict[str, Any], ast.Expression, list[str]]] = []
    unique_keys: set[str] = set()
    for attr in effective_attrs:
        key = _attribute_key(attr)
        if key in identity_keys or bool(
            _contract(attr)["constraint_spec"].get("cardinality", {}).get("unique")
        ):
            unique_keys.add(key)
    dictionary_choices = _select_dictionary_choices(
        effective_attrs,
        dictionaries or {},
        entity_key=entity_key,
        index=index,
        rng=rng,
        boundary=label == "boundary",
        unique_keys=unique_keys,
        unique_values=unique_values,
    )
    for attr in effective_attrs:
        key = _attribute_key(attr)
        generation_spec = attr.get("generation_spec") or {}
        if str(generation_spec.get("strategy") or "").strip().lower() == "derived":
            tree, references = _compile_derived_expression(
                generation_spec.get("expression")
            )
            derived_pending.append((attr, tree, references))
            continue
        target = targets.get(key)
        if target is not None or _is_reference(attr):
            row[key] = _reference_value(
                attr,
                rng=rng,
                key_pools=key_pools,
                fixed_references=fixed_references,
                target=target,
            )
            continue
        contract = _contract(attr)
        unique = bool(contract["constraint_spec"].get("cardinality", {}).get("unique")) or (
            key in identity_keys
        )
        binding = _dictionary_binding(generation_spec)
        if binding is not None:
            # 字典绑定属性：取值来自「本行已选中的字典行」，与同字典的其他属性严格一致。
            try:
                value = _coerce_value(
                    _dictionary_value(
                        dictionaries or {},
                        dictionary_key=binding[0],
                        column=binding[1],
                        choices=dictionary_choices,
                        entity_key=entity_key,
                        attribute_key=key,
                    ),
                    contract["data_type"],
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"属性 {entity_key}.{key} 的字典值无法转换为 {contract['data_type']}: {exc}"
                ) from exc
            value_issues = validate_attribute_value(
                value, contract["data_type"], contract["constraint_spec"]
            )
            if value_issues:
                raise ValueError(
                    f"属性 {entity_key}.{key} 的字典值不满足约束："
                    + "、".join(
                        str(issue.get("message") or issue.get("code") or "未知问题")
                        for issue in value_issues
                    )
                )
            if unique and value is not None:
                unique_values.setdefault(key, set()).add(value)
            row[key] = value
            continue
        value = None
        for attempt in range(100):
            value = _non_reference_value(
                attr,
                index + attempt * max(1, unique_offset_base),
                rng,
                label == "boundary",
                entity=entity,
            )
            if not unique or value is None or value not in unique_values.setdefault(key, set()):
                break
        else:
            # 用户 2026-09-30（真机证据 conv_1b8b6ad70656）：原来只说"无法生成足够的唯一值"，
            # 模型不知道该改什么。改成**可执行**：说明冲突原因与三种可选做法。
            raise ValueError(
                f"属性 {entity_key}.{key} 无法生成足够的唯一值：该属性被要求唯一，"
                f"但按当前取值域/约束算不出这么多互不重复的值（已生成 {len(unique_values.get(key, set()))} 个）。"
                "可选做法：①给该属性提供更大的候选值池或更长的序列模板；"
                "②调小该对象的行数；③若业务上不需要唯一，取消该属性的唯一性要求。"
            )
        if unique and value is not None:
            unique_values.setdefault(key, set()).add(value)
        # 2026-10-14：`value is None` 是**有意**的"没有取值依据、留空"，不是生成失败。
        # 这里不能当成约束冲突抛错——否则一个没有依据的必填属性会让整次造数崩掉。
        # 缺依据由 semantic_summary.missing_evidence_attributes 点名，必填留空由
        # validate_generated_tables 如实报成 required 问题（都不伪造值）。
        if value is not None:
            value_issues = validate_attribute_value(
                value,
                contract["data_type"],
                contract["constraint_spec"],
            )
            if value_issues:
                raise ValueError(
                    f"属性 {entity_key}.{key} 生成值不满足约束："
                    + "、".join(
                        str(issue.get("message") or issue.get("code") or "未知问题")
                        for issue in value_issues
                    )
                )
        row[key] = value

    # 派生属性：按「依赖已就绪」顺序迭代求解，保证属性间算术关系成立
    # （金额 = 数量 × 单价、合计 = 金额 + 税额 等），做不到时显式报错而不是编数。
    while derived_pending:
        progressed = False
        for item in list(derived_pending):
            attr, tree, references = item
            key = _attribute_key(attr)
            if not all(reference in row for reference in references):
                continue
            raw = _evaluate_derived(tree, references, row, key)
            contract = _contract(attr)
            value: Any = raw
            if raw is not None:
                try:
                    value = _coerce_value(raw, contract["data_type"])
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"属性 {entity_key}.{key} 的派生值无法转换为 {contract['data_type']}"
                    ) from exc
                if isinstance(value, float):
                    value = _quantize_number(value, _semantic_kind(attr))
            # 派生输入没有依据（上游属性留空 → `_evaluate_derived` 返回 None）时同样留空，
            # 不当作错误：缺依据会在 missing_evidence 清单里点名（2026-10-14）。
            if value is not None:
                derived_issues = validate_attribute_value(
                    value, contract["data_type"], contract["constraint_spec"]
                )
                if derived_issues:
                    raise ValueError(
                        f"属性 {entity_key}.{key} 的派生值不满足约束："
                        + "、".join(
                            str(issue.get("message") or issue.get("code") or "未知问题")
                            for issue in derived_issues
                        )
                    )
            row[key] = value
            derived_pending.remove(item)
            progressed = True
        if not progressed:
            stuck = "、".join(
                f"{entity_key}.{_attribute_key(attr)}" for attr, _, _ in derived_pending
            )
            raise ValueError(
                f"派生属性存在循环依赖或引用了未知属性：{stuck}"
            )

    return row


def _normalize_cardinality(value: Any) -> str:
    """样例造数用的基数口径：归一后仍无值时才按 many_to_one 定向。

    归一映射统一走 ``services.ontology_cardinality``（与写入契约、仓储落库同一份
    别名表），避免造数侧再维护第二套写法。造数必须有方向，所以这里保留
    ``many_to_one`` 兜底；**写入契约不使用该兜底**——"未声明"在落库时应保持
    NULL，否则无法区分"没声明"与"声明为多对一"。
    """

    from services.ontology_cardinality import normalize_cardinality

    return normalize_cardinality(value) or "many_to_one"


_JOIN_EQ_PART = re.compile(
    r"^\s*([^\s=.]+)\.([^\s=.]+)\s*=\s*([^\s=.]+)\.([^\s=.]+)\s*$"
)


def _join_condition_parts(rule: dict[str, Any]) -> dict[str, str]:
    """解析 ``relationship_rule.join_condition`` 的物理连接字段。

    join_condition 有两种历史形状：字符串（``t1.f1 = t2.f2``，可能 AND 拼接多条）
    与列表（``[{"from_field": ...}]``）。样例数据接线只需要一个外键字段，取第一条
    子句即可；复合键由 identity_expression 承载，接线按单字段引用处理。
    """
    value = rule.get("join_condition") if isinstance(rule, dict) else None
    rows: list[dict[str, Any]] = []
    if isinstance(value, list):
        rows = [item for item in value if isinstance(item, dict)]
    elif isinstance(value, str) and value.strip():
        for part in re.split(r"\s+AND\s+", value, flags=re.IGNORECASE):
            match = _JOIN_EQ_PART.match(part.strip())
            if match:
                rows.append({
                    "from_table": match.group(1),
                    "from_field": match.group(2),
                    "to_table": match.group(3),
                    "to_field": match.group(4),
                })
    for row in rows:
        from_table = str(row.get("from_table") or row.get("left_table") or row.get("source_table") or "").strip()
        from_field = str(row.get("from_field") or row.get("left_field") or row.get("source_field") or "").strip()
        to_table = str(row.get("to_table") or row.get("right_table") or row.get("target_table") or "").strip()
        to_field = str(row.get("to_field") or row.get("right_field") or row.get("target_field") or "").strip()
        if from_field and to_field:
            return {
                "from_table": from_table,
                "from_field": from_field,
                "to_table": to_table,
                "to_field": to_field,
            }
    return {"from_table": "", "from_field": "", "to_table": "", "to_field": ""}


def _attr_key_for_source_field(
    entity: dict[str, Any],
    field_name: str,
    *,
    datasource_id: int | None = None,
    table_name: str = "",
) -> str:
    """物理字段名 -> 本体属性 attr_key（按来源声明匹配）。

    **必须与 ``technical_naming.identity_key`` 同口径**（2026-09-17 修复）：旧实现用
    ``casefold()`` 比较，``CustomerID`` 归一成 ``customerid``、而 ``_column``/库里的键是
    ``customer_id``，于是「这个对象是否已经承载该键」在驼峰/下划线混用时**漏判**——
    真机上正是这个漏判让同一个 join 键被重复建了第二个承载属性。

    给了 ``datasource_id``/``table_name`` 时**要求来源表一致**：否则别的对象/别的表的
    同名列会被误当成「已承载」（真机：会话对象上一条 ``CustomerID <- 客户表`` 的属性
    被当成会话自己的承载属性，掩盖了真实缺口）。只有完全查不到来源声明的纯语义属性
    才退化为「attr_key 与物理字段同形」。
    """

    from services.technical_naming import identity_key

    target = identity_key(field_name)
    if not target:
        return ""
    expected_table = identity_key(table_name)
    for attr in _attributes(entity):
        for hint in _attribute_source_field_hints(attr):
            if identity_key(hint.get("field_name")) != target:
                continue
            hint_table = identity_key(hint.get("table_name"))
            if expected_table and hint_table and hint_table != expected_table:
                continue
            return _attribute_key(attr)
    # 兜底：无 source_field_refs 的纯语义属性，attr_key 与物理字段同形。
    for attr in _attributes(entity):
        if _attribute_source_field_hints(attr):
            continue
        if identity_key(_attribute_key(attr)) == target:
            return _attribute_key(attr)
    return ""


def table_owner_index(entities: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """``{规范化表名: [entity_key, ...]}``：从对象声明的来源表建「表→对象」索引。

    对象声明的来源表 = ``identity_rule.primary_source_table``（+ ``datasource_id``）、
    以及 ``source_refs`` 里各条引用的表。宽表拆分/多表合并时同一张表会有多个对象，
    这时索引值是列表——调用方只在「唯一归属」时用它裁定，否则退回 side。
    """

    index: dict[str, list[str]] = {}
    for entity_key, entity in entities.items():
        if not entity_key:
            continue
        refs = entity.get("source_refs") if isinstance(entity.get("source_refs"), list) else []
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), dict) else {}
            for raw_table in (
                rule.get("primary_source_table"),
                ref.get("table_name"),
                ref.get("table"),
                ref.get("table_ref"),
            ):
                token = canonical_source_token(raw_table)
                if not token:
                    continue
                owners = index.setdefault(token, [])
                if entity_key not in owners:
                    owners.append(entity_key)
            for mapping in rule.get("source_key_mappings") or []:
                if not isinstance(mapping, dict):
                    continue
                token = canonical_source_token(mapping.get("table_name"))
                if token:
                    owners = index.setdefault(token, [])
                    if entity_key not in owners:
                        owners.append(entity_key)
    return index


def join_endpoint_tables(join: dict[str, Any], rule: dict[str, Any]) -> tuple[str, str]:
    """返回 ``(外键所在表, 被引用主键所在表)``，与 ``join_key_endpoints`` 同口径。

    表是物理事实：外键在 ``materialization_driver.table`` 上（join 文本写在哪一侧不影响）。
    三个消费方（生成接线 / 治理门禁 / 载入式补全）都用它取「这个字段属于哪张表」，
    不再各自按 join 左右位置推断。
    """

    driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), dict) else {}
    driver_table = str(driver.get("table") or "").strip()
    from_table = str(join.get("from_table") or "").strip()
    to_table = str(join.get("to_table") or "").strip()
    if not driver_table:
        return from_table, to_table
    driver_key = canonical_source_token(driver_table)
    if canonical_source_token(to_table) == driver_key and canonical_source_token(from_table) != driver_key:
        return to_table, from_table
    return (driver_table if canonical_source_token(from_table) == driver_key else from_table), (
        to_table if canonical_source_token(from_table) == driver_key else from_table
    )


def join_key_endpoints(
    source_key: str,
    target_key: str,
    join: dict[str, Any],
    rule: dict[str, Any],
    *,
    table_owner_by_table: dict[str, list[str]] | None = None,
) -> tuple[str, str, str, str]:
    """解析关系 join 键的持有方与被引用方：返回 (fk_entity, fk_field, pk_entity, pk_field)。

    **实体按 side、字段按表**（2026-09-17 真机修复）：

    - ``materialization_driver.side`` 是「哪一端持有外键」的事实（``to`` = 目标对象持有），
      用它决定 fk/pk 的**实体**；
    - ``materialization_driver.table`` 是「外键在哪张表上」的物理事实。**字段必须取该表
      在 join 文本里的那一侧**，不能按 side 直接取 ``to_field``/``from_field``。

    旧实现用 side 同时挑了实体和字段，而 join 文本的左右顺序只是书写顺序（页面
    RelationModal 与 Agent 都习惯「驱动表在前」），于是「驱动表在前 + 两端字段不同名」
    时两个字段被互换。真机（项目 198 关系 customer_initiates_session）：
    ``af_customer_service_session.customer_id = table_4ca5e5c6.CustomerID`` 被解析成
    ``fk=(customer_service_session.CustomerID)``、``pk=(customer.customer_id)``——字段互换，
    导致在**客户对象**上建了承载会话外键的属性，并被自动映射成
    ``af_customer_service_session.customer_id -> customer.customer_id``。

    ``table_owner_by_table``（``{规范化表名: [entity_key, ...]}``）可选：给了就用它交叉
    校验 side 与驱动表归属，两者矛盾时以**表**为准（物理事实优先）。
    """

    driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), dict) else {}
    driver_table = str(driver.get("table") or "").strip()
    from_field = str(join.get("from_field") or "").strip()
    to_field = str(join.get("to_field") or "").strip()
    from_table = str(join.get("from_table") or "").strip()
    to_table = str(join.get("to_table") or "").strip()

    def _same_table(left: str, right: str) -> bool:
        if not left or not right:
            return False
        return canonical_source_token(left) == canonical_source_token(right)

    driver_is_from = _same_table(driver_table, from_table)
    driver_is_to = _same_table(driver_table, to_table)
    # 字段：外键字段属于驱动表所在的那一侧
    if driver_is_to and not driver_is_from:
        fk_field, pk_field = to_field, from_field
    else:
        # 驱动表在左侧、两侧同表（自连接/同表拆分）或没有驱动表：按左端为外键端
        fk_field, pk_field = from_field, to_field

    # 实体：默认按 side（外键持有方），有表归属时用表交叉校验
    side = str(driver.get("side") or "from").strip().lower()
    fk_entity = target_key if side == "to" else source_key
    pk_entity = source_key if side == "to" else target_key
    if driver_table and not (driver_is_from and driver_is_to) and table_owner_by_table:
        driver_token = canonical_source_token(driver_table)
        owners: list[str] = []
        for raw_table, raw_owners in table_owner_by_table.items():
            if canonical_source_token(raw_table) == driver_token:
                owners = list(raw_owners or [])
                break
        if source_key in owners and target_key not in owners:
            fk_entity, pk_entity = source_key, target_key
        elif target_key in owners and source_key not in owners:
            fk_entity, pk_entity = target_key, source_key
    return fk_entity, fk_field, pk_entity, pk_field


def _entity_primary_table(entity: Any) -> str:
    """对象声明的身份主表（无声明时取第一条来源表提示）。"""

    info = entity if isinstance(entity, Mapping) else {}
    refs = info.get("source_refs") if isinstance(info.get("source_refs"), list) else []
    for ref in refs:
        if not isinstance(ref, Mapping):
            continue
        rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), Mapping) else {}
        table = str(rule.get("primary_source_table") or ref.get("table_name") or "").strip()
        if table:
            return table
    hints = sorted(_entity_source_table_hints(entity))
    return hints[0] if hints else ""


def _clause_fk_sides(
    clause: Mapping[str, Any], driver_table: str
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """一条连接子句里的「持有物理值的一侧」与「被引用的一侧」。

    驱动行是唯一能提供物理值的上下文（data-sync `mapping_ir` 同口径），所以
    **驱动表所在的那一侧持有外键值**，另一侧是被引用的端点键。
    """

    left = {"table": str(clause.get("left_table") or "").strip(), "field": str(clause.get("left_field") or "").strip()}
    right = {"table": str(clause.get("right_table") or "").strip(), "field": str(clause.get("right_field") or "").strip()}
    driver_token = canonical_source_token(driver_table)
    if not driver_token:
        return None, None
    if canonical_source_token(left["table"]) == driver_token:
        return left, right
    if canonical_source_token(right["table"]) == driver_token:
        return right, left
    return None, None


def _relationship_join_plan_for_refs(
    *,
    rule: Mapping[str, Any],
    source_key: str,
    target_key: str,
    entities: Mapping[str, Any],
    driver_table: str,
) -> dict[str, Any] | None:
    """接线用的 join 计划：端点对象主表未知时返回 None（不猜）。"""

    from services.relationship_join_plan import build_join_plan

    source_table = _entity_primary_table(entities.get(source_key))
    target_table = _entity_primary_table(entities.get(target_key))
    if not source_table or not target_table:
        return None
    return build_join_plan(
        rule=rule,
        source_table=source_table,
        target_table=target_table,
        driver_table=driver_table,
    )


def _resolve_clause_owner(owners: list[str], preferred: str = "") -> str:
    """子句某一侧该由哪个对象承载：归属唯一用归属，不唯一时用 side 偏好兜底。"""

    unique = sorted({str(item).strip() for item in owners if str(item).strip()})
    if len(unique) == 1:
        return unique[0]
    if preferred and preferred in unique:
        return preferred
    return ""


def _relationship_side_endpoints(
    *,
    source_key: str,
    target_key: str,
    rule: Mapping[str, Any],
    clauses: list[Mapping[str, Any]],
    owner_by_token: Mapping[str, list[str]],
) -> tuple[str, str]:
    """旧的 side 口径端点（fk, pk），仅用于表归属不唯一时的兜底偏好。"""

    if not clauses:
        return source_key, target_key
    first = clauses[0]
    join = {
        "from_table": str(first.get("left_table") or ""),
        "from_field": str(first.get("left_field") or ""),
        "to_table": str(first.get("right_table") or ""),
        "to_field": str(first.get("right_field") or ""),
    }
    try:
        fk_key, _fk_field, pk_key, _pk_field = join_key_endpoints(
            source_key,
            target_key,
            join,
            rule,
            table_owner_by_table={
                token: list(keys) for token, keys in owner_by_token.items()
            },
        )
    except Exception:  # pragma: no cover - 兜底不应影响主流程
        return source_key, target_key
    return fk_key or source_key, pk_key or target_key


def _relationship_reference_specs(
    snapshot: dict[str, Any],
    entities: dict[str, dict[str, Any]],
    failures: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """从本体 relationships 推导本体级外键引用（源属性 -> 目标属性）。

    relationship_rule 存的是物理物化规则（join_condition + id_expression +
    materialization_driver.side），不是本体属性键。这里把它转回生成/校验所需的
    「外键持有方.外键属性 引用 主键方.主键属性」本体级引用。

    尊重关系校验的放宽口径：materialization_mode=semantic_only 或无规则的关系
    不参与样例数据引用接线，也不校验外键完整性。

    ``failures`` 非空时收集「本该能接线却接不上」的关系与原因——最典型的是关系
    有完整物化规则、但端点对象里没有承载 join 键的属性（端点键只存在于物理表），
    生成结果里就不会有这一列，引用也就无从校验。**这种情况必须如实暴露**，
    否则引用校验会因为「没有边」而整体跳过、反而报通过。
    """
    specs: dict[tuple[str, str], dict[str, Any]] = {}
    # 表 → 对象索引：持久化形状（source_refs.identity_rule）与快照形状（属性来源声明）都要认。
    owner_by_token: dict[str, list[str]] = {}
    for _table, _owners in table_owner_index(entities).items():
        owner_by_token.setdefault(canonical_source_token(_table), []).extend(_owners)
    for _key, _entity in entities.items():
        if not _key:
            continue
        for _hint in _entity_source_table_hints(_entity):
            token = canonical_source_token(_hint)
            if token and _key not in owner_by_token.setdefault(token, []):
                owner_by_token[token].append(_key)
    for relation in [item for item in snapshot.get("relationships") or [] if isinstance(item, dict)]:
        source_key = str(
            relation.get("source_entity_key") or relation.get("source_entity") or relation.get("from_class") or ""
        ).strip()
        target_key = str(
            relation.get("target_entity_key") or relation.get("target_entity") or relation.get("to_class") or ""
        ).strip()
        rule = relation.get("relationship_rule")
        mode = str(relation.get("materialization_mode") or "source_backed").strip().lower()

        def _note(reason: str, detail: str) -> None:
            if failures is None:
                return
            failures.append({
                "relationship_key": str(relation.get("relationship_key") or "").strip(),
                "from": source_key,
                "to": target_key,
                "reason": reason,
                "detail": detail,
            })

        if not source_key or not target_key:
            _note("endpoint_missing", "关系缺少来源或目标对象标识，无法判断接线方向。")
            continue
        if not isinstance(rule, dict) or not rule:
            # 无物化规则：按既有口径属于「仅语义」，是合法状态，不算接线失败。
            continue
        if mode == "semantic_only":
            continue
        if str(rule.get("materialization_type") or "").strip().lower() == "semantic_only":
            continue
        # 接线口径（2026-09-17 第五轮）：先按 `services/relationship_join_plan` 判定规则是否
        # 自洽，再**逐条连接子句**接线——桥表驱动的两跳关系会接成两条引用
        # （桥表对象 → 两个端点对象），端点对象之间不再需要"直接承载对端键"的属性。
        driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), dict) else {}
        plan = _relationship_join_plan_for_refs(
            rule=rule,
            source_key=source_key,
            target_key=target_key,
            entities=entities,
            driver_table=str(driver.get("table") or "").strip(),
        )
        if plan is None:
            _note("endpoint_missing", "关系两端的对象缺少身份主表，无法判断接线方向。")
            continue
        if not plan["ok"]:
            _note(
                str(plan["issues"][0].get("code") or "join_condition_unparsable"),
                "；".join(str(item.get("message") or "") for item in plan["issues"]),
            )
            continue
        hop_specs: list[tuple[str, str, str, str]] = []
        missing_notes: list[str] = []
        # 表归属不唯一（宽表拆分/多表合并）时，用旧的 side 口径做兜底偏好，
        # 保证既有单跳接线行为不变；归属唯一时一律以「拥有该表的对象」为准。
        side_preference = _relationship_side_endpoints(
            source_key=source_key,
            target_key=target_key,
            rule=rule,
            clauses=plan["clauses"],
            owner_by_token=owner_by_token,
        )
        for clause in plan["clauses"]:
            holder, referenced = _clause_fk_sides(clause, plan["driver_table"])
            if holder is None or referenced is None:
                continue
            holder_owners = owner_by_token.get(canonical_source_token(holder["table"]), [])
            ref_owners = owner_by_token.get(canonical_source_token(referenced["table"]), [])
            holder_key = _resolve_clause_owner(holder_owners, side_preference[0])
            ref_key = _resolve_clause_owner(ref_owners, side_preference[1])
            if not holder_key or not ref_key:
                missing_notes.append(
                    f"{holder['table']} → {referenced['table']}（"
                    + ("连接表未建模成对象" if not holder_owners else "对端表未建模成对象")
                    + "）"
                )
                continue
            holder_entity = entities.get(holder_key)
            ref_entity = entities.get(ref_key)
            if holder_entity is None or ref_entity is None:
                continue
            holder_attr = _attr_key_for_source_field(
                holder_entity, holder["field"], table_name=holder["table"]
            )
            ref_attr = _attr_key_for_source_field(
                ref_entity, referenced["field"], table_name=referenced["table"]
            )
            if not holder_attr or not ref_attr:
                missing_notes.append(f"{holder_key}.{holder['field']} 或 {ref_key}.{referenced['field']}")
                continue
            hop_specs.append((holder_key, holder_attr, ref_key, ref_attr))
        if not hop_specs:
            detail = (
                "这条关系的连接规则自洽，但样例数据没有落点："
                + "、".join(missing_notes)
                + "。样例数据只能写对象属性；请为对应对象补出存放该连接字段的属性"
                "（或把连接表建成对象），否则该关系造不出闭环引用。"
            )
            _note("join_key_attribute_missing", detail)
            continue
        for fk_entity_key, fk_attr, pk_entity_key, pk_attr in hop_specs:
            fk_entity = entities.get(fk_entity_key)
            fk_attr_def = next(
                (attr for attr in _attributes(fk_entity) if _attribute_key(attr) == fk_attr),
                {},
            )
            relationship_key = str(
                relation.get("relationship_key")
                or relation.get("predicate_en")
                or relation.get("edge_name")
                or ""
            ).strip() or f"{pk_entity_key}->{fk_entity_key}"
            specs.setdefault(
                (fk_entity_key, fk_attr),
                {
                    "relationship_key": relationship_key,
                    "source_entity": fk_entity_key,
                    "source_attribute": fk_attr,
                    "target_entity": pk_entity_key,
                    "target_attribute": pk_attr,
                    "cardinality": _normalize_cardinality(relation.get("cardinality")),
                    "attribute": fk_attr_def,
                },
            )
    return list(specs.values())


def _label_at(index: int, mode: str) -> str:
    if mode == "boundary_test":
        return "boundary"
    if mode == "mixed" and index % 2 == 1:
        return "boundary"
    return "business"


def build_relationship_graph(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """构建「父 → 子（外键持有方）」关系边，用于 fan-out 延伸。

    两个来源合并去重：
    1. **属性级 reference**（`generation_spec.strategy=reference`）——最直接的本体级引用；
    2. **关系级 relationship_rule**——方向由 `materialization_driver.side` 决定；
       `semantic_only` 关系不进入图（与关系校验放宽口径一致）。
    """
    entities = {_entity_key(entity): entity for entity in _classes(snapshot)}
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    # 关系级优先：它带真实 `relationship_key`，是 fanout 配置的锚点。
    for spec in _relationship_reference_specs(snapshot, entities):
        identity = (spec["target_entity"], spec["source_entity"], spec["source_attribute"])
        if identity in seen:
            continue
        seen.add(identity)
        edges.append({
            "relationship_key": spec["relationship_key"],
            "parent": spec["target_entity"],
            "child": spec["source_entity"],
            "parent_attribute": spec["target_attribute"],
            "child_attribute": spec["source_attribute"],
            "cardinality": spec["cardinality"],
            "attribute": spec.get("attribute") or {},
        })

    # 属性级 reference 补充：只补关系图没有覆盖到的引用（如纯码表引用），
    # 其 fanout 键为 `attr:<子对象>.<属性>`。
    for child_key, entity in entities.items():
        for attr in _attributes(entity):
            generation = attr.get("generation_spec") or {}
            if str(generation.get("strategy") or "").strip().lower() != "reference":
                continue
            parent_key = str(generation.get("target_entity") or "").strip()
            if not parent_key or parent_key not in entities:
                continue
            child_attribute = _attribute_key(attr)
            identity = (parent_key, child_key, child_attribute)
            if identity in seen:
                continue
            seen.add(identity)
            edges.append({
                "relationship_key": f"attr:{child_key}.{child_attribute}",
                "parent": parent_key,
                "child": child_key,
                "parent_attribute": str(generation.get("target_attribute") or "id").strip(),
                "child_attribute": child_attribute,
                "cardinality": _normalize_cardinality(generation.get("cardinality")),
                "attribute": attr,
            })
    return edges


def diagnose_relation_wiring(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """列出「声明了有数据源支撑、却接不上线」的关系及原因。

    这是只读诊断：不改生成结果，只把「为什么这份模型造不出关系闭环」如实报出来。
    最常见的两种：端点对象不存在；关系有完整物化规则，但 join 键在对象上没有承载
    属性（端点键只存在于物理表/来源结构），生成结果里不会有这一列。
    """
    entities = {_entity_key(entity): entity for entity in _classes(snapshot)}
    failures: list[dict[str, Any]] = []
    _relationship_reference_specs(snapshot, entities, failures)
    return failures


def _generation_layers(
    entities: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    roots: dict[str, int],
    orphan_policy: str,
) -> list[list[str]]:
    """按「父先行」拓扑分层，保证 fan-out 时父行键已就绪。"""
    parents_of: dict[str, set[str]] = {}
    children_of: dict[str, set[str]] = {}
    for edge in edges:
        parents_of.setdefault(edge["child"], set()).add(edge["parent"])
        children_of.setdefault(edge["parent"], set()).add(edge["child"])

    required: set[str] = {key for key in roots if key in entities}
    # 祖先闭包：主对象引用的上游对象（如码表）必须先存在。
    stack = list(required)
    while stack:
        node = stack.pop()
        for parent in parents_of.get(node, ()):
            if parent in entities and parent not in required:
                required.add(parent)
                stack.append(parent)
    # 后代闭包：主对象可 fan-out 覆盖的对象。
    stack = list(required)
    while stack:
        node = stack.pop()
        for child in children_of.get(node, ()):
            if child in entities and child not in required:
                required.add(child)
                stack.append(child)

    unreachable = sorted(set(entities) - required)
    if unreachable:
        if orphan_policy == "require_root":
            raise ValueError(
                "以下对象无法从主对象经关系延伸得到，也未指定为主对象："
                + "、".join(unreachable)
                + "。请把它们加入 roots，或补充它们与主对象之间的关系。"
            )
        raise ValueError("未覆盖对象: " + "、".join(unreachable))

    indegree = {key: len(parents_of.get(key, set()) & required) for key in required}
    layers: list[list[str]] = []
    current = sorted(key for key in required if indegree[key] == 0)
    while current:
        layers.append(current)
        following: list[str] = []
        for node in current:
            for child in children_of.get(node, ()):
                if child not in required:
                    continue
                indegree[child] -= 1
                if indegree[child] == 0:
                    following.append(child)
        current = sorted(following)
    if sum(len(layer) for layer in layers) != len(required):
        raise ValueError("本体关系图存在环，无法确定生成顺序；请先消除循环引用")
    return layers


def _fanout_spec_for(
    edge: dict[str, Any],
    fanout: dict[str, dict[str, Any]],
    default_fanout: dict[str, Any],
) -> dict[str, Any]:
    spec = fanout.get(edge["relationship_key"])
    if spec is not None:
        return spec
    if _normalize_cardinality(edge.get("cardinality")) == "one_to_one":
        # 一对一必须配对，否则必然产生断点。
        return {"distribution": "fixed", "n": 1}
    return default_fanout


def estimate_generation(
    snapshot: dict[str, Any],
    plan: dict[str, Any] | None,
) -> dict[str, Any]:
    """生成前的规模预估（按 fan-out 期望值），用于超限前置拒绝。"""
    normalized = normalize_generation_plan(snapshot, plan)
    entities_all = {_entity_key(entity): entity for entity in _classes(snapshot)}
    scope_keys = normalized.get("scope_entity_keys")
    entities = (
        {key: value for key, value in entities_all.items() if key in scope_keys}
        if scope_keys
        else entities_all
    )
    edges_all = build_relationship_graph(snapshot)
    # 只保留两端都在范围内的边：范围外对象不生成，其边不参与延伸，也不参与「必须可达」校验；
    # 因此「只被范围外对象引用」的对象在范围内入度为 0，必须自行锚定。
    edges = [
        edge
        for edge in edges_all
        if edge["parent"] in entities and edge["child"] in entities
    ]
    layers = _generation_layers(
        entities, edges, normalized["roots"], normalized["orphan_policy"]
    )
    incoming: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        incoming.setdefault(edge["child"], []).append(edge)

    expected: dict[str, int] = dict(normalized["roots"])
    for layer in layers:
        for entity_key in layer:
            if entity_key in normalized["roots"]:
                continue
            total = 0.0
            for edge in incoming.get(entity_key, []):
                parent_count = expected.get(edge["parent"], 0)
                spec = _fanout_spec_for(
                    edge, normalized["fanout"], normalized["default_fanout"]
                )
                total += parent_count * _fanout_mean(spec)
            expected[entity_key] = int(round(total))

    over_limit = {
        key: value for key, value in expected.items() if value > DEFAULT_MAX_ROWS_PER_ENTITY
    }
    if over_limit:
        raise ValueError(
            f"预估行数超过单对象上限 {DEFAULT_MAX_ROWS_PER_ENTITY}："
            + "、".join(f"{key}={value}" for key, value in sorted(over_limit.items()))
            + "。请收窄 roots 规模或 fanout 分布。"
        )
    total_estimate = sum(expected.values())
    if total_estimate > DEFAULT_MAX_ROWS_PER_RUN:
        raise ValueError(
            f"预估总行数 {total_estimate} 超过单次上限 {DEFAULT_MAX_ROWS_PER_RUN}。"
            "请收窄 roots 规模或 fanout 分布，或拆分多次生成。"
        )
    return {
        "normalized_plan": normalized,
        "layers": layers,
        "edges": edges,
        "expected_counts": expected,
        "total_estimate": total_estimate,
    }


# 业务制式的小数位：货币 2 位、比例 2 位、置信度 3 位、评分 1 位。
# 不做收敛会出现 3305.9443718483076 这类机器值，业务方一眼就能看出是假数据。
# 数量/次数/年龄/年限是整数量级的业务值，double/decimal 列也不该出现 46.2182。
_NUMERIC_PRECISION = {
    "amount": 2,
    "percentage": 2,
    "confidence": 3,
    "score": 1,
    "quantity": 0,
    "age": 0,
    "years": 0,
}

# 省 / 市联动表与城市候选池在文件顶部统一定义（避免重复定义互相覆盖）。

# 文本类模板池：整列同一句会让数据一眼看出是造的。
def _quantize_number(value: float, semantic_kind: str) -> float:
    """按业务制式收敛小数位，避免出现机器精度浮点值。"""
    digits = _NUMERIC_PRECISION.get(str(semantic_kind or "").strip().lower(), 4)
    return round(float(value), digits)


def _quantize_within_bounds(
    value: float,
    semantic_kind: str,
    minimum: float,
    maximum: float,
) -> float:
    """收敛小数位，但绝不允许收敛把值推到约束边界之外。

    ``round(9.999999999999998, 1) == 10.0`` 会越过开区间上限，因此越界时回退到
    未收敛的原始值（原始值必然在 bounds 内）。
    """
    quantized = _quantize_number(value, semantic_kind)
    if quantized < minimum or quantized > maximum:
        return float(value)
    return quantized


_DERIVED_REF_RE = re.compile(r"\{\s*([^{}]+?)\s*\}")
_DERIVED_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.USub,
    ast.UAdd,
)


def _compile_derived_expression(expression: str) -> tuple[ast.Expression, list[str]]:
    """编译派生表达式：``{属性} 算术 {属性}``，只允许四则运算与数值常量。

    用花括号占位引用同行属性，属性名不会直接进入 Python 语法；
    AST 走**白名单**校验（无属性访问、无函数调用、无下标），因此不存在注入面。
    返回 (已编译 AST, 按出现顺序去重的属性名列表)。
    """
    text = str(expression or "").strip()
    if not text:
        raise ValueError("派生表达式不能为空")
    references: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        if name not in references:
            references.append(name)
        return f"v{references.index(name)}"

    substituted = _DERIVED_REF_RE.sub(_replace, text)
    if not references:
        raise ValueError(f"派生表达式必须引用至少一个同行属性：{text}")
    try:
        tree = ast.parse(substituted, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"派生表达式语法错误：{text}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, _DERIVED_ALLOWED_NODES):
            raise ValueError(
                f"派生表达式只允许算术运算与属性引用，不支持 {type(node).__name__}：{text}"
            )
    return tree, references


def _evaluate_derived(
    tree: ast.Expression,
    references: list[str],
    row: dict[str, Any],
    attribute_key: str,
) -> Any:
    """在同行已生成值上求值；除零返回空值（业务上常见，不当作错误）。"""
    values: list[float] = []
    for name in references:
        if name not in row:
            raise ValueError(
                f"派生属性 {attribute_key} 引用了尚未生成的属性：{name}"
            )
        raw = row.get(name)
        if raw is None:
            return None
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            try:
                raw = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"派生属性 {attribute_key} 引用的 {name} 不是数值"
                ) from exc
        values.append(raw)

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError(f"派生表达式只允许数值常量：{attribute_key}")
            return node.value
        if isinstance(node, ast.Name):
            return values[int(node.id[1:])]
        if isinstance(node, ast.UnaryOp):
            operand = _eval(node.operand)
            return -operand if isinstance(node.op, ast.USub) else +operand
        if isinstance(node, ast.BinOp):
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Pow):
                return left ** right
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                return None
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.FloorDiv):
                return left // right
            if isinstance(node.op, ast.Mod):
                return left % right
        raise ValueError(f"派生表达式包含不支持的运算：{attribute_key}")

    return _eval(tree)


def _walk_entities(
    start: str,
    adjacency: dict[str, set[str]],
    entities: dict[str, dict[str, Any]],
) -> set[str]:
    """沿邻接表从 start 可达的对象集合（不含 start）。"""
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        for following in adjacency.get(node, ()):
            if following in entities and following not in seen:
                seen.add(following)
                stack.append(following)
    return seen


def _entity_is_core(entity: dict[str, Any]) -> bool:
    """对象是否被本体标记为核心业务对象（兼容历史命名）。"""
    for key in ("is_core", "core", "is_core_entity"):
        if entity.get(key) is True:
            return True
    entity_type = str(entity.get("entity_type") or "").strip().lower()
    return entity_type in {"core", "core_business_entity", "business_entity"}


def summarize_semantic_coverage(
    snapshot: dict[str, Any],
    *,
    scope_entity_keys: list[str] | None = None,
    max_samples: int = 20,
) -> dict[str, Any]:
    """只读统计每个属性的取值依据够不够，给"该不该生成 / 还要补什么"当判据。

    2026-10-14（用户拍板）：平台不再自己编值，所以这里不再有"快速模式/语义增强模式"
    的说法，只回报三件事：① 有显式依据的属性（本体枚举/范围、计划的候选值/模板/字典/
    派生/分布）；② 有来源真实样例的属性；③ **缺依据的属性**（生成时留空）。
    缺依据清单就是给 AI/用户的行动清单——补取值口径、给字典、给种子行或走脚本造数。
    """
    scope = {str(key).strip() for key in (scope_entity_keys or []) if str(key).strip()}
    entities = [
        entity
        for entity in _classes(snapshot)
        if not scope or _entity_key(entity) in scope
    ]
    by_source: dict[str, int] = {}
    missing_evidence_attributes: list[dict[str, Any]] = []
    total = 0
    for entity in entities:
        entity_key = _entity_key(entity)
        for attr in _attributes(entity):
            total += 1
            source = _generation_source(attr)
            by_source[source] = by_source.get(source, 0) + 1
            if source == "missing_evidence" and len(missing_evidence_attributes) < max_samples:
                missing_evidence_attributes.append({
                    "table": entity_key,
                    "attribute": _attribute_key(attr),
                    "label": str(attr.get("name_zh") or attr.get("alias") or "").strip(),
                    "data_type": str(attr.get("data_type") or attr.get("type") or "").strip(),
                })
    missing = by_source.get("missing_evidence", 0)
    ratio = (missing / total) if total else 0.0
    return {
        "total_attributes": total,
        "by_source": by_source,
        "missing_evidence_count": missing,
        "missing_evidence_ratio": round(ratio, 4),
        "missing_evidence_attributes": missing_evidence_attributes,
        "guidance": (
            f"{missing} 个属性没有取值依据，生成时会留空（平台不再用内置语义池编值）。"
            "补依据的四种做法：①在本体属性上补取值域/范围/枚举或口径说明；"
            "②在生成计划里给该属性候选值或模板；③给「同行整组一致」的字典；"
            "④给少量真实感种子行（或先用脚本在外部把数据准备好再落库）。"
            if missing else
            "所有属性都有取值依据，可以直接生成。"
        ),
    }


def _suggested_root_count(entity: dict[str, Any]) -> int:
    """候选锚点的建议行数：核心对象给多一点，整体保持小规模便于先看效果。"""
    return 50 if _entity_is_core(entity) else 20


def recommend_root_candidates(
    snapshot: dict[str, Any],
    *,
    scope_entity_keys: list[str] | None = None,
    max_optional_candidates: int = 5,
) -> dict[str, Any]:
    """推荐样例数据生成的主对象（规模锚点）。

    **确定性算法，不按「连接数最多」**。主对象是规模锚点：规模只由锚点给定，
    其余对象沿「父 → 子」方向延伸，因此：

    1. **范围内入度为 0 的对象必须锚定**——在选定范围内它没有父、无法被延伸出来；
       不锚定它们，引用它们的外键只会是空值。
    2. **范围内入度 > 0 的对象默认不必锚定**——行数由范围内的父对象延伸决定；
       用户仍可显式锚定某个中间对象以精确控制规模，这是合法的「覆盖」而非错误。

    常见误区是「选连接最多的表」：度数最高的往往是中间表（如订单），它入度 > 0、
    本来就不需要锚定；真正的锚点是图的上游（区域、客户这类主数据）。

    ``scope_entity_keys`` 限定生成范围（不传表示全部对象）。范围外的对象不生成，
    因此其引用不算作范围内的「父」，只被范围外对象引用者必须自行锚定。
    """
    entities_all = {_entity_key(entity): entity for entity in _classes(snapshot)}
    scope = {str(key).strip() for key in (scope_entity_keys or []) if str(key).strip()}
    entities = (
        {key: value for key, value in entities_all.items() if key in scope}
        if scope
        else entities_all
    )
    if not entities:
        return {
            "required_roots": [],
            "optional_candidates": [],
            "all_entity_keys": sorted(entities_all),
            "scope_entity_keys": sorted(scope) if scope else None,
            "out_of_scope_entity_keys": [],
            "graph_edge_count": 0,
            "graph_is_empty": True,
            "default_plan_estimate": {},
            "unwireable_relations": [],
            "guidance": "选定范围内没有对象，无法推荐主对象。",
        }
    edges = [
        edge
        for edge in build_relationship_graph(snapshot)
        if edge["parent"] in entities and edge["child"] in entities
    ]
    parents_of: dict[str, set[str]] = {}
    children_of: dict[str, set[str]] = {}
    fanout_of: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        parents_of.setdefault(edge["child"], set()).add(edge["parent"])
        children_of.setdefault(edge["parent"], set()).add(edge["child"])
        fanout_of.setdefault(edge["parent"], []).append(edge)

    def describe(entity_key: str) -> dict[str, Any]:
        entity = entities[entity_key]
        return {
            "entity_key": entity_key,
            "display_name": _entity_label(entity),
            "is_core": _entity_is_core(entity),
            "referenced_by_count": len(parents_of.get(entity_key, set())),
            "relation_fanout_count": len(fanout_of.get(entity_key, [])),
            "extendable_entity_count": len(_walk_entities(entity_key, children_of, entities)),
            "suggested_count": _suggested_root_count(entity),
        }

    required_keys = sorted(key for key in entities if not parents_of.get(key))
    optional = sorted(
        (describe(key) for key in entities if parents_of.get(key)),
        key=lambda item: (
            -item["relation_fanout_count"],
            -item["extendable_entity_count"],
            item["entity_key"],
        ),
    )[: max(1, int(max_optional_candidates))]

    if required_keys:
        try:
            estimated = estimate_generation(
                snapshot,
                {
                    "roots": [
                        {
                            "entity_key": key,
                            "count": _suggested_root_count(entities[key]),
                        }
                        for key in required_keys
                    ],
                    "default_fanout": dict(DEFAULT_FANOUT),
                },
            )
            estimate: dict[str, Any] = {
                "total_estimate": estimated["total_estimate"],
                "expected_counts": estimated["expected_counts"],
            }
        except ValueError as exc:
            estimate = {"error": str(exc)}
    else:
        estimate = {"error": "关系图存在环或没有源头对象，请先消除循环引用"}

    return {
        "required_roots": [describe(key) for key in required_keys],
        "optional_candidates": optional,
        # 范围内可调的关系延伸边；页面据此展示「客户 → 订单 平均 3 条」这类
        # 人类可读的规模口径，并与 fanout 键一一对应（不另造术语）。
        "edges": [
            {
                "key": edge["relationship_key"],
                "parent": edge["parent"],
                "parent_display_name": _entity_label(entities[edge["parent"]]),
                "child": edge["child"],
                "child_display_name": _entity_label(entities[edge["child"]]),
                "child_attribute": edge["child_attribute"],
                "cardinality": edge.get("cardinality"),
                # 一对一必须配对（否则必然产生断点），平台固定按 1 条延伸，
                # 页面据此把该行显示为只读。
                "fixed_one": _normalize_cardinality(edge.get("cardinality")) == "one_to_one",
            }
            for edge in edges
        ],
        "all_entity_keys": sorted(entities_all),
        "scope_entity_keys": sorted(scope) if scope else None,
        # 声明了有数据源支撑、却接不上线的关系：必须如实报出，否则用户会拿到
        # 「校验通过但没有关系闭环」的数据。
        "unwireable_relations": diagnose_relation_wiring(snapshot),
        "out_of_scope_entity_keys": sorted(set(entities_all) - set(entities)),
        "graph_edge_count": len(edges),
        "graph_is_empty": not edges,
        "default_plan_estimate": estimate,
        "guidance": (
            "必选锚点（范围内入度为 0）必须给行数：在选定范围内它们没有父对象可以延伸出它们，"
            "不锚定会导致引用它们的外键为空。其余范围内对象默认由父对象按关系延伸决定行数；"
            "也可以显式锚定某个中间对象以精确控制其规模。生成范围可由用户任意裁剪"
            "（按对象或按业务域），平台不限制，但会如实说明该选择覆盖不到哪些对象。"
        ),
    }


def describe_generation_tables(
    snapshot: dict[str, Any],
    plan: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """只描述将要生成的表与列（不生成数据行）。

    写回契约需要在生成前先校验目标表/字段映射，因此提供结构视图；
    这里产出的表名、列名与 `iter_generated_blocks` 严格一致。
    """
    estimated = estimate_generation(snapshot, plan)
    normalized = estimated["normalized_plan"]
    entities = {_entity_key(entity): entity for entity in _classes(snapshot)}
    tables: list[dict[str, Any]] = []
    for layer in estimated["layers"]:
        for entity_key in layer:
            entity = entities[entity_key]
            effective_attrs = _effective_attributes(entity, normalized["attribute_plans"])
            tables.append({
                "table_name": entity_key,
                "display_name": _entity_label(entity),
                "source_table_hints": _entity_source_table_hints(entity),
                "columns": _entity_column_defs(entity, effective_attrs),
                "semantic_sources": _entity_semantic_sources(effective_attrs),
                "rows": [],
            })
    return tables


def _table_block(
    entity: dict[str, Any],
    columns: list[dict[str, Any]],
    semantic_sources: list[dict[str, Any]],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "table_name": _entity_key(entity),
        "display_name": _entity_label(entity),
        "source_table_hints": _entity_source_table_hints(entity),
        "columns": columns,
        "semantic_sources": semantic_sources,
        "rows": rows,
    }


def iter_generated_blocks(
    snapshot: dict[str, Any],
    plan: dict[str, Any] | None,
    *,
    chunk_size: int | None = None,
) -> Iterator[dict[str, Any]]:
    """关系驱动的分块流式生成。

    yield 形如 ``{table_name, display_name, columns, semantic_sources,
    source_table_hints, rows}`` 的数据块；同一张表可能分成多块。

    - 规模由主对象（roots）决定，其余对象沿关系 fan-out 延伸；
    - 子行外键在生成时绑定到具体父行，引用闭环是构造出来的；
    - 父行键池只保留「被引用属性」的键值，避免整表驻留内存。
    """
    estimated = estimate_generation(snapshot, plan)
    normalized = estimated["normalized_plan"]
    entities = {_entity_key(entity): entity for entity in _classes(snapshot)}
    edges = estimated["edges"]
    incoming: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        incoming.setdefault(edge["child"], []).append(edge)
    parent_key_attrs: dict[str, set[str]] = {}
    reference_targets_by_entity: dict[str, dict[str, tuple[str, str]]] = {}
    # 引用识别必须用**全量**关系边：生成范围裁剪后，指向范围外的引用属性仍要被识别为
    # 引用（取不到父行时留空并触发必填校验），否则它会被当作普通属性生成随机值污染数据。
    for edge in build_relationship_graph(snapshot):
        parent_key_attrs.setdefault(edge["parent"], set()).add(edge["parent_attribute"])
        reference_targets_by_entity.setdefault(edge["child"], {})[
            edge["child_attribute"]
        ] = (edge["parent"], edge["parent_attribute"])

    size = max(1, int(chunk_size or DEFAULT_CHUNK_SIZE))
    mode = normalized["mode"]
    seed = normalized["seed"]
    roots = normalized["roots"]
    attribute_plans = normalized["attribute_plans"]
    dictionaries = normalized.get("dictionaries") or {}
    rng = random.Random(seed)
    key_pools: dict[tuple[str, str], list[Any]] = {}

    for layer in estimated["layers"]:
        for entity_key in layer:
            entity = entities[entity_key]
            effective_attrs = _effective_attributes(entity, attribute_plans)
            columns = _entity_column_defs(entity, effective_attrs)
            semantic_sources = _entity_semantic_sources(effective_attrs)
            unique_values: dict[str, set[Any]] = {}
            collected: dict[str, list[Any]] = {
                attr_key: [] for attr_key in parent_key_attrs.get(entity_key, set())
            }
            buffer: list[dict[str, Any]] = []
            emitted = False
            reference_targets = reference_targets_by_entity.get(entity_key) or {}

            def harvest(rows: list[dict[str, Any]]) -> None:
                for attr_key, values in collected.items():
                    values.extend(
                        row.get(attr_key) for row in rows if row.get(attr_key) is not None
                    )

            if entity_key in roots:
                count = roots[entity_key]
                for index in range(count):
                    buffer.append(
                        _generate_entity_row(
                            entity,
                            effective_attrs,
                            index,
                            _label_at(index, mode),
                            seed=seed,
                            rng=rng,
                            unique_values=unique_values,
                            key_pools=key_pools,
                            reference_targets=reference_targets,
                            unique_offset_base=max(1, count),
                            dictionaries=dictionaries,
                        )
                    )
                    if len(buffer) >= size:
                        harvest(buffer)
                        yield _table_block(entity, columns, semantic_sources, buffer)
                        emitted = True
                        buffer = []
            else:
                index = 0
                for edge in incoming.get(entity_key, []):
                    parent_values = key_pools.get(
                        (edge["parent"], edge["parent_attribute"])
                    ) or []
                    spec = _fanout_spec_for(
                        edge, normalized["fanout"], normalized["default_fanout"]
                    )
                    child_attribute = edge["child_attribute"]
                    for parent_value in parent_values:
                        for _ in range(_sample_fanout(rng, spec)):
                            buffer.append(
                                _generate_entity_row(
                                    entity,
                                    effective_attrs,
                                    index,
                                    _label_at(index, mode),
                                    seed=seed,
                                    rng=rng,
                                    unique_values=unique_values,
                                    key_pools=key_pools,
                                    reference_targets=reference_targets,
                                    unique_offset_base=max(1, len(parent_values)),
                                    fixed_references={child_attribute: parent_value},
                                    dictionaries=dictionaries,
                                )
                            )
                            index += 1
                            if len(buffer) >= size:
                                harvest(buffer)
                                yield _table_block(
                                    entity, columns, semantic_sources, buffer
                                )
                                emitted = True
                                buffer = []

            if buffer:
                harvest(buffer)
                yield _table_block(entity, columns, semantic_sources, buffer)
                emitted = True
            if not emitted:
                # 0 行对象同样产出结构块，保证表集合与 describe_generation_tables 一致。
                yield _table_block(entity, columns, semantic_sources, [])
            for attr_key, values in collected.items():
                key_pools[(entity_key, attr_key)] = values


def validate_generated_tables(snapshot: dict[str, Any], tables: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    entities = {_entity_key(item): item for item in _classes(snapshot)}
    for table in tables:
        table_name = str(table.get("table_name"))
        entity = entities.get(table_name)
        if not entity:
            issues.append({"code": "unknown_table", "table": table_name})
            continue
        attrs = {_attribute_key(attr): attr for attr in _attributes(entity)}
        rows = table.get("rows") or []
        for row_index, row in enumerate(rows):
            for key, attr in attrs.items():
                value = row.get(key)
                if attr.get("required") and value is None:
                    issues.append({"code": "required", "table": table_name, "row": row_index, "attribute": key})
                contract = _contract(attr)
                for issue in validate_attribute_value(value, contract["data_type"], contract["constraint_spec"]):
                    issues.append({**issue, "table": table_name, "row": row_index, "attribute": key})
        for key, attr in attrs.items():
            if not (attr.get("constraint_spec") or {}).get("cardinality", {}).get("unique"):
                continue
            values = [item.get(key) for item in rows if item.get(key) is not None]
            if len(values) != len(set(values)):
                issues.append({"code": "unique", "table": table_name, "attribute": key})

    table_rows = {str(table.get("table_name")): table.get("rows") or [] for table in tables}
    for spec in _relationship_reference_specs(snapshot, entities):
        target_values = {
            row.get(spec["target_attribute"])
            for row in table_rows.get(spec["target_entity"], [])
            if row.get(spec["target_attribute"]) is not None
        }
        candidates: list[Any] = []
        for row_index, row in enumerate(table_rows.get(spec["source_entity"], [])):
            candidate = row.get(spec["source_attribute"])
            if candidate is None:
                continue
            candidates.append(candidate)
            if candidate not in target_values:
                issues.append({
                    "code": "foreign_key",
                    "table": spec["source_entity"],
                    "row": row_index,
                    "attribute": spec["source_attribute"],
                    "target_table": spec["target_entity"],
                    "target_attribute": spec["target_attribute"],
                })
        if spec.get("cardinality") == "one_to_one" and len(candidates) != len(set(candidates)):
            issues.append({
                "code": "relationship_cardinality",
                "relationship": f"{spec['source_entity']}->{spec['target_entity']}",
                "message": "一对一关系不能重复引用同一目标实例",
            })
    return {
        "valid": not issues,
        "issues": issues,
        "row_count": sum(len(table.get("rows") or []) for table in tables),
    }


def generate_preview(
    snapshot: dict[str, Any],
    *,
    plan: dict[str, Any] | None = None,
    chunk_size: int | None = None,
) -> dict[str, Any]:
    """生成完整预览（组装 tables）。大规模请直接用 `iter_generated_blocks` 流式物化。"""
    estimated = estimate_generation(snapshot, plan)
    normalized = estimated["normalized_plan"]
    tables_by_name: dict[str, dict[str, Any]] = {}
    for block in iter_generated_blocks(snapshot, plan, chunk_size=chunk_size):
        name = str(block["table_name"])
        table = tables_by_name.get(name)
        if table is None:
            table = {key: value for key, value in block.items() if key != "rows"}
            table["rows"] = []
            tables_by_name[name] = table
        table["rows"].extend(block["rows"])
    tables = [tables_by_name[key] for key in tables_by_name]
    validation = validate_generated_tables(snapshot, tables)
    missing_evidence = [
        {
            "table": table.get("table_name"),
            "attribute": item.get("attribute"),
        }
        for table in tables
        for item in table.get("semantic_sources") or []
        if item.get("source") == "missing_evidence"
    ]
    return {
        "generator_contract_version": GENERATOR_CONTRACT_VERSION,
        "mode": normalized["mode"],
        "seed": normalized["seed"],
        "roots": normalized["roots"],
        "expected_counts": estimated["expected_counts"],
        "total_estimate": estimated["total_estimate"],
        "tables": tables,
        "validation": validation,
        # 2026-10-14：`fallback_*` 改名为 `missing_evidence_*` —— 现在没有"兜底值"这回事，
        # 而是这些属性**没有取值依据、留空**；这份清单就是让 AI/用户补值的行动清单。
        "semantic_summary": {
            "missing_evidence_count": len(missing_evidence),
            "missing_evidence_attributes": missing_evidence,
        },
        # 种子行去向如实回报（生效属性 + 被丢弃/忽略的值与原因）。
        "seed_summary": normalized.get("seed_summary") or {"applied": [], "issues": []},
    }
