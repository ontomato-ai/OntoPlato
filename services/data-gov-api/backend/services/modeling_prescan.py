"""建模前置扫描（零 LLM）：先算清"要不要建、先建哪些、哪些要特别对待"。

口径：`docs/architecture/2026-10-01-建模范围与结构预扫口径.md`。

**为什么要有它（2026-10-01 用户拍板的方向）**：把 100 张表的建模任务整个交给模型时，
它会逐表读结构、逐字段想，把上下文烧在"搬运"上（项目 290 实测 287 次模型请求、
34 次 `fetch_schemas`、5 次压缩，最后被 idle timeout 杀掉）。而**这些判断大部分用 SQL 就能算出来**：

- 哪些表**大概不需要建模**（技术表/日志表/备份表/空表…）→ 排除候选，交人确认（范围是契约，本扫描**不改任何范围**）；
- 哪些表有**异常/需要特别对待**（无主键、宽表、与别的表字段大面积重叠、疑似码表、自引用层级、长文本列…），
  每条都带**机器判据**与证据，不是"感觉不对"；
- 哪些表可以**机械直映**（有主键、字段有注释、不宽、不与别的表重叠）→ 交给确定性写入，不用模型逐字段想；
- 还剩哪些**必须模型判断**，以及每张表要判断什么（拆/合/身份/内嵌/文本结构化/关系语义）。

扫描是**只读证据**：不写本体、不动建模范围，只输出一份"从哪下手"的清单。

判据阈值都是**相对的**（宽表按本数据源列数中位数的倍数判定），因为不同项目形态差别极大：
项目 290 的中位列数是 83、P90 是 117 —— 用固定阈值 40 会把 89% 的表都标成宽表，等于没信号。
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.modeling_decisions import build_decision_list

SCAN_VERSION = "modeling_prescan/v1"

# 判据阈值：集中放置、可覆盖，避免散落在逻辑里
DEFAULT_THRESHOLDS: dict[str, float] = {
    # 宽表：绝对下限与"本数据源列数中位数的倍数"取大者（89% 都宽时，绝对阈值没有信号）
    "wide_absolute": 40,
    "wide_median_multiple": 1.5,
    # 字段重叠成簇：**按字段在库内的稀有度加权**，交集字段数下限
    "overlap_min_shared": 3,
    "overlap_weighted_ratio": 0.5,
    # 疑似码表：列数少、行数少、形如 <x>_code/<x>_name 成对、不被外键引用
    "code_table_max_columns": 8,
    "code_table_max_rows": 5000,
    # 疑似连接表：指向 ≥2 张不同表的列少表（桥表/中间表），常被误拆成两条 N:1 关系
    "bridge_max_columns": 8,
    # 孤立表：与任何表都没有外键关系、且字段名交集不超过这个数
    "isolated_max_shared_fields": 1,
}

# 名字像技术表/日志表/备份表：**只作待裁决信号，不能单独构成排除**——`log_shipment`
# 这类名字真的就是业务事件对象（真机 409 实测：8 张 `log_` 表全是带注释、71~125 列、有外键的业务表）。
TECHNICAL_NAME_PATTERN = re.compile(
    r"(^|_)(log|logs|bak|backup|tmp|temp|history|his|test|demo|sample|copy|old|trash)($|_)",
    re.IGNORECASE,
)

# "排除候选"理由里**没有结构佐证**的那些：单独命中时只提议"待裁决"，不提议排除。
WEAK_EXCLUDE_CODES = {"X_TECHNICAL_NAME"}

# 系统/技术字段：不承载业务语义，属性归并时通常直接忽略
SYSTEM_FIELD_NAMES = {
    "id", "created_at", "updated_at", "created_by", "updated_by", "created_by_name",
    "updated_by_name", "is_deleted", "deleted_at", "tenant_id", "version_no", "sort_no",
    "source_system", "source_doc_no", "data_quality_flag", "remark", "create_time",
    "update_time", "creator", "updater", "is_active", "status",
}

# 长文本判据：类型名命中，或声明长度达到这个量级
LONG_TEXT_TYPES = {"text", "longtext", "mediumtext", "tinytext", "clob", "ntext"}
LONG_TEXT_MAX_LENGTH = 2000

# 标识型字段名：共同核心里有这些，才更像"同一实体的键"；只有金额/评分/工时这类字段的
# 共同核心，更可能是"生成器复用了同一个字段池"，需要调用方自己分辨（报告里分开给证据）。
IDENTITY_FIELD_PATTERN = re.compile(r"(_code|_no|_id|_key|_uuid|_sn|_serial)$", re.IGNORECASE)

# 业务编码类身份字段：*_code / *_no / *_sn / *_bh / 单号 / 编号。
# 用这类字段做对象身份时，编码一旦被重编、合并、回收或跨系统复用，已物化的关系端点会失配；
# 平台没有"编码不可变"的声明位，所以只能给**确定性信号**，由 AI/用户决定是否改用稳定列组合。
BUSINESS_CODE_IDENTITY_PATTERN = re.compile(r"(_code|_no|_sn|_bh|_bianhao)$", re.IGNORECASE)
BUSINESS_CODE_COMMENT_TOKENS = ("编码", "编号", "单号", "代码")

# 主体标识字段：多张表共享这些字段，更像"同一现实主体被拆成多张角色表"
# （parent_user / teacher_user / community_staff 的典型特征）。
SUBJECT_IDENTITY_FIELD_PATTERN = re.compile(
    r"^(name|full_name|real_name|user_name|person_name|mobile|phone|tel|email|"
    r"id_card|id_no|cert_no|name_zh|姓名|手机|电话|邮箱|身份证)$",
    re.IGNORECASE,
)

# 业务度量字段：连接表/桥表通常只有两端键，出现金额/数量/单价这类列更像"带业务事实的关联表"，
# 那种表应建成对象（事件/事实），而不是只写两跳关系。
# 用 `(^|_)` 边界而不是要求 `_amount` 前缀：真机字段名常见裸 `amount` / `qty`，
# 同时避免把 `discount`（尾部是 count）这类词误判成度量列。
MEASURE_FIELD_PATTERN = re.compile(
    r"(^|_)(amount|amt|price|qty|quantity|total|score|rate|weight|count)$", re.IGNORECASE
)

# ── 2026-11-01：形态判据（真实数据形态，不是命名猜测） ─────────────────────
# 软删除：决定"哪些行算业务实例"，不影响建不建对象。
SOFT_DELETE_FIELD_PATTERN = re.compile(
    r"^(is_)?(deleted|del_flag|delete_flag|is_del|removed|invalid)$|^deleted_at$|^is_deleted$",
    re.IGNORECASE,
)
# 租户/组织隔离列：决定"同名记录是不是同一条"。
TENANT_FIELD_PATTERN = re.compile(
    r"^(tenant|org|orgn|corp|company|group|project)_(id|code|no)$", re.IGNORECASE
)
# 版本列：同一实体可能多行。
VERSION_FIELD_PATTERN = re.compile(
    r"^(version|revision|rev|version_no|row_version|ver_no)$", re.IGNORECASE
)
# 拉链表（SCD2）：生效/失效列对。
SCD_START_PATTERN = re.compile(
    r"^(effective|valid|start|begin|active)_(from|at|date|time)$|^(start_date|begin_date|effective_date)$",
    re.IGNORECASE,
)
SCD_END_PATTERN = re.compile(
    r"^(effective|valid|end|expire|expiry)_(to|at|date|time)$|^(end_date|expire_date|is_current|is_active|current_flag)$",
    re.IGNORECASE,
)
# 历史/归档/快照表：表名后缀。只作提示，因为 `log_shipment` 这类真机反例说明名字不能单独定罪。
HISTORY_TABLE_PATTERN = re.compile(
    r"(^|_)(hist|history|arc|archive|bak|backup|snapshot|snap)($|_)", re.IGNORECASE
)
# 可展开的结构列：JSON/数组里可能藏着子实体。
STRUCTURED_TYPE_BASES = {"json", "jsonb", "array"}


# 列名疑似外键的后缀（与 direct_mapping_proposal._IMPLIED_FK_SUFFIXES 同一套）：
# 预扫与直映射必须用同一份命名线索，否则会出现"预扫说没有关系、直映射却给出候选"。
IMPLIED_FK_SUFFIXES = ("_id", "_code", "_no", "_key", "_ref")


def _column_type_base(column: Mapping[str, Any]) -> str:
    base = _type_base(_text(column.get("type")))
    if base.endswith("[]"):
        return "array"
    return base

# 需要模型判断的类型（每条对应一个"要判断什么"）
JUDGMENT_SPLIT = "split_wide_table"
JUDGMENT_MERGE = "merge_cluster"
JUDGMENT_IDENTITY = "identity_rule"
JUDGMENT_EMBED = "embed_code_table"
JUDGMENT_TEXT = "text_structuring"
JUDGMENT_RELATION = "relationship_semantics"
JUDGMENT_SEMANTIC = "semantic_backfill"
JUDGMENT_EXCLUDE = "confirm_exclusion"

DISPOSITION_EXCLUDE = "exclude_candidate"
DISPOSITION_MECHANICAL = "mechanical_direct"
DISPOSITION_AI = "needs_ai"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _slim_column(column: Mapping[str, Any]) -> dict[str, Any]:
    """只保留判据需要的字段：整份 `value_profile` 会撑爆空间（8070 列很大）。

    2026-11-01：补两个**轻量**信号——`unique_rate`（采样唯一率，判断"像不像身份键"）
    与 `auto_increment`（判断"像不像代理键"）。仍然不搬 `sample_values` 全量：
    真实库里 2229 张表带样本值，搬进来会把扫描结果撑成需要 offload 的大产物。
    """
    return {
        "name": _text(column.get("name") or column.get("field_name")),
        "type": _text(column.get("type") or column.get("data_type")),
        "comment": _text(column.get("comment")),
        "display_name": _text(column.get("display_name")),
        "semantic_name": _text(column.get("semantic_name")),
        "primary_key": bool(column.get("primary_key")),
        "nullable": column.get("nullable"),
        "max_length": column.get("max_length"),
        "unique_rate": column.get("unique_rate"),
        "auto_increment": bool(column.get("auto_increment") or column.get("is_auto_increment")),
    }


def _type_base(type_text: str) -> str:
    return re.split(r"[(\s]", _text(type_text).lower(), maxsplit=1)[0]


def _is_long_text(column: Mapping[str, Any]) -> bool:
    if _type_base(_text(column.get("type"))) in LONG_TEXT_TYPES:
        return True
    try:
        return int(column.get("max_length") or 0) >= LONG_TEXT_MAX_LENGTH
    except (TypeError, ValueError):
        return False


def _is_system_field(name: str) -> bool:
    return _text(name).lower() in SYSTEM_FIELD_NAMES


def _has_comment(column: Mapping[str, Any]) -> bool:
    return bool(_text(column.get("comment")) or _text(column.get("display_name")))


def _meaningful_comment(column: Mapping[str, Any]) -> bool:
    """注释是否有语义增益：注释等于字段名/技术名时不算（"order_no" 注释成 "order_no"）。"""
    comment = _text(column.get("comment"))
    if not comment:
        return False
    name = _text(column.get("name"))
    return comment.lower().replace("_", "") != name.lower().replace("_", "")


def _percentile(values: Sequence[int], ratio: float) -> int:
    if not values:
        return 0
    ordered = sorted(int(item) for item in values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return ordered[index]


def _median(values: Sequence[int]) -> int:
    return _percentile(values, 0.5)


def overlap_ratio(left: set[str], right: set[str]) -> float:
    """（不加权）重叠系数：|交集| / min(|A|,|B|)。只用于报告里给个直观数。"""
    if not left or not right:
        return 0.0
    shared = len(left & right)
    if not shared:
        return 0.0
    return shared / min(len(left), len(right))


def weighted_overlap(left: set[str], right: set[str], weights: Mapping[str, float]) -> float:
    """**按字段稀有度加权**的重叠度：Σ_交集 w / min(Σ_A w, Σ_B w)，w = 1/出现该字段的表数。

    为什么必须加权：真实库里有大量"通用列池"（审批流 `approve_status`/`applicant_name`、
    审计 `created_by`…），它们在几十张表里都出现。不区分稀有度的话，任何两张宽表看起来都
    "重叠 70%"，合并候选信号直接变成噪声（项目 290 真机实测：100 张表被连成一个簇）。
    1/df 权重让 `customer_code`（2 张表）比 `approve_status`（95 张表）重 47 倍。
    """
    if not left or not right:
        return 0.0
    shared = left & right
    if not shared:
        return 0.0
    shared_weight = sum(weights.get(name, 1.0) for name in shared)
    left_weight = sum(weights.get(name, 1.0) for name in left)
    right_weight = sum(weights.get(name, 1.0) for name in right)
    denominator = min(left_weight, right_weight)
    if denominator <= 0:
        return 0.0
    return shared_weight / denominator


# 字段摘要：给模型"够用来判断"的紧凑清单，替代再逐表 fetch_schemas/read_file
FIELD_DIGEST_MAX_FIELDS = 60
FIELD_DIGEST_COMMENT_MAX = 24
FIELD_DIGEST_MAX_GROUPS = 8
FIELD_DIGEST_GROUP_FIELDS = 10


def build_field_digest(
    columns: Sequence[Mapping[str, Any]],
    *,
    max_fields: int = FIELD_DIGEST_MAX_FIELDS,
    comment_max: int = FIELD_DIGEST_COMMENT_MAX,
) -> dict[str, Any]:
    """**纯函数**：一张表的紧凑字段摘要（名字 + 截断注释 + 主键/系统列标记 + 前缀分组）。

    为什么要它：实测（8 张表 A/B）里，模型跑完扫描后仍然花了 **91 次 `read_file`** 去翻
    `fetch_schemas` 被 offload 的大文件，才敢判断"哪些字段属于本对象、哪些是模板混入列"——
    而那正是真实会话里模型自己手写"审批流程域/成本域/质检域…分组清单"的那件事。
    这些分组与注释本来就是确定性的，一次算完给出去，模型就不必再逐表翻结构。

    超过 `max_fields` 时**不静默截断**：给 `truncated` 与 `remaining`，并保留主键与所有
    前缀分组（判断靠分组，不靠逐字段看全）。
    """
    items: list[dict[str, Any]] = []
    for column in columns:
        name = _text(column.get("name"))
        if not name:
            continue
        comment = _text(column.get("comment")) or _text(column.get("display_name"))
        items.append({
            "name": name,
            "comment": comment[:comment_max],
            "pk": bool(column.get("primary_key")),
            "system": _is_system_field(name),
        })
    primary_keys = [item["name"] for item in items if item["pk"]]
    described = sum(1 for item in items if item["comment"])
    # 前缀分组：`invoice_no/invoice_date/invoice_status` → `invoice`。真实会话里模型是手写这些
    # 分组的（审批/成本/质检/供应商资质…），这里确定性算出来，直接可用来判断"哪个字段簇属于本对象"。
    groups: dict[str, list[str]] = {}
    for item in items:
        prefix = item["name"].split("_", 1)[0] if "_" in item["name"] else item["name"]
        groups.setdefault(prefix, []).append(item["name"])
    group_rows = [
        {"prefix": prefix, "count": len(names), "fields": names[:FIELD_DIGEST_GROUP_FIELDS]}
        for prefix, names in groups.items()
        if len(names) >= 2
    ]
    group_rows.sort(key=lambda row: (-row["count"], row["prefix"]))
    truncated = len(items) > int(max_fields)
    return {
        "column_count": len(items),
        "business_column_count": sum(1 for item in items if not item["system"]),
        "described_column_count": described,
        "comment_coverage": round(described / len(items), 3) if items else 0.0,
        "primary_keys": primary_keys,
        "groups": group_rows[:FIELD_DIGEST_MAX_GROUPS],
        "group_count": len(group_rows),
        "fields": items[: int(max_fields)],
        "truncated": truncated,
        "remaining": max(0, len(items) - int(max_fields)),
    }


def build_overlap_clusters(
    tables: Sequence[Mapping[str, Any]], *, thresholds: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """按字段名重叠把表聚成簇（并查集）：命中的簇是"多表描述同一实体"的合并候选。

    重叠**按字段稀有度加权**（见 `weighted_overlap`）：真实库里通用列池（审批流/审计字段）
    会在几十张表里重复出现，不加权的话任何两张宽表都像"重叠 70%"。
    """
    limits = {**DEFAULT_THRESHOLDS, **_as_mapping(thresholds)}
    min_shared = int(limits["overlap_min_shared"])

    fields_by_table: dict[tuple[int, str], set[str]] = {}
    for table in tables:
        key = (int(table.get("datasource_id") or 0), _text(table.get("table_name")))
        # **只用业务字段**算重叠：所有表都带 id/created_at/tenant_id 这类系统字段，
        # 把它们算进去会让整个库连成一个巨大的"重叠簇"（真机实测：100 张表全部连成一簇，
        # 合并候选信号直接变成噪声）。
        fields_by_table[key] = {
            _text(column.get("name"))
            for column in (_slim_column(item) for item in _as_list(table.get("columns")))
            if _text(column.get("name")) and not _is_system_field(_text(column.get("name")))
        }
    keys = sorted(fields_by_table)
    # 字段稀有度权重 w = 1/df：通用列池（审批/审计字段，出现在几十张表里）几乎不计分
    document_frequency: dict[str, int] = {}
    for fields in fields_by_table.values():
        for name in fields:
            document_frequency[name] = document_frequency.get(name, 0) + 1
    weights = {name: 1.0 / count for name, count in document_frequency.items() if count > 0}

    parent: dict[tuple[int, str], tuple[int, str]] = {key: key for key in keys}

    def find(node: tuple[int, str]) -> tuple[int, str]:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left: tuple[int, str], right: tuple[int, str]) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    pairs: list[dict[str, Any]] = []
    for index, left in enumerate(keys):
        for right in keys[index + 1:]:
            shared = fields_by_table[left] & fields_by_table[right]
            if len(shared) < min_shared:
                continue
            weighted = weighted_overlap(fields_by_table[left], fields_by_table[right], weights)
            if weighted < float(limits["overlap_weighted_ratio"]):
                continue
            pairs.append({
                "left": left[1],
                "right": right[1],
                "shared": len(shared),
                "weighted": round(weighted, 3),
                "ratio": round(overlap_ratio(fields_by_table[left], fields_by_table[right]), 3),
                # 越稀有的共同字段越像"同一实体的身份字段"，排前面给调用方看
                "shared_fields": sorted(shared, key=lambda name: (-weights.get(name, 1.0), name))[:20],
            })
            union(left, right)

    clusters: dict[tuple[int, str], list[tuple[int, str]]] = {}
    for key in keys:
        clusters.setdefault(find(key), []).append(key)
    result: list[dict[str, Any]] = []
    for root, members in clusters.items():
        if len(members) < 2:
            continue
        member_pairs = [
            item for item in pairs
            if (root[0], item["left"]) in members and (root[0], item["right"]) in members
        ]
        # 合并候选要有"共同核心"：全簇共同字段按稀有度排序。只有两两重叠、全簇无交集的
        # 长链条（A~B~C~…）不冒充"一个实体"，如实标出来由调用方判断。
        shared_all: set[str] = set.intersection(*(fields_by_table[item] for item in members))
        result.append({
            "datasource_id": root[0],
            "tables": [_text(item[1]) for item in members],
            "shared_fields": sorted(shared_all, key=lambda name: (-weights.get(name, 1.0), name))[:40],
            "shared_field_count": len(shared_all),
            "has_common_core": bool(shared_all),
            # 共同核心里的标识型字段：有它才更像"同一实体的键"，没有则更像复用了同一个字段池
            "identity_fields_in_core": sorted(
                name for name in shared_all if IDENTITY_FIELD_PATTERN.search(name)
            )[:20],
            "max_weighted_overlap": max((item["weighted"] for item in member_pairs), default=0.0),
            "pair_overlaps": sorted(member_pairs, key=lambda item: -item["weighted"])[:20],
        })
    # 有共同核心的簇排前面；纯链条簇降级展示（仍给出，但不冒充"一个实体"）
    result.sort(key=lambda item: (item["has_common_core"], len(item["tables"])), reverse=True)
    return result


def classify_table(
    table: Mapping[str, Any],
    *,
    column_stats: Mapping[str, Any],
    referenced_tables: set[tuple[int, str]],
    field_universe: Mapping[str, set[str]],
    cluster_tables: set[tuple[int, str]],
    subject_group_tables: Sequence[str] = (),
    thresholds: Mapping[str, Any] | None = None,
    digest_dispositions: Sequence[str] = (DISPOSITION_AI, DISPOSITION_EXCLUDE),
) -> dict[str, Any]:
    """单表判定：给出信号、处置建议与"要判断什么"。全部是确定性判据。"""
    limits = {**DEFAULT_THRESHOLDS, **_as_mapping(thresholds)}
    datasource_id = int(table.get("datasource_id") or 0)
    table_name = _text(table.get("table_name"))
    key = (datasource_id, table_name)
    columns = [_slim_column(item) for item in _as_list(table.get("columns"))]
    column_count = len(columns)
    names = {_text(column.get("name")) for column in columns if _text(column.get("name"))}
    business_columns = [column for column in columns if not _is_system_field(_text(column.get("name")))]

    signals: list[dict[str, Any]] = []
    needs: list[dict[str, str]] = []

    def add(code: str, message: str, **evidence: Any) -> None:
        signals.append({"code": code, "message": message, **evidence})

    # ── 范围类：排除候选（只提案，不改范围） ────────────────────────────
    exclude_reasons: list[dict[str, str]] = []
    if TECHNICAL_NAME_PATTERN.search(table_name):
        matched = TECHNICAL_NAME_PATTERN.search(table_name)
        exclude_reasons.append({
            "code": "X_TECHNICAL_NAME",
            "message": f"表名像技术表/日志表/备份表（命中 `{_text(matched.group(0))}`）",
        })
    if not _text(table.get("table_comment")):
        exclude_reasons.append({
            "code": "X_NO_TABLE_COMMENT",
            "message": "没有表注释，业务含义无从判断",
        })
    if column_count <= int(limits["code_table_max_columns"]) and not _has_primary_key(columns):
        exclude_reasons.append({
            "code": "X_FEW_COLUMNS_NO_KEY",
            "message": f"只有 {column_count} 列且没有主键，像是配置/中间表",
        })

    # ── 结构类：需要特别对待 ──────────────────────────────────────────
    has_pk = _has_primary_key(columns)
    readiness = (
        table.get("identity_readiness")
        if isinstance(table.get("identity_readiness"), dict)
        else {}
    )
    identity_candidates = [
        item for item in (readiness.get("candidates") or []) if isinstance(item, dict)
    ]
    candidate_text = "、".join(
        "+".join(item.get("columns") or []) for item in identity_candidates[:3]
    )
    if not has_pk:
        if identity_candidates:
            scope_hint = (
                "（样本内唯一，需全量确认）"
                if readiness.get("sampled_source")
                else "（全量唯一）"
            )
            add(
                "A_IDENTITY_CANDIDATE_AVAILABLE",
                "没有声明主键，但扫描给出候选键：" + candidate_text + scope_hint + "。"
                "确认后用整组字段写身份规则；没通过全量唯一性确认的候选不能直接当身份",
                candidates=identity_candidates[:5],
                sampled_source=bool(readiness.get("sampled_source")),
            )
        add(
            "A_NO_PRIMARY_KEY",
            "没有主键：身份规则缺依据，属性无法定位到唯一行；"
            "没有声明主键时，身份必须由唯一性证据（全量不重复且非空）支撑，"
            "不能靠字段名像主键或样本恰好唯一来认定",
        )
        needs.append({
            "judgment": JUDGMENT_IDENTITY,
            "why": "无主键：身份规则要么用业务码组合，要么先补/确认唯一键；有依据才建对象",
        })
        if len(identity_candidates) > 1:
            add(
                "A_MULTIPLE_KEY_CANDIDATES",
                "扫描给出 "
                + str(len(identity_candidates))
                + " 个候选键（"
                + candidate_text
                + "）：必须选一个并写明理由（业务不可变、非空、跨系统一致），"
                "不能用第一个凑数",
                candidates=identity_candidates[:5],
                sampled_source=bool(readiness.get("sampled_source")),
            )
    # ── 形态类信号（2026-11-01）：决定"建不建对象 / 取哪些行 / 身份怎么定" ──────
    source_object_kind = _text(table.get("source_object_kind")).lower()
    if source_object_kind in {"view", "materialized_view"}:
        add(
            "A_DB_VIEW",
            (
                "来源对象是物化视图："
                if source_object_kind == "materialized_view"
                else "来源对象是视图："
            )
            + "视图没有声明主键、通常由多表 join 派生。默认**不建业务对象**、只作来源；"
            "确需建对象时按只读对象处理，身份必须由底层真实表的稳定键推导，且不能反写",
            source_object_kind=source_object_kind,
            recommended_object_decision="technical_ignore",
        )
        needs.append({
            "judgment": JUDGMENT_MERGE,
            "why": "视图：判断是技术视图（多表拼接，不建对象）还是稳定业务口径视图（可建只读对象，身份由底层键推导）",
        })
    elif source_object_kind == "partitioned_table":
        add(
            "A_PARTITION_TABLE",
            "来源对象是分区表：分区是物理存储策略、不是业务概念。按**一个对象**建，"
            "来源覆盖所有分区；不要把每个分区建成一个对象",
            recommended_object_decision="core_object",
        )
        needs.append({
            "judgment": JUDGMENT_MERGE,
            "why": "分区表：确认按一个对象建、来源列全部分区；不要把分区当独立业务概念",
        })

    declared_primary_keys = [
        _text(item)
        for item in _as_list(table.get("declared_primary_keys"))
        if _text(item)
    ]
    if len(declared_primary_keys) > 1:
        add(
            "A_COMPOSITE_PRIMARY_KEY",
            "声明了复合主键（" + "、".join(declared_primary_keys[:5]) + "）："
            "身份规则必须整组字段参与（composite / hash_v1，字段顺序固定），"
            "不要只取其中一列当身份——那会把不同记录合成一条",
            primary_keys=declared_primary_keys[:10],
        )
        needs.append({
            "judgment": JUDGMENT_IDENTITY,
            "why": "复合主键：确认整组字段顺序与规范化（大小写/空格/日期格式），并按联合键写身份规则",
        })

    all_column_names = {
        _text(column.get("name")).lower()
        for column in columns
        if _text(column.get("name"))
    }
    soft_delete_columns = sorted(
        name for name in all_column_names if SOFT_DELETE_FIELD_PATTERN.match(name)
    )
    if soft_delete_columns:
        add(
            "A_SOFT_DELETE",
            "存在软删除列（" + "、".join(soft_delete_columns[:5]) + "）："
            "建模不删行；但身份唯一性、非空与指标口径必须写明是否排除已删除行，"
            "否则同一实体可能一条已删、一条在用",
            columns=soft_delete_columns[:10],
        )
        needs.append({
            "judgment": JUDGMENT_SEMANTIC,
            "why": "软删除：确认业务查询/指标是否排除已删除行，并在口径或过滤条件里写明",
        })
    tenant_columns = sorted(
        name for name in all_column_names if TENANT_FIELD_PATTERN.match(name)
    )
    if tenant_columns:
        add(
            "A_TENANT_COLUMN",
            "存在租户/组织隔离列（" + "、".join(tenant_columns[:5]) + "）："
            "隔离列不是业务属性；对象身份与指标口径要带租户范围，跨租户同名记录不是同一条",
            columns=tenant_columns[:10],
        )
    version_columns = sorted(
        name for name in all_column_names if VERSION_FIELD_PATTERN.match(name)
    )
    if version_columns:
        add(
            "A_VERSIONED_TABLE",
            "存在版本列（" + "、".join(version_columns[:5]) + "）："
            "同一实体可能有多行；取当前版还是保留全历史必须写明，不要为每个版本建一个对象",
            columns=version_columns[:10],
        )
        needs.append({
            "judgment": JUDGMENT_SEMANTIC,
            "why": "版本列：确认取当前版（最大版本号）还是保留全历史，并在口径里写明",
        })
    scd_start_columns = sorted(
        name for name in all_column_names if SCD_START_PATTERN.match(name)
    )
    scd_end_columns = sorted(
        name for name in all_column_names if SCD_END_PATTERN.match(name)
    )
    if scd_start_columns and scd_end_columns:
        add(
            "A_SLOWLY_CHANGING_TABLE",
            "同时存在生效列（" + "、".join(scd_start_columns[:3]) + "）与失效列（"
            + "、".join(scd_end_columns[:3]) + "）：疑似拉链表（SCD2）。"
            "默认按**一个对象**建，取当前有效行或把历史区间作为属性；不要建两个对象",
            start_columns=scd_start_columns[:5],
            end_columns=scd_end_columns[:5],
        )
        needs.append({
            "judgment": JUDGMENT_SEMANTIC,
            "why": "拉链表：确认取当前有效行（is_current / 失效时间为空）还是保留历史区间，并写明口径",
        })
    if HISTORY_TABLE_PATTERN.search(_text(table.get("table_name"))) and _text(
        table.get("table_comment")
    ):
        add(
            "A_HISTORY_TABLE",
            "表名像历史/归档/快照表：默认**不建业务对象**（同一对象的旧版本），"
            "除非它是唯一来源；忽略时在对象边界决策里写明理由",
            recommended_object_decision="technical_ignore",
        )
        needs.append({
            "judgment": JUDGMENT_MERGE,
            "why": "历史/归档表：判断是否与主表同构（同对象旧版本，不建对象）还是独立业务快照（可建对象）",
        })
    structured_columns = [
        _text(column.get("name"))
        for column in columns
        if _column_type_base(column) in STRUCTURED_TYPE_BASES
    ]
    if structured_columns:
        add(
            "A_EXPANDABLE_STRUCTURED_COLUMN",
            "存在结构列（" + "、".join(structured_columns[:5]) + "）："
            "JSON/数组里的子实体要么摊平成属性/子对象、要么只保留原文；"
            "不要把整段 JSON 当字符串属性存下去了事",
            columns=structured_columns[:10],
        )
        needs.append({
            "judgment": JUDGMENT_TEXT,
            "why": "结构列：判断 JSON 里哪些键是稳定业务事实（摊平成属性/子对象），哪些只保留原文",
        })

    no_comment_columns = [column for column in columns if not _has_comment(column)]
    if no_comment_columns:
        add(
            "A_COLUMNS_WITHOUT_COMMENT",
            f"{len(no_comment_columns)} 个字段没有注释（语义只能从字段名与样本推断）",
            count=len(no_comment_columns),
            columns=[_text(item.get("name")) for item in no_comment_columns][:20],
        )
        needs.append({
            "judgment": JUDGMENT_SEMANTIC,
            "why": "有字段没有注释：属性语义要靠样本取值与项目知识补，不能按字段名硬编",
        })
    if columns and all(not _meaningful_comment(column) for column in columns):
        add(
            "A_COMMENT_NO_SEMANTIC_GAIN",
            "字段注释与字段名同义，没有语义增益（要靠样本与知识补语义）",
        )
        if not no_comment_columns:
            needs.append({
                "judgment": JUDGMENT_SEMANTIC,
                "why": "注释与字段名同义：属性语义要靠样本取值与项目知识补",
            })
    median_columns = int(column_stats.get("median_columns") or 0)
    wide_limit = max(
        int(limits["wide_absolute"]),
        int(round(median_columns * float(limits["wide_median_multiple"]))),
    )
    if column_count >= wide_limit and column_count > 0:
        add(
            "A_WIDE_TABLE",
            f"{column_count} 列（本数据源中位 {median_columns} 列，宽表判据 ≥{wide_limit}）：大概率要拆对象或分层",
            column_count=column_count,
            wide_limit=wide_limit,
        )
        needs.append({
            "judgment": JUDGMENT_SPLIT,
            "why": f"{column_count} 列远高于本数据源中位数（{median_columns}）：判断是一个对象 + 若干子对象/明细，还是拆成事实与维度",
        })
    long_text_columns = [column for column in columns if _is_long_text(column)]
    if long_text_columns:
        add(
            "A_LONG_TEXT_COLUMN",
            f"{len(long_text_columns)} 个长文本列：必须在写入前逐条处置（采纳/暂缓/拒绝）",
            columns=[_text(item.get("name")) for item in long_text_columns][:20],
        )
        needs.append({
            "judgment": JUDGMENT_TEXT,
            "why": "存在长文本列：逐列给出采纳（结构化维度）/暂缓/拒绝的结论并留痕",
        })
    if key in cluster_tables:
        add(
            "A_FIELD_OVERLAP_CLUSTER",
            "与其它表存在大面积字段重叠：典型的「多表描述同一实体」合并候选",
        )
        needs.append({
            "judgment": JUDGMENT_MERGE,
            "why": "字段重叠成簇：判断是否需要合并成一个对象（重叠率与共同字段见 overlap_clusters）",
        })
    if _looks_like_code_table(columns, table, limits):
        add(
            "A_CODE_TABLE",
            "疑似码表（列少、<x>_code/<x>_name 成对、不被外键引用）：通常应内嵌为属性而不是建对象",
        )
        needs.append({
            "judgment": JUDGMENT_EMBED,
            "why": "疑似码表：先判内嵌（属性取值域）还是独立对象（有独立业务行为时）",
        })
    # ── 身份与关系形态（2026-11-01 新增：把"结构缺陷"变成确定性信号） ──
    # 业务编码当身份：编码可变时关系端点会失配；只提示，不替模型换键。
    if has_pk:
        code_identity_columns = _business_code_identity_columns(columns)
        if code_identity_columns:
            code_identity_names = [item["column"] for item in code_identity_columns]
            add(
                "A_IDENTITY_BUSINESS_CODE",
                "主键是业务编码（" + "、".join(code_identity_names[:5]) + "）："
                "编码被重编/合并/回收时，已物化的关系端点会失配；"
                "建议身份改用稳定列组合，业务编码降为普通属性",
                columns=code_identity_names[:20],
                uniqueness_evidence=sorted(
                    {item["uniqueness_evidence"] for item in code_identity_columns}
                ),
            )
            needs.append({
                "judgment": JUDGMENT_IDENTITY,
                "why": "身份来自业务编码：确认该编码在业务上是否不可变；可能变更时改用 hash_v1(稳定列组合)，编码只作业务标识",
            })
    # 疑似连接表：两端是多对多，别拆成两条单值外键。
    bridge_shape = _bridge_table_shape(columns, table, limits)
    if bridge_shape:
        strict = bool(bridge_shape.get("strict_junction"))
        detail = (
            "每列都是键且都落到目标列"
            if strict
            else "按列名/列数判断，未验证每列都落到目标列"
        )
        decision_hint = (
            "；纯连接表建议**不建业务对象**（对象决策写 relationship_evidence_only），"
            "由两端对象之间一条 many_to_many 两跳关系承载；只有它还承载状态/时间/金额等"
            "业务属性时才建成事实对象"
            if strict
            else ""
        )
        add(
            "A_BRIDGE_TABLE",
            ("高置信连接表" if strict else "疑似连接表")
            + "（指向 "
            + "、".join(bridge_shape["linked_tables"][:5])
            + "，"
            + detail
            + "）：两端是多对多；不要拆成两条单值外键"
            + decision_hint,
            **bridge_shape,
        )
        needs.append({
            "judgment": JUDGMENT_RELATION,
            "why": "疑似连接表：确认两端基数（many_to_many）；连接表带状态/角色/金额等业务属性时建成事实对象，否则两跳 join",
        })
    # 同一主体按角色拆表：**数据源级主体表组**优先（不依赖字段重叠簇），重叠簇作补充。
    if subject_group_tables:
        group_text = "、".join(list(subject_group_tables)[:5])
        add(
            "A_MULTI_SUBJECT_SPLIT",
            "与同源表 " + group_text + " 共享 ≥2 个主体标识字段（姓名/手机/邮箱/证件）："
            "疑似同一现实主体按角色拆成多张表。拆之前必须能说明身份差异——"
            "**只有满足「独立身份 / 独立生命周期 / 独立维护流程 / 被独立引用」中的 ≥2 条才拆对象**，"
            "否则合并成「一个主体对象 + 角色关系/关联对象」；"
            "`role_type` 之类的单值枚举装不下多角色时，必须改成角色关系，不能硬塞单值",
            group_tables=list(subject_group_tables)[:10],
            evidence="shared_subject_identity_fields",
        )
        needs.append({
            "judgment": JUDGMENT_MERGE,
            "why": "疑似同一主体拆表：按四条硬条件判断（独立身份/生命周期/维护流程/被独立引用），"
            "满足 ≥2 条才拆；否则合并成统一主体 + 角色关系（多角色用关系/关联对象，不用单值枚举）",
        })
    elif key in cluster_tables:
        shared_subject_fields = sorted(
            name
            for name in {
                field
                for other in cluster_tables
                if other != key and other[0] == key[0]
                for field in (field_universe.get(other) or set())
            }
            & names
            if SUBJECT_IDENTITY_FIELD_PATTERN.match(_text(name))
        )
        if shared_subject_fields:
            add(
                "A_MULTI_SUBJECT_SPLIT",
                "与簇内其它表共享主体标识字段（" + "、".join(shared_subject_fields[:5]) + "）："
                "疑似同一现实主体按角色拆成多张表；先按四条硬条件判断要不要拆，"
                "否则合并成「一个主体对象 + 角色关系/关联对象」",
                shared_fields=shared_subject_fields[:20],
                evidence="overlap_cluster",
            )
            needs.append({
                "judgment": JUDGMENT_MERGE,
                "why": "疑似同一主体拆表：判断是否合并为统一主体对象 + 角色关系（多角色用关系/关联对象，不要用单值枚举）",
            })
    if _has_self_reference(table):
        add("A_SELF_REFERENCE", "存在自引用父键：层级结构（要不要建父子关系）")
    if not _as_list(table.get("foreign_keys")) and key not in referenced_tables:
        # 命名线索与直映射的隐式外键推断**同一套后缀**（`_id/_code/_no/_key/_ref`）：
        # 此前预扫只看 `_id`，而直映射能认 `_code/_no/_ref`，于是同一张表
        # 预扫报"与任何表都没有外键关系"、直映射却给出了关系候选（真机 identity_fk 实测）。
        implied_columns = sorted(
            name for name in names
            if not _is_primary_key_column(columns, name)
            and name.lower() not in {"id", "uuid", "rid"}
            # 平台合成列（`__datagov_row_key` / `__datagov_join_*`）不是业务字段：
            # `__datagov_row_key` 以 `_key` 结尾，不排除就会被误判成"像外键的列"。
            and not name.startswith("__datagov_")
            and any(name.lower().endswith(suffix) for suffix in IMPLIED_FK_SUFFIXES)
        )
        if implied_columns:
            add(
                "A_RELATION_INFERRED_BY_NAME",
                "没有声明外键，但 "
                + str(len(implied_columns))
                + " 个列名像外键（如 "
                + "、".join(implied_columns[:3])
                + "）：不能凭列名连边，要用值重叠确认目标表与目标列",
                candidate_relation_columns=implied_columns[:20],
            )
            # `*_code` 这类列在真实库里大多是业务编码（`warehouse_code` 是仓库编码不是外键），
            # 全推进"需要 AI 判断"会让 mechanical 表大幅膨胀——所以只把 **`*_id`（强线索）**
            # 加进 needs；`_code/_no/_key/_ref` 只报信号，让直映射的低置信候选去承接。
            strong_implied = [
                name for name in implied_columns if name.lower().endswith("_id")
            ]
            if strong_implied:
                needs.append({
                    "judgment": JUDGMENT_RELATION,
                    "why": f"有 {len(strong_implied)} 个 `*_id` 列但没有声明外键："
                    "关系要语义判断 + 值重叠提名，不能凭表名连边",
                })
        else:
            add(
                "A_NO_RELATION_EVIDENCE",
                "与任何表都没有外键关系，列名也没有外键线索：先确认它是不是独立来源",
            )

    # ── 处置建议 ─────────────────────────────────────────────────────
    # 排除候选必须**有结构佐证**：只有"名字像技术表"这一条不足以断言它是技术表。
    # 真机 409（100 表 / 8070 字段）：8 张 `log_` 表——承运商、司机、运输车辆、运输路线、
    # 发运单、发运单行、报关单、运费结算单——**全都有表注释、71~125 列、还有 1~4 个外键**，
    # 仅因前缀命中 `log_` 就被判 `technical_ignore`；建模 Agent 直接把这 8 条提案顶回来问人
    # （"仅因表名前缀命中 log_ 被判技术表——这是误判"）。12 条忽略里 8 条假阳性，
    # "一屏批量定稿"的收益会被逐条复核吃掉。
    # 口径：名字信号（WEAK_EXCLUDE_CODES）降级为**待裁决**；有结构理由（无注释/少列无键）才提议排除。
    structural_excludes = [item for item in exclude_reasons if item["code"] not in WEAK_EXCLUDE_CODES]
    weak_excludes = [item for item in exclude_reasons if item["code"] in WEAK_EXCLUDE_CODES]
    if structural_excludes:
        disposition = DISPOSITION_EXCLUDE
        needs = [{
            "judgment": JUDGMENT_EXCLUDE,
            "why": "命中排除候选判据：" + "；".join(
                item["message"] for item in [*structural_excludes, *weak_excludes]
            ),
        }, *needs]
    elif weak_excludes:
        # 名字像技术表但结构没有佐证 → 不替人拍板，交裁决（归到 needs_ai）
        disposition = DISPOSITION_AI
        needs = [{
            "judgment": JUDGMENT_EXCLUDE,
            "why": (
                "表名像技术表（" + "；".join(item["message"] for item in weak_excludes) + "），"
                f"但结构上没有佐证（表注释「{_text(table.get('table_comment')) or '无'}」、"
                f"{column_count} 列、外键 {len(_as_list(table.get('foreign_keys')))} 条）："
                "请确认是技术表还是业务表，再决定是否排除"
            ),
        }, *needs]
    elif needs:
        disposition = DISPOSITION_AI
    else:
        disposition = DISPOSITION_MECHANICAL

    return {
        "datasource_id": datasource_id,
        "datasource_name": _text(table.get("datasource_name")),
        "table_name": table_name,
        "table_comment": _text(table.get("table_comment")),
        "column_count": column_count,
        "business_column_count": len(business_columns),
        "has_primary_key": has_pk,
        "foreign_key_count": len(_as_list(table.get("foreign_keys"))),
        "disposition": disposition,
        "exclude_reasons": exclude_reasons,
        "signals": signals,
        "needs": needs,
        "field_names_sample": sorted(names)[:20],
        # 字段摘要：让"判断对象边界/属性归属"不必再去逐表翻 schema（实测里那块花了 91 次 read_file）。
        # **只给需要判断的表**：机械可直映的表由确定性生成直接出草稿，给摘要纯属撑大返回
        # （真机实测：100 张表全带摘要 = 0.58MB，会被 offload 成文件、反而把模型推回 read_file）。
        "field_digest": (
            build_field_digest(columns)
            if disposition in digest_dispositions
            else None
        ),
    }


def _has_primary_key(columns: Sequence[Mapping[str, Any]]) -> bool:
    return any(bool(column.get("primary_key")) for column in columns)


def _is_primary_key_column(columns: Sequence[Mapping[str, Any]], name: str) -> bool:
    return any(
        _text(column.get("name")) == name and bool(column.get("primary_key"))
        for column in columns
    )


def _looks_like_code_table(
    columns: Sequence[Mapping[str, Any]], table: Mapping[str, Any], limits: Mapping[str, Any]
) -> bool:
    """码表判据看**业务字段**数量：真实字典表常带一整套系统字段（id/created_at/…），
    按总列数判会把它们全漏掉（真机实测：21 列的 dict_* 表一张都没被标出来）。"""
    business_names = {
        _text(column.get("name")).lower()
        for column in columns
        if _text(column.get("name")) and not _is_system_field(_text(column.get("name")))
    }
    if len(business_names) > int(limits["code_table_max_columns"]):
        return False
    try:
        row_count = int(table.get("row_count") or 0)
    except (TypeError, ValueError):
        row_count = 0
    if row_count and row_count > int(limits["code_table_max_rows"]):
        return False
    has_pair = any(
        f"{base}_code" in business_names and f"{base}_name" in business_names
        for base in ("item", "status", "type", "level", "kind", "category", "dict", "code")
    )
    looks_like_dict_name = bool(re.search(
        r"(^|_)(dict|code|type|status|category|level)s?($|_)", _text(table.get("table_name")), re.I
    ))
    # 名字像字典表时，还要真的"字段少且没有业务主体结构"才算——否则会把业务表按名字误判
    return bool(has_pair or (looks_like_dict_name and len(business_names) <= 4))


def _business_code_identity_columns(
    columns: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """主键列里像"业务编码"的那些，并带唯一性证据来源。

    平台没有"编码不可变"的声明位，也没有比对全部行是否唯一（那是 identity audit
    在做的事），所以这里只做**信号**：把"身份可能建在可变业务码上"这个事实算出来。
    ``uniqueness_evidence`` 明确写清证据性质——``declared_primary_key`` 表示有声明
    主键（唯一性由来源 DDL 背书），没有更弱的证据来源，避免把"字段名像主键"当成证明。
    """

    hits: list[dict[str, str]] = []
    for column in columns:
        if not column.get("primary_key"):
            continue
        name = _text(column.get("name"))
        if not name:
            continue
        comment = f"{_text(column.get('comment'))}{_text(column.get('display_name'))}"
        if BUSINESS_CODE_IDENTITY_PATTERN.search(name) or any(
            token in comment for token in BUSINESS_CODE_COMMENT_TOKENS
        ):
            hits.append(
                {"column": name, "uniqueness_evidence": "declared_primary_key"}
            )
    return hits


def _bridge_key_evidence(
    columns: Sequence[Mapping[str, Any]],
    table: Mapping[str, Any],
) -> dict[str, Any]:
    """连接表的「每列都是键」证据（对齐 auto-ontology 的 junction 双检查）。

    auto-ontology 的判据是：表里**每一列都是键**（声明 FK 或语义 FK）、至少两个键、
    **每个键真落到目标列**，并且「键数 = 列数」同时成立。这里换成我们有的元数据做
    同样的确定性检查：

    - 声明 FK：`column` / `referenced_table` / `referenced_column` 三者齐全才算
      "真落到目标列"（缺目标列的声明只能证明"有引用意图"，证不到落点）；
    - 命名模式键（`*_id` / `*_code` / `*_no` / `*_key` / `*_ref`）：只能证明"像键"，
      证不到目标列，所以计入 ``key_columns`` 但不计入 ``resolved_key_columns``；
    - ``strict_junction`` 只在"每列都是键 + 键数=列数 + ≥2 个键真落到目标列"时为真。

    刻意保守：宁可不报，也不把"两列恰好叫 *_code"当成连接表证据。
    """

    foreign_keys = [_as_mapping(item) for item in _as_list(table.get("foreign_keys"))]
    declared_keys: set[str] = set()
    resolved_keys: set[str] = set()
    targets: set[str] = set()
    for item in foreign_keys:
        column = _text(
            item.get("column") or item.get("name") or item.get("source_field")
        ).lower()
        target_table = _text(item.get("referenced_table") or item.get("table"))
        target_column = _text(
            item.get("referenced_column")
            or item.get("referenced_field")
            or item.get("target_field")
        )
        if column:
            declared_keys.add(column)
        if target_table:
            targets.add(target_table)
        if column and target_table and target_column:
            resolved_keys.add(column)

    business = [
        column
        for column in columns
        if not _is_system_field(_text(column.get("name")))
        and not column.get("primary_key")
    ]
    business_names = {
        _text(column.get("name")).lower()
        for column in business
        if _text(column.get("name"))
    }
    naming_keys = {
        name for name in business_names if IDENTITY_FIELD_PATTERN.search(name)
    }
    key_columns = declared_keys | naming_keys
    every_column_is_key = bool(business_names) and business_names.issubset(key_columns)
    keys_equal_columns = bool(business_names) and len(
        key_columns & business_names
    ) == len(business_names)
    # "每个键都落到目标列"：声明的键必须全部有目标列，且至少两个
    every_declared_key_resolved = bool(declared_keys) and declared_keys.issubset(
        resolved_keys
    )
    strict_junction = (
        len(targets) >= 2
        and every_column_is_key
        and keys_equal_columns
        and len(resolved_keys) >= 2
        and every_declared_key_resolved
    )
    return {
        "linked_tables": sorted(targets),
        "business_column_count": len(business),
        "business_columns": [_text(column.get("name")) for column in business][:20],
        "key_columns": sorted(key_columns & business_names),
        "resolved_key_columns": sorted(resolved_keys),
        "every_column_is_key": every_column_is_key,
        "strict_junction": strict_junction,
        # 对象边界决策建议：纯连接表**不建业务对象**，由两端对象之间的一条
        # many_to_many 两跳关系承载（对齐写门禁 object_decisions 的
        # `relationship_evidence_only`）。只有它自己还承载状态/时间/金额等业务属性时，
        # 才应该建成事实对象——那种情况 `business_column_count` 会明显更大。
        "recommended_object_decision": (
            "relationship_evidence_only" if strict_junction else ""
        ),
    }


def _bridge_table_shape(
    columns: Sequence[Mapping[str, Any]],
    table: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> dict[str, Any] | None:
    """疑似连接表：指向 ≥2 张不同表、业务列少、没有金额/数量类度量列。

    这种表是多对多的物理承载。若把它拆成两条单值外键（两条 many_to_one），
    "一个主体对多行"的事实就丢了——这正是"通知只能发给一个班""教师只能带一个班"
    这类结构缺陷的来源。

    返回值带 ``strict_junction``：为真表示"每列都是键且都落到目标列"（高置信），
    为假表示只按列名/列数判断（提示级）。
    """

    evidence = _bridge_key_evidence(columns, table)
    if len(evidence["linked_tables"]) < 2:
        return None
    if evidence["business_column_count"] > int(limits["bridge_max_columns"]):
        return None
    measure_columns = [
        name
        for name in evidence["business_columns"]
        if MEASURE_FIELD_PATTERN.search(name)
    ]
    if measure_columns:
        return None
    return evidence


#: 主体标识字段的中文线索（列名常是英文，中文名/注释里才有"姓名/手机"）。
SUBJECT_IDENTITY_TOKENS_ZH = ("姓名", "手机", "电话", "邮箱", "身份证", "证件号", "监护人", "联系人")


def _subject_identity_fields(columns: Sequence[Mapping[str, Any]]) -> set[str]:
    """一张表的「主体标识字段」集合（姓名 / 手机 / 邮箱 / 证件）。

    这些字段同时出现在多张表里，才是"同一现实主体被拆成多张角色表"的强信号；
    只看表名（*_user / *_staff）会漏掉 parent/teacher 这种命名。
    """

    fields: set[str] = set()
    for column in columns:
        name = _text(column.get("name")).lower()
        if name and SUBJECT_IDENTITY_FIELD_PATTERN.match(name):
            fields.add(name)
            continue
        description = f"{_text(column.get('display_name'))}{_text(column.get('comment'))}"
        if name and any(token in description for token in SUBJECT_IDENTITY_TOKENS_ZH):
            fields.add(name)
    return fields


def _subject_groups(
    tables: Sequence[Mapping[str, Any]],
) -> dict[tuple[int, str], list[str]]:
    """按数据源找「疑似同一主体的多张表」：两表共享 ≥2 个主体标识字段即连边，取连通分量。

    不依赖字段重叠簇（`A_FIELD_OVERLAP_CLUSTER` 要求交集 ≥3 且加权比例达标）：
    parent_user / teacher_user 这类表往往只有姓名+手机两列重叠，用簇判据会漏。
    """

    by_source: dict[int, list[tuple[str, set[str]]]] = {}
    for table in tables:
        datasource_id = int(table.get("datasource_id") or 0)
        table_name = _text(table.get("table_name"))
        if not table_name:
            continue
        by_source.setdefault(datasource_id, []).append(
            (table_name, _subject_identity_fields(_as_list(table.get("columns"))))
        )

    groups: dict[tuple[int, str], list[str]] = {}
    for datasource_id, items in by_source.items():
        if len(items) < 2:
            continue
        adjacency: dict[str, set[str]] = {name: set() for name, _ in items}
        for index in range(len(items)):
            left_name, left_fields = items[index]
            if not left_fields:
                continue
            for other_index in range(index + 1, len(items)):
                right_name, right_fields = items[other_index]
                if not right_fields:
                    continue
                if len(left_fields & right_fields) >= 2:
                    adjacency[left_name].add(right_name)
                    adjacency[right_name].add(left_name)
        seen: set[str] = set()
        for name, _fields in items:
            if name in seen:
                continue
            stack = [name]
            component: list[str] = []
            while stack:
                node = stack.pop()
                if node in seen:
                    continue
                seen.add(node)
                component.append(node)
                stack.extend(sorted(adjacency[node] - seen))
            if len(component) < 2:
                continue
            for node in component:
                groups[(datasource_id, node)] = sorted(
                    other for other in component if other != node
                )
    return groups


def _has_self_reference(table: Mapping[str, Any]) -> bool:
    table_name = _text(table.get("table_name"))
    for item in _as_list(table.get("foreign_keys")):
        item = _as_mapping(item)
        if _text(item.get("referenced_table")) == table_name:
            return True
    return False


def build_scan_report(
    tables: Sequence[Mapping[str, Any]],
    *,
    thresholds: Mapping[str, Any] | None = None,
    max_tables: int = 0,
    truncated: bool = False,
) -> dict[str, Any]:
    """**纯函数**：把表元数据折算成"从哪下手"的扫描报告（不连库、不写任何东西）。"""
    limits = {**DEFAULT_THRESHOLDS, **_as_mapping(thresholds)}
    datasource_names: dict[int, str] = {}
    column_counts: list[int] = []
    field_universe: dict[tuple[int, str], set[str]] = {}
    for table in tables:
        datasource_id = int(table.get("datasource_id") or 0)
        datasource_names.setdefault(datasource_id, _text(table.get("datasource_name")) or f"datasource:{datasource_id}")
        columns = [_slim_column(item) for item in _as_list(table.get("columns"))]
        column_counts.append(len(columns))
        field_universe[(datasource_id, _text(table.get("table_name")))] = {
            _text(column.get("name")) for column in columns if _text(column.get("name"))
        }

    column_stats = {
        "min_columns": min(column_counts) if column_counts else 0,
        "median_columns": _median(column_counts),
        "p90_columns": _percentile(column_counts, 0.9),
        "max_columns": max(column_counts) if column_counts else 0,
    }

    referenced: set[tuple[int, str]] = set()
    for table in tables:
        datasource_id = int(table.get("datasource_id") or 0)
        for item in _as_list(table.get("foreign_keys")):
            referenced_table = _text(_as_mapping(item).get("referenced_table"))
            if referenced_table:
                referenced.add((datasource_id, referenced_table))

    clusters = build_overlap_clusters(tables, thresholds=limits)
    cluster_tables = {
        (int(cluster["datasource_id"]), _text(name))
        for cluster in clusters
        for name in cluster["tables"]
    }
    # 数据源级「主体表组」：同源多表共享 ≥2 个主体标识字段（不依赖重叠簇）。
    subject_groups = _subject_groups(tables)

    table_plans: list[dict[str, Any]] = []
    for table in tables:
        table_plans.append(
            classify_table(
                table,
                column_stats=column_stats,
                referenced_tables=referenced,
                field_universe=field_universe,
                cluster_tables=cluster_tables,
                subject_group_tables=subject_groups.get(
                    (int(table.get("datasource_id") or 0), _text(table.get("table_name"))),
                    (),
                ),
                thresholds=limits,
            )
        )

    anomalies: list[dict[str, Any]] = []
    for plan in table_plans:
        for signal in plan["signals"]:
            anomalies.append({
                "code": signal["code"],
                "message": signal["message"],
                "datasource_id": plan["datasource_id"],
                "table_name": plan["table_name"],
                **{key: value for key, value in signal.items() if key not in ("code", "message")},
            })

    anomaly_counts: dict[str, int] = {}
    for item in anomalies:
        anomaly_counts[item["code"]] = anomaly_counts.get(item["code"], 0) + 1

    judgment_counts: dict[str, int] = {}
    for plan in table_plans:
        for need in plan["needs"]:
            judgment_counts[need["judgment"]] = judgment_counts.get(need["judgment"], 0) + 1

    exclude = [plan for plan in table_plans if plan["disposition"] == DISPOSITION_EXCLUDE]
    mechanical = [plan for plan in table_plans if plan["disposition"] == DISPOSITION_MECHANICAL]
    needs_ai = [plan for plan in table_plans if plan["disposition"] == DISPOSITION_AI]

    return {
        "success": True,
        "engine": SCAN_VERSION,
        "thresholds": {key: limits[key] for key in sorted(limits)},
        # 建模决策清单：与画布 AI 建议**同一份契约**（见 `services/modeling_decisions.py`），
        # 扫描是它的第一个生产者（确定性、零 LLM）；建议作为第二个生产者按同一契约合并。
        "decisions": build_decision_list({"table_plans": table_plans})["decisions"],
        "datasource_summaries": [
            {
                "datasource_id": datasource_id,
                "datasource_name": name,
                "table_count": sum(1 for plan in table_plans if plan["datasource_id"] == datasource_id),
                "column_total": sum(plan["column_count"] for plan in table_plans if plan["datasource_id"] == datasource_id),
            }
            for datasource_id, name in sorted(datasource_names.items())
        ],
        "column_stats": column_stats,
        # 结构汇总（**只给计数，不给明细**）：2026-11-02 真机（project 654 / MySQL ds 760：
        # 100 表 / 8071 字段 / 184 外键）里模型断言"全库没有任何已声明外键"——误判。
        # 平台 `/sources/760/tables` 实际有 79 张表、184 条外键，但预扫摘要里没有外键计数，
        # 模型只能从逐表读到的散点去推，于是推成"没有关系"。这里把全库外键事实一次给清：
        # table_count / column_count / tables_with_foreign_keys / foreign_key_count。
        # 结构明细（表名→外键目标、列数、主键）走 fetch_schemas(mode="index")，本工具不重复承载。
        "structure_summary": {
            "table_count": len(table_plans),
            "column_count": sum(column_counts),
            "tables_with_foreign_keys": sum(
                1 for table in tables if _as_list(table.get("foreign_keys"))
            ),
            "foreign_key_count": sum(
                len(_as_list(table.get("foreign_keys"))) for table in tables
            ),
        },
        # 排除只是**候选**：范围是契约，确认后才生效；本扫描不改任何范围
        "scope_proposal": {
            "exclude_candidates": [
                {
                    "datasource_id": plan["datasource_id"],
                    "table_name": plan["table_name"],
                    "table_comment": plan["table_comment"],
                    "column_count": plan["column_count"],
                    "reasons": plan["exclude_reasons"],
                }
                for plan in exclude
            ],
            "note": "排除候选只提案：范围变更必须由用户/主 Agent 确认后单独执行，本扫描不修改建模范围。",
        },
        "overlap_clusters": clusters,
        "table_plans": table_plans,
        "anomalies": anomalies,
        "summary": {
            "table_count": len(table_plans),
            "exclude_candidate_count": len(exclude),
            "mechanical_ready_count": len(mechanical),
            "needs_ai_count": len(needs_ai),
            "mechanical_ready_columns": sum(plan["column_count"] for plan in mechanical),
            "needs_ai_columns": sum(plan["column_count"] for plan in needs_ai),
            "anomaly_counts": anomaly_counts,
            "judgment_counts": judgment_counts,
            "truncated": bool(truncated),
            "max_tables": int(max_tables or 0),
        },
    }


STRUCTURE_REVIEW_NOTE = (
    "只读体检结论：不会阻断直映；建议在确认弹框里逐条处置——"
    "业务编码身份改稳定键、连接表按 many_to_many 表达、同一主体合并统一主体、敏感域独立对象。"
)


def summarize_structure_review(
    report: Mapping[str, Any], *, max_tables: int = 50
) -> dict[str, Any]:
    """把扫描报告压成「结构体检」摘要（直映提案与提交回执复用同一份）。

    只保留结构类信号（``A_*``）；排除候选（``X_*``）属于建模范围提案，另有
    ``scope_proposal`` 承载，混进来会让"结构风险"和"要不要建"两件事互相干扰。
    """

    by_table: dict[str, list[dict[str, str]]] = {}
    for anomaly in _as_list(report.get("anomalies")):
        item = _as_mapping(anomaly)
        code = _text(item.get("code"))
        if not code or code.startswith("X_"):
            continue
        table = _text(item.get("table_name"))
        if not table:
            continue
        signal: dict[str, Any] = {
            "code": code,
            "message": _text(item.get("message")),
        }
        # 保留消费方要用的结构化附加字段（否则"桥表建议不建对象"这条结论到不了提案层）。
        for key in (
            "strict_junction",
            "linked_tables",
            "key_columns",
            "recommended_object_decision",
        ):
            if key in item:
                signal[key] = item[key]
        by_table.setdefault(table, []).append(signal)
    risk_tables = [
        {"table_name": table, "signals": signals}
        for table, signals in sorted(by_table.items())
    ]
    signal_counts: dict[str, int] = {}
    for signals in by_table.values():
        for signal in signals:
            signal_counts[signal["code"]] = signal_counts.get(signal["code"], 0) + 1
    return {
        "engine": _text(report.get("engine")),
        "risk_table_count": len(risk_tables),
        "signal_counts": signal_counts,
        "risk_tables": risk_tables[:max_tables],
        "truncated": len(risk_tables) > max_tables,
        "note": STRUCTURE_REVIEW_NOTE,
    }


def structure_risk_codes_by_table(report: Mapping[str, Any]) -> dict[str, list[str]]:
    """表名（小写）→ 结构风险 code 列表；供提交时写进对象边界决策理由。"""

    codes: dict[str, list[str]] = {}
    for anomaly in _as_list(report.get("anomalies")):
        item = _as_mapping(anomaly)
        code = _text(item.get("code"))
        table = _text(item.get("table_name"))
        if not code or code.startswith("X_") or not table:
            continue
        bucket = codes.setdefault(table.lower(), [])
        if code not in bucket:
            bucket.append(code)
    return codes


async def load_scan_tables(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Sequence[int] = (),
    table_names: Sequence[str] = (),
    max_tables: int = 0,
) -> tuple[list[dict[str, Any]], bool]:
    """读表元数据（只取判据需要的字段，丢掉取值画像）。返回 (tables, truncated)。"""
    from app.models import DataSource, TableSchema

    query = (
        select(TableSchema, DataSource)
        .join(DataSource, DataSource.id == TableSchema.data_source_id)
        .where(DataSource.project_id == int(project_id))
    )
    wanted = [int(item) for item in (datasource_ids or []) if int(item or 0) > 0]
    if wanted:
        query = query.where(TableSchema.data_source_id.in_(wanted))
    wanted_names = [_text(item) for item in (table_names or []) if _text(item)]
    if wanted_names:
        query = query.where(TableSchema.table_name.in_(wanted_names))
    query = query.order_by(TableSchema.data_source_id, TableSchema.table_name)
    rows = (await db.execute(query)).all()
    truncated = bool(max_tables) and len(rows) > int(max_tables)
    if truncated:
        rows = rows[: int(max_tables)]

    from services.api_sources.identity import is_api_source_type
    from services.api_sources.modeling_evidence import api_identity, ready_bindings

    api_ids = {ds.id for _, ds in rows if is_api_source_type(getattr(ds, "type", None))}
    bindings = await ready_bindings(db, project_id, api_ids)

    def _table_facts(schema: Any, datasource: Any) -> dict[str, Any]:
        metadata = schema.semantic_metadata if isinstance(schema.semantic_metadata, dict) else {}
        # 身份口径统一走 table_identity：用户确认业务键 > 表级声明主键 > 列级标记。
        # 只读表级 primary_key 会漏掉"用户在页面/对话里确认的业务键"。
        from services.table_identity import resolve_table_identity

        config = datasource.config if isinstance(getattr(datasource, "config", None), dict) else {}
        columns = [_slim_column(item) for item in _as_list(schema.columns)]
        if datasource.id in api_ids:
            binding = bindings.get((datasource.id, schema.table_ref or schema.table_name), {})
            identity = api_identity(schema, binding, config)
            for column in columns:
                column["primary_key"] = column["name"] in identity["fields"]
        else:
            identity = resolve_table_identity(schema, config=config)
        return {
            "datasource_id": int(datasource.id),
            "datasource_name": _text(datasource.name),
            "table_name": _text(schema.table_name),
            "table_comment": _text(schema.table_comment),
            "row_count": schema.row_count,
            "columns": columns,
            "foreign_keys": _as_list(schema.foreign_keys),
            # ── 2026-11-01 接线：把落库时被丢掉的结构事实带回判据 ──
            # 来源对象种类：table / partitioned_table / view / materialized_view。
            # 实测本机库 4688 张表里只有 21 张有该标记（连接器 2026-10-10 才写），
            # 其余是"未知"——所以信号必须区分"确认是视图"与"没有标记"，不能默认当表。
            "source_object_kind": _text(metadata.get("source_object_kind")).lower(),
            # 表级身份字段（可能是复合）：口径来自统一解析，含用户确认的业务键。
            "declared_primary_keys": identity["fields"],
            "identity_source": identity["source"],
            "identity_excluded": identity["excluded"],
            # 索引只取数量：实测全库 indexes 都是空数组，拿它判唯一键会得出"全都无唯一键"的错误结论。
            "declared_index_count": len(_as_list(schema.indexes)),
        }

    tables = [_table_facts(schema, datasource) for schema, datasource in rows]
    return tables, truncated


def _slim_identity_readiness(item: Mapping[str, Any]) -> dict[str, Any]:
    """把身份就绪结论压成判据要用的最小形状（候选键 + 口径）。"""

    candidates: list[dict[str, Any]] = []
    for candidate in _as_list(item.get("candidates"))[:5]:
        if not isinstance(candidate, Mapping):
            continue
        columns = [_text(value) for value in _as_list(candidate.get("columns")) if _text(value)]
        if not columns:
            continue
        candidates.append(
            {
                "columns": columns,
                "kind": _text(candidate.get("kind") or candidate.get("strategy")),
                "unique_rate": candidate.get("unique_rate"),
                "source": _text(candidate.get("source")),
            }
        )
    return {
        "conclusion": _text(item.get("conclusion")),
        "candidates": candidates,
        "declared_primary_key": [
            _text(value) for value in _as_list(item.get("primary_key")) if _text(value)
        ],
        # 采样型来源（在线库/API）只有"样本内唯一"，不能当全量结论。
        "sampled_source": bool(item.get("sampled_source")),
    }


async def _attach_identity_readiness(
    db: AsyncSession,
    *,
    project_id: int,
    tables: Sequence[dict[str, Any]],
) -> dict[str, int]:
    """给"没有声明主键"的表补身份就绪结论（候选键）。

    只在**确实缺主键**的数据源上跑：文件型做全量扫描成本高，有声明主键的源不需要。
    失败只记日志、不阻断扫描——预扫是证据，不是门禁。
    """

    datasources_without_pk = sorted(
        {
            int(table["datasource_id"])
            for table in tables
            if not table.get("declared_primary_keys")
            and not any(bool(column.get("primary_key")) for column in table.get("columns") or [])
        }
    )
    if not datasources_without_pk:
        return {"scanned_datasources": 0, "annotated_tables": 0, "failed_datasources": 0}

    from services.source_identity_readiness import build_identity_readiness

    by_table: dict[tuple[int, str], dict[str, Any]] = {}
    failed = 0
    for datasource_id in datasources_without_pk:
        try:
            readiness = await build_identity_readiness(
                db, project_id=int(project_id), datasource_id=datasource_id, scan=True
            )
        except Exception as exc:  # noqa: BLE001 - 单个源失败不阻断扫描
            logger.warning(
                "身份就绪扫描失败 datasource_id=%s: %s", datasource_id, type(exc).__name__
            )
            failed += 1
            continue
        for item in _as_list(readiness.get("tables")):
            if not isinstance(item, Mapping):
                continue
            table_name = _text(item.get("table_name"))
            if table_name:
                by_table[(datasource_id, table_name)] = dict(item)

    annotated = 0
    for table in tables:
        record = by_table.get((int(table["datasource_id"]), _text(table["table_name"])))
        if not record:
            continue
        table["identity_readiness"] = _slim_identity_readiness(record)
        annotated += 1
    return {
        "scanned_datasources": len(datasources_without_pk),
        "annotated_tables": annotated,
        "failed_datasources": failed,
    }


async def run_prescan(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Sequence[int] = (),
    max_tables: int = 0,
    thresholds: Mapping[str, Any] | None = None,
    include_identity_readiness: bool = True,
) -> dict[str, Any]:
    """只读扫描：读元数据 → 出报告。

    ``include_identity_readiness``：是否对"缺主键"的数据源补一次身份就绪结论
    （候选键）。默认开——没有它就只会说"身份缺依据"，说了等于没说；文件型全量扫描
    的成本由"只扫缺主键的源"控制。
    """
    tables, truncated = await load_scan_tables(
        db, project_id=int(project_id), datasource_ids=datasource_ids, max_tables=max_tables
    )
    identity_summary: dict[str, int] = {
        "scanned_datasources": 0,
        "annotated_tables": 0,
        "failed_datasources": 0,
    }
    if include_identity_readiness and tables:
        identity_summary = await _attach_identity_readiness(
            db, project_id=int(project_id), tables=tables
        )
    report = build_scan_report(tables, thresholds=thresholds, max_tables=max_tables, truncated=truncated)
    report["project_id"] = int(project_id)
    report["identity_readiness"] = identity_summary
    if not tables:
        report["success"] = False
        report["error"] = "该项目还没有已识别结构的数据源：先接入数据源并识别结构，再扫描"
    return report


__all__ = [
    "DEFAULT_THRESHOLDS",
    "DISPOSITION_AI",
    "DISPOSITION_EXCLUDE",
    "DISPOSITION_MECHANICAL",
    "SCAN_VERSION",
    "build_overlap_clusters",
    "build_scan_report",
    "classify_table",
    "load_scan_tables",
    "overlap_ratio",
    "run_prescan",
]


