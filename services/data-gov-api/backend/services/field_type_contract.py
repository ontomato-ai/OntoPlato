"""Deterministic field type evidence shared by ingestion and governance gates."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from numbers import Integral, Real
from typing import Any, Iterable, Mapping


TYPE_EVIDENCE_CONTRACT = "field_type_evidence/v1"

# 值域标签里单个取值的最大字符数：长文本列的取值可达上千字符，标签只用来「看形状」，
# 不能把原始长文本再复制一份进证据（会把 detail=full 结果从 40KB 抬到上百 KB）。
VALUE_TAG_MAX_CHARS = 40
# 枚举值域最多内联多少个取值（超过只标价值观测截断，需要全量取值用抽样工具看）
VALUE_TAG_ENUM_VALUES = 16


def _bounded_tag_value(value: Any) -> Any:
    """标签里的取值统一做长度截断（长文本只保留开头）。"""
    if isinstance(value, str) and len(value) > VALUE_TAG_MAX_CHARS:
        return value[:VALUE_TAG_MAX_CHARS]
    return value


def _json_number(value: Decimal) -> Any:
    """Decimal → JSON 可序列化数值（整数保持整数，避免 1.0 这种噪声）。"""
    if value == value.to_integral_value():
        try:
            return int(value)
        except (OverflowError, ValueError):
            return float(value)
    return float(value)
SUPPORTED_GOVERNANCE_TYPES = frozenset(
    {"varchar", "text", "int", "bigint", "double", "decimal", "date", "timestamp", "boolean"}
)

# 来源字段契约问题的两个码（**不要再合并**，它们指向完全不同的用户动作）：
#   · SOURCE_FIELD_NOT_FOUND_CODE：映射写错了来源表/字段（改映射即可）；
#   · SOURCE_TYPE_EVIDENCE_MISSING_CODE：数据源结构识别没产出该字段的类型依据（重跑识别）。
# 2026-09-17 修：编译期曾把「来源字段根本找不到」也说成「缺少受治理的类型依据，请先重新执行
# 数据源结构识别」——真机项目 198 的 4 条留痕（af_reason.reason_id、table_bb6d4f05.main_order_id
# 等）其实是映射来源字段在数据源里不存在（两张表的字段被写反了），却把责任推给数据源结构识别，
# 用户既看不懂也无法据此整改。
SOURCE_FIELD_NOT_FOUND_CODE = "source_field_not_found"
SOURCE_TYPE_EVIDENCE_MISSING_CODE = "source_type_evidence_missing"
# 编译前来源修复判定「该字段在本数据源里已不存在」时的拒绝码：这不是编译失败，而是系统
# 确定性下线的结果（映射标记 `unresolved` 待确认），编译按 `inactive_mapping` 同口径跳过。
SOURCE_FIELD_RETIRED_CODE = "source_field_retired"


def source_field_contract_issue(
    *,
    datasource_type: Any,
    datasource_id: Any = None,
    requested_table_name: Any = "",
    requested_field_name: Any = "",
    resolved_table_name: Any = "",
    table_found: bool,
    column_found: bool,
    evidence: Any = None,
    mapping_key: Any = "",
    source_path: str = "source",
) -> dict[str, Any] | None:
    """把「来源字段定位 + 类型依据」判成一个面向用户的契约问题（纯函数，单一实现）。

    - 在线/关系型源按设计只缓存结构、实时采样，**不产出** ``field_type_evidence``，
      因此这里返回 ``None``（未知 ≠ 无效，不能报"缺依据"）。
    - 表/字段定位不到（**可证明**对不上）→ ``source_field_not_found``：这是映射自身的
      来源引用错误，用户改映射即可，不该让用户去重跑数据源结构识别。
    - 字段定位到但没有合规类型依据 → ``source_type_evidence_missing``：这才是数据源
      结构识别的缺口的，用户应重跑结构识别。
    """

    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    if str(datasource_type or "").strip().lower() not in LOCAL_STRUCTURED_SOURCE_TYPES:
        return None
    table_name = str(resolved_table_name or requested_table_name or "").strip()
    field_name = str(requested_field_name or "").strip()
    issue: dict[str, Any] = {
        "datasource_id": int(datasource_id or 0),
        "table_name": table_name,
        "field_name": field_name,
        "path": f"{source_path}.field_name",
    }
    if str(mapping_key or "").strip():
        issue["mapping_definition_id"] = str(mapping_key).strip()
    if not table_found:
        return {
            **issue,
            "code": SOURCE_FIELD_NOT_FOUND_CODE,
            "message": (
                f"映射引用的来源表「{str(requested_table_name or '').strip()}」在该数据源里找不到，"
                "请修正这条映射的来源表后重新编译。"
            ),
        }
    if not column_found:
        return {
            **issue,
            "code": SOURCE_FIELD_NOT_FOUND_CODE,
            "message": (
                f"映射引用的来源字段「{table_name}.{field_name}」在数据源里找不到，"
                "请修正这条映射的来源字段后重新编译。"
            ),
        }
    if not isinstance(evidence, Mapping) or evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
        return {
            **issue,
            "code": SOURCE_TYPE_EVIDENCE_MISSING_CODE,
            "message": (
                f"数据源的表「{table_name}」中字段「{field_name}」还没有完成字段类型识别，"
                "暂时无法判断该怎么映射；请先对该数据源重新执行结构识别，再编译和发布。"
            ),
        }
    return None


# 「缺类型」时的兜底值。**只能用于展示/兼容读路径**（老快照、第三方写入、模型库导入
# 里没有 data_type 的行），任何**类型决策**都必须先 canonical_governance_type 归一，
# 空串即报错，不允许默认成某个类型：
#   · 映射编译：field_mapping_compiler 报 attribute_type_missing 交语义层确认；
#   · 属性写入：ontology_contracts.normalize_attribute_contract 抛「不支持的本体属性类型」。
# 引用这个常量而不是就地写 "string"/"varchar"，是为了让它可检索、口径统一。
UNKNOWN_TYPE_FALLBACK = "varchar"

# 数值治理类型之间的「兼容直连」关系（源依据推荐类型 → 可直连的目标类型）。
# decimal 与 double 互认：治理层用 decimal 保留定点/标度语义，发布层（M3/SmartQA）
# 统一投影为 double，两者之间的差异不构成阻断——否则存量模型（属性类型是 double、
# 新依据推荐 decimal）会一夜之间多出一批「要加转换」的假阻断。
_NUMERIC_DIRECT_TARGETS = {
    "int": frozenset({"bigint", "double", "decimal"}),
    "bigint": frozenset({"double", "decimal"}),
    "double": frozenset({"decimal"}),
    "decimal": frozenset({"double"}),
}

# 平台原始类型 → 治理类型的唯一事实源（对齐 MySQL/PolarDB/PostgreSQL/Oracle/
# SQLServer/SQL dump/DM 连接器实际报出的 COLUMN_TYPE / data_type，以及 pandas/numpy/
# pyarrow 的 dtype 字符串）。新增连接器时，它报出的每个原始类型都必须在此登记，
# 否则 canonical_governance_type 会返回空串，直映/手动建模物化属性时
# normalize_attribute_contract 抛「不支持的本体属性类型」。
#
# **精确匹配，不做子串/前缀猜测**（2026-09-17 真机审计）：旧实现有
# ``endswith("text")``、``"char" in base``、``startswith("int")`` 这类分支，实测把
# `context` 猜成 text；`interval` 只是因为先命中别名表才没被 `startswith("int")`
# 吃成 int。新增厂商类型时，宁可返回空串（调用方按「类型依据缺失」报错、能修），
# 也不要按名字片段猜成某个治理类型（错得无声无息）。
_TYPE_ALIASES = {
    # 字符串 → varchar
    "str": "varchar",
    "string": "varchar",
    "char": "varchar",
    "nchar": "varchar",
    "varchar": "varchar",
    "nvarchar": "varchar",
    "varchar2": "varchar",          # Oracle
    "nvarchar2": "varchar",         # Oracle
    "character": "varchar",         # PostgreSQL
    "character varying": "varchar",  # PostgreSQL
    "object": "varchar",
    "enum": "varchar",              # MySQL
    "set": "varchar",               # MySQL
    "uuid": "varchar",              # PostgreSQL
    "uniqueidentifier": "varchar",  # SQLServer
    "rowid": "varchar",             # Oracle
    "sysname": "varchar",           # SQLServer
    "longvarchar": "varchar",
    "longnvarchar": "varchar",
    # 时间片段 / 时长 → varchar（无日期，只有时刻或时长）
    "time": "varchar",
    "timetz": "varchar",
    "interval": "varchar",          # PostgreSQL
    "time with time zone": "varchar",
    "time without time zone": "varchar",
    "time with local time zone": "varchar",
    "time32": "varchar",            # pyarrow
    "time64": "varchar",            # pyarrow
    "timedelta64": "varchar",       # pandas/numpy
    "duration": "varchar",          # pyarrow
    # 长文本 / 二进制 / 半结构化 → text
    "text": "text",
    "tinytext": "text",
    "mediumtext": "text",
    "longtext": "text",
    "clob": "text",                 # Oracle
    "nclob": "text",                # Oracle
    "ntext": "text",                # SQLServer
    "blob": "text",
    "tinyblob": "text",
    "mediumblob": "text",
    "longblob": "text",
    "binary": "text",
    "varbinary": "text",
    "longvarbinary": "text",
    "fixed_size_binary": "text",    # pyarrow
    "bytea": "text",                # PostgreSQL
    "raw": "text",                  # Oracle
    "image": "text",                # SQLServer
    "json": "text",
    "jsonb": "text",
    "xml": "text",
    # 半结构化/容器类型（2026-10-11 P0）：**显式登记为 text**，不再落到"未识别"。
    # 它们的结构信息确实会降级（见 `type_disposition` 的 lossy 说明），但至少
    # ① 平台能给出明确处置结论；② 不会在目标端被"未知 ⇒ 静默 varchar"兜底。
    "array": "text",
    "list": "text",
    "struct": "text",
    "map": "text",
    "object": "text",
    "nested": "text",
    "variant": "text",              # Snowflake
    # 网络/检索/空间/区间类（PostgreSQL 等）：按文本同步是无损的
    "inet": "text",
    "cidr": "text",
    "macaddr": "text",
    "macaddr8": "text",
    "tsvector": "text",
    "tsquery": "text",
    "hstore": "text",
    "geometry": "text",
    "geography": "text",
    "int4range": "text",
    "int8range": "text",
    "numrange": "text",
    "daterange": "text",
    "tsrange": "text",
    "tstzrange": "text",
    # 小整数 → int
    "smallint": "int",
    "tinyint": "int",
    "mediumint": "int",
    "int": "int",
    "integer": "int",
    "int32": "int",
    "int2": "int",
    "int4": "int",
    "serial": "int",                # PostgreSQL
    "smallserial": "int",           # PostgreSQL
    "year": "int",                  # MySQL
    "uint8": "int",                 # numpy
    "uint16": "int",                # numpy
    "uint32": "bigint",             # numpy（无符号 32 位放进 bigint 才不会溢出）
    "uint64": "bigint",             # numpy
    "uintp": "bigint",              # numpy
    # 大整数 → bigint
    "long": "bigint",
    "bigint": "bigint",
    "int64": "bigint",
    "int8": "bigint",
    "bigserial": "bigint",          # PostgreSQL
    # 定点 / 精确数值 / 货币 → decimal（保留标度与精度语义，不再坍缩成 double）
    "number": "decimal",            # Oracle
    "numeric": "decimal",
    "decimal": "decimal",
    "decimal128": "decimal",        # pyarrow
    "decimal256": "decimal",        # pyarrow
    "money": "decimal",             # SQLServer / PostgreSQL
    "smallmoney": "decimal",        # SQLServer
    # 浮点 → double
    "float": "double",
    "float32": "double",
    "float64": "double",
    "float4": "double",
    "float8": "double",
    "float16": "double",            # numpy/pyarrow 半精度
    "halffloat": "double",          # pyarrow
    "double": "double",
    "double precision": "double",   # PostgreSQL
    "real": "double",
    "binary_float": "double",       # Oracle
    "binary_double": "double",      # Oracle
    # 无长度声明的 unsigned 形式（MySQL/PolarDB 的 SHOW CREATE 形态）
    "tinyint unsigned": "int",
    "smallint unsigned": "int",
    "mediumint unsigned": "int",
    "int unsigned": "int",
    "integer unsigned": "int",
    "bigint unsigned": "bigint",
    "float unsigned": "double",
    "double unsigned": "double",
    "decimal unsigned": "decimal",
    # 布尔
    "bool": "boolean",
    "boolean": "boolean",
    # 位串不是布尔（2026-10-11 P0 修）：PG 的 `bit(n)`/`bit varying` 是位串，
    # 之前归一成 boolean，会把 `1010` 这类值按真假处理 ⇒ 语义误判。按文本同步才安全。
    "bit": "text",
    "bit varying": "text",
    "varbit": "text",
    # 日期 / 时间戳
    "date": "date",
    "date32": "date",               # pyarrow
    "timestamp": "timestamp",
    "timestamptz": "timestamp",
    "datetime": "timestamp",
    "datetime64": "timestamp",
    "datetime2": "timestamp",       # SQLServer
    "smalldatetime": "timestamp",   # SQLServer
    "datetimeoffset": "timestamp",  # SQLServer
    "date64": "timestamp",          # pyarrow
    "timestamp with time zone": "timestamp",            # PostgreSQL
    "timestamp without time zone": "timestamp",         # PostgreSQL
    "timestamp with local time zone": "timestamp",      # Oracle
    "timestamp without local time zone": "timestamp",   # Oracle
    # ── 接口型数据源（REST/JSON API）字段声明类型（2026-10-20 明道云真机）──
    # 明道云 HAP 的 fields[].type 是厂商类型名（Text/SingleSelect/Relation…）；
    # 此前未登记 ⇒ 归一为空串，接口型源被判「未知类型」/类型依据缺失。
    # 按**精确别名**登记厂商类型，不做子串猜测（与上面的项目约定一致）。
    "richtext": "text",
    "html": "text",
    "singleselect": "text",
    "multipleselect": "text",
    "relation": "text",
    "attachment": "text",
    "attachmentupload": "text",
    "autonumber": "varchar",
    "checkbox": "boolean",
    "switch": "boolean",
    "liked": "boolean",
    "cascader": "text",
    "area": "text",
    "location": "text",
    "user": "text",
    "department": "text",
}
_TRUE_TEXT = frozenset({"true", "t", "yes", "y", "是", "真"})
_FALSE_TEXT = frozenset({"false", "f", "no", "n", "否", "假"})
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?$")
_GROUPED_NUMBER_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?$")
_LEADING_ZERO_RE = re.compile(r"^[+-]?0\d+$")
_DATE_RE = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$")
_TIMESTAMP_RE = re.compile(
    r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[T\s]+)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$"
)
_WIRE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WIRE_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T\s]+)\d{2}:\d{2}"
    r"(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$"
)
_COMPACT_DATE_RE = re.compile(r"^(?:19|20)\d{6}$")
_INT32_MIN = -(2**31)
_INT32_MAX = 2**31 - 1
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
# 普通字符串按长度区分 varchar（短编码/短文本）与 text（长自由文本）。
# 超过该阈值的字符串值会被计入 text 桶，避免 varchar(255) 语义截断长文本。
_TEXT_LENGTH_THRESHOLD = 255
_QUOTE_PAIRS = {
    '"': '"',
    "'": "'",
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
}
_SEMANTIC_FAMILY_ALIASES = {
    "identifier": "identifier",
    "id": "identifier",
    "code": "identifier",
    "numeric": "numeric",
    "number": "numeric",
    "measure": "numeric",
    "numeric_measure": "numeric",
    "date": "date",
    "timestamp": "timestamp",
    "datetime": "timestamp",
    "boolean": "boolean",
    "bool": "boolean",
    "text": "text",
    "string": "text",
}
_TYPE_RESOLVING_MAPPING_TYPES = frozenset(
    {
        "type_cast",
        "date_format",
        "enum_map",
        "lookup_map",
        "expression",
        "llm_structuring",
        "classify",
        "compound",
    }
)
_FILE_SOURCE_KINDS = frozenset({"excel", "csv", "json", "parquet", "tsv", "sql", "staging"})
_EXCEL_SOURCE_REF_KINDS = frozenset({"excel_column", "excel_physical_column"})
_WIRE_TRUE_TEXT = frozenset({"true", "t", "yes", "y", "1", "是"})
_WIRE_FALSE_TEXT = frozenset({"false", "f", "no", "n", "0", "否"})


_TYPE_MODIFIER_SUFFIXES = (
    " unsigned zerofill",
    " unsigned",
    " zerofill",
    " signed",
)
_TYPE_BRACKET_SUFFIX_RE = re.compile(r"\[[^\]]*\]")


def canonical_governance_type(raw_type: Any) -> str:
    """把连接器/pandas/pyarrow/本体别名归一成治理类型（**精确别名表，不猜**）。

    只认 ``_TYPE_ALIASES`` 里登记过的原始类型。括号参数（``varchar(255)``）、
    unsigned/zerofill 修饰、pyarrow 的方括号参数（``timestamp[ns]``）会先剥掉再查表；
    未登记的类型返回空串，调用方必须按「类型依据缺失」处理，**禁止**按名字片段猜成
    某个治理类型（2026-09-17：旧实现的 ``endswith("text")`` 把 ``context`` 猜成 text）。
    """

    text = str(raw_type or "").strip().lower()
    if not text:
        return ""
    base = text.split("(", 1)[0].strip()
    base = _TYPE_BRACKET_SUFFIX_RE.sub("", base).strip()
    changed = True
    while changed:
        changed = False
        for suffix in _TYPE_MODIFIER_SUFFIXES:
            if base.endswith(suffix):
                base = base[: -len(suffix)].strip()
                changed = True
    mapped = _TYPE_ALIASES.get(base)
    if mapped:
        return mapped
    # 已经就是治理类型（或 M3 侧别名 string）时原样通过；其余一律空串。
    return base if base in SUPPORTED_GOVERNANCE_TYPES else ""


# ── 类型处置（2026-10-11 P0：**防静默降级**）────────────────────────────────
# 背景：来源类型的归一表是"能表达什么"，但用户真正会踩的坑是"**我丢了什么没人告诉我**"：
#   · `array / struct / map / inet / geometry …` 归一为空 → 目标端此前"未知 ⇒ varchar"静默兜底；
#   · `decimal → double`（精度）、`timestamptz → timestamp`（时区）、`json → text`（结构）
#     这些**降级**没有任何提示。
# 因此把"原始类型 → 平台如何处置"提成**一处口径**，供字段行展示 /（P1）发布预检提示复用。
_TYPE_DISPOSITION_EXCLUDED = {
    "bytea", "blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary",
    "longvarbinary", "fixed_size_binary", "raw", "long raw", "image", "bfile",
}
_TYPE_DISPOSITION_LOSSY = {
    "json": "结构会降级为文本；需要按字段取用时请改用「展开为多个属性」",
    "jsonb": "结构会降级为文本；需要按字段取用时请改用「展开为多个属性」",
    "array": "数组结构会降级为文本；需要拆项时请改用「展开为多个属性」",
    "list": "列表结构会降级为文本；需要拆项时请改用「展开为多个属性」",
    "struct": "结构体会降级为文本；需要拆字段时请改用「展开为多个属性」",
    "map": "键值结构会降级为文本；需要拆字段时请改用「展开为多个属性」",
    "object": "对象结构会降级为文本；需要拆字段时请改用「展开为多个属性」",
    "nested": "嵌套结构会降级为文本；需要拆字段时请改用「展开为多个属性」",
    "variant": "半结构化值会降级为文本；需要拆字段时请改用「展开为多个属性」",
    "timestamptz": "时区信息会丢失（平台只有不带时区的时间类型）",
    "timestamp with time zone": "时区信息会丢失（平台只有不带时区的时间类型）",
    "datetimeoffset": "时区偏移会丢失",
    "time": "纯时间会按文本保存（排序/比较语义退化）",
    "timetz": "纯时间会按文本保存（排序/比较语义退化）",
    "interval": "时间间隔会按文本保存",
    "decimal": "目标端可能按浮点保存，精度可能降低",
    "numeric": "目标端可能按浮点保存，精度可能降低",
    "money": "金额精度可能降低（目标端按浮点保存）",
    "bit": "位串会按文本保存（不再当作布尔）",
    "bit varying": "位串会按文本保存（不再当作布尔）",
    "varbit": "位串会按文本保存（不再当作布尔）",
    "xml": "XML 会按文本保存",
    "geometry": "空间类型的坐标精度/坐标系由来源形态决定，按文本保存",
    "geography": "空间类型的坐标精度/坐标系由来源形态决定，按文本保存",
}


def type_disposition(raw_type: Any) -> dict[str, Any]:
    """原始类型 → **平台处置结论**（唯一口径）。

    返回 `{raw, canonical, disposition, note}`：
    - `direct`：能直接落到治理类型，无已知损失；
    - `text_ok`：按文本同步是无损的（uuid / 网络 / 检索类型等）；
    - `lossy`：能同步但**有已知损失**（附带 `note` 说明丢了什么，及展开出路）；
    - `excluded`：二进制/大对象，**不应参与同步**（建议标记为不参与）；
    - `unknown`：平台不认识 ⇒ 调用方必须按"类型依据缺失"**明确报出**，禁止猜、禁止兜底。
    """

    raw = str(raw_type or "").strip()
    base = raw.split("(", 1)[0].strip().lower()
    canonical = canonical_governance_type(raw)
    # 无符号整数的上界超出有符号范围（MySQL `bigint unsigned` 最大 2^64-1 > bigint 2^63-1）
    # ⇒ 真机上会遇到溢出，属于"能同步但有损"，必须让用户看见。
    if base.endswith(" unsigned") and base.startswith(("bigint", "int", "decimal")):
        return {
            "raw": raw,
            "canonical": canonical,
            "disposition": "lossy",
            "note": "无符号类型的上界超出有符号范围，接近上界的数据可能溢出",
        }
    if base in _TYPE_DISPOSITION_EXCLUDED:
        return {
            "raw": raw,
            "canonical": canonical or "text",
            "disposition": "excluded",
            "note": "二进制/大对象内容不适合按文本同步，建议标记为「不参与同步」",
        }
    if base in _TYPE_DISPOSITION_LOSSY:
        return {
            "raw": raw,
            "canonical": canonical,
            "disposition": "lossy",
            "note": _TYPE_DISPOSITION_LOSSY[base],
        }
    if not canonical:
        return {
            "raw": raw,
            "canonical": "",
            "disposition": "unknown",
            "note": "平台尚未登记该来源类型，请确认它的实际含义后再映射（不会自动按文本同步）",
        }
    if base in {"uuid", "uniqueidentifier", "enum", "inet", "cidr", "macaddr", "macaddr8",
                "tsvector", "tsquery", "hstore",
                "int4range", "int8range", "numrange", "daterange", "tsrange", "tstzrange"}:
        return {"raw": raw, "canonical": canonical, "disposition": "text_ok", "note": "按文本同步是无损的"}
    return {"raw": raw, "canonical": canonical, "disposition": "direct", "note": ""}


def canonical_source_kind(raw_kind: Any) -> str:
    """Normalize a datasource kind without treating file values as declared types."""

    value = str(raw_kind or "").strip().lower()
    if value in _EXCEL_SOURCE_REF_KINDS:
        return "excel"
    return value


def _is_file_source_kind(raw_kind: Any) -> bool:
    return canonical_source_kind(raw_kind) in _FILE_SOURCE_KINDS


def _wire_temporal_types(text: str, parsed_kind: str) -> set[str]:
    """Return target temporal types accepted by the M3 wire normalizer."""

    normalized = str(text or "").strip()
    if parsed_kind == "date" and _WIRE_DATE_RE.fullmatch(normalized):
        # M3 can promote an ISO date to a timestamp at midnight.
        return {"date", "timestamp"}
    if parsed_kind == "timestamp" and _WIRE_TIMESTAMP_RE.fullmatch(normalized):
        return {"timestamp"}
    return set()


def _is_null(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip() or value.strip().lower() in {"null", "none", "nan", "[null]"}
    if isinstance(value, Decimal):
        return value.is_nan()
    if isinstance(value, float):
        return math.isnan(value)
    try:
        missing = value != value
        return bool(missing) if isinstance(missing, bool) else False
    except Exception:
        return False


def _sample_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return item()
        except Exception:
            pass
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str):
            # C0 控制字符（典型：MySQL BIT(1) 的 \x00/\x01）不能原样进 JSON：
            # PostgreSQL 的 JSONB 转换遇到 \u0000 会直接报 unsupported Unicode escape，
            # 读结构/画像结果整体不可用（2026-10-19 类型探针真机）。转成可读的 \xNN 文本。
            return "".join(
                ch if ch >= " " or ch in "\t\n\r" else f"\\x{ord(ch):02x}"
                for ch in value
            )
        return value
    return str(value)


def _parse_datetime_text(text: str) -> tuple[str, datetime | date] | None:
    normalized = text.strip()
    if _TIMESTAMP_RE.fullmatch(normalized):
        # Only normalize the two date separators. Replacing every dot also
        # corrupts the fractional-second separator in timestamps such as
        # ``2026-07-31 12:30:00.123``.
        date_match = re.match(
            r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})",
            normalized,
        )
        iso_text = normalized
        if date_match:
            iso_text = (
                f"{date_match.group(1)}-{int(date_match.group(2)):02d}-"
                f"{int(date_match.group(3)):02d}{normalized[date_match.end():]}"
            )
        iso_text = re.sub(
            r"([T\s]+)(\d{1,2}):",
            lambda match: f"{match.group(1)}{int(match.group(2)):02d}:",
            iso_text,
            count=1,
        )
        if iso_text.endswith("Z"):
            iso_text = iso_text[:-1] + "+00:00"
        try:
            return "timestamp", datetime.fromisoformat(iso_text)
        except ValueError:
            for fmt in (
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
                "%Y/%m/%d %H:%M:%S",
                "%Y/%m/%d %H:%M",
            ):
                try:
                    return "timestamp", datetime.strptime(normalized, fmt)
                except ValueError:
                    continue
    if _DATE_RE.fullmatch(normalized):
        date_text = normalized.replace("/", "-").replace(".", "-")
        try:
            return "date", date.fromisoformat(date_text)
        except ValueError:
            try:
                return "date", datetime.strptime(date_text, "%Y-%m-%d").date()
            except ValueError:
                return None
    return None


def _strip_balanced_quotes(value: str) -> str:
    text = value.strip()
    while len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    return text


def _normalize_semantic_family(value: Any) -> str:
    return _SEMANTIC_FAMILY_ALIASES.get(str(value or "").strip().lower(), "")


def normalize_agent_type_semantics(value: Mapping[str, Any]) -> dict[str, Any]:
    """Validate Agent-authored semantic evidence without inferring its meaning."""
    if not isinstance(value, Mapping):
        raise ValueError("type_semantics 必须是对象")
    raw_family = str(value.get("family") or "").strip()
    family = _normalize_semantic_family(raw_family)
    if not family:
        raise ValueError(
            "type_semantics.family 必须是 identifier、numeric、date、timestamp、boolean 或 text"
        )
    reason = str(value.get("reason") or "").strip()
    raw_evidence = value.get("evidence")
    evidence = [
        str(item).strip()
        for item in (raw_evidence if isinstance(raw_evidence, list) else [])
        if str(item).strip()
    ]
    if not reason or not evidence:
        raise ValueError("type_semantics 必须包含非空 reason 和 evidence")
    return {"family": family, "reason": reason, "evidence": evidence}


class FieldTypeAccumulator:
    """Constant-memory value profiler suitable for full file ingestion."""

    def __init__(self, *, max_samples: int = 8, distinct_capacity: int = 64) -> None:
        self.max_samples = max(1, int(max_samples))
        self.null_count = 0
        # 「空」的构成：真缺失（None/NaN）之外，空白字符串与文本空值哨兵也被计成 null
        # （执行器把 ""/"null"/"none"/"nan"/"[null]" 在非文本目标上写成 NULL，见
        # mapping_value_executor.normalize_typed_null）。分开计数是为了不「静默」：
        # 依据里能直接看到这一列的 null_count 有多少来自空白/哨兵，而不是笼统的一句"空"。
        self.blank_text_count = 0
        self.null_sentinel_count = 0
        self.counts = {
            "boolean": 0,
            "integer": 0,
            "double": 0,
            "date": 0,
            "timestamp": 0,
            "varchar": 0,
            "text": 0,
        }
        self.raw_value_types = {
            "text": 0,
            "boolean": 0,
            "integer": 0,
            "decimal": 0,
            "date": 0,
            "timestamp": 0,
            "other": 0,
        }
        self.samples: list[Any] = []
        self._sample_markers: set[str] = set()
        self.integer_min: int | None = None
        self.integer_max: int | None = None
        self.leading_zero_count = 0
        self.numeric_text_count = 0
        self.epoch_candidate_count = 0
        self.compact_date_candidate_count = 0
        self.excel_serial_candidate_count = 0
        self.boolean_numeric_count = 0
        self.timestamp_with_time_count = 0
        self.wire_boolean_text_count = 0
        self.wire_date_text_count = 0
        self.wire_timestamp_text_count = 0
        # 普通字符串的长度画像，用于 varchar/text 判定与内容感知抽样。
        self.max_length = 0
        self._raw_text_max_length = 0
        self._raw_text_length_complete = True
        self._string_length_sum = 0
        self._string_count = 0
        self.over_255_count = 0
        # ── 值域标签（2026-09-13）：让「字段/取值长什么样」变成确定性事实 ──
        # 全部常量内存：受限去重集合 + 受限频次表，不随行数增长。
        self.min_length: int | None = None
        self._distinct_cap = int(distinct_capacity)
        self._distinct_samples: dict[str, Any] = {}
        self._distinct_capped = False
        self._frequency: dict[str, int] = {}
        self._frequency_samples: dict[str, Any] = {}
        self._frequency_cap = 32
        self._decimal_min: Decimal | None = None
        self._decimal_max: Decimal | None = None
        self._date_min: Any = None
        self._date_max: Any = None
        # 内容感知抽样：首见样本容量 + 最长样本容量，确保长文本样本不被
        # 前 N 个短值挤掉，供后续 AI 语义阶段看到文本结构。
        self._first_seen_capacity = max(1, self.max_samples // 2)
        self._longest_capacity = self.max_samples - self._first_seen_capacity
        self._longest_samples: list[tuple[int, Any]] = []
        self._longest_markers: set[str] = set()

    @property
    def non_null_count(self) -> int:
        return sum(self.counts.values())

    def extend(self, values: Iterable[Any]) -> "FieldTypeAccumulator":
        for value in values:
            self.add(value)
        return self

    def add(self, value: Any) -> None:
        if isinstance(value, str):
            self._raw_text_max_length = max(self._raw_text_max_length, len(value))
        if _is_null(value):
            if isinstance(value, str):
                if value.strip():
                    self.null_sentinel_count += 1
                else:
                    self.blank_text_count += 1
            self.null_count += 1
            return
        self._observe_value_tag(value)
        self._observe_raw_value_type(value)
        sample = _sample_value(value)
        marker = repr(sample)
        if len(self.samples) < self._first_seen_capacity and marker not in self._sample_markers:
            self.samples.append(sample)
            self._sample_markers.add(marker)
        # 内容感知抽样：额外保留最长样本（按长度降序，容量受限），确保长
        # 自由文本的样本不被前 N 个短值挤掉，供 AI 语义阶段识别文本结构。
        if (
            self._longest_capacity > 0
            and isinstance(value, str)
            and value
            and marker not in self._sample_markers
            and marker not in self._longest_markers
        ):
            self._longest_markers.add(marker)
            self._longest_samples.append((len(value), sample))
            if len(self._longest_samples) > self._longest_capacity:
                self._longest_samples.sort(key=lambda item: item[0], reverse=True)
                dropped = self._longest_samples.pop()
                self._longest_markers.discard(repr(dropped[1]))

        if isinstance(value, bool):
            self.counts["boolean"] += 1
            return
        if isinstance(value, datetime):
            self.counts["timestamp"] += 1
            if value.time() != datetime.min.time():
                self.timestamp_with_time_count += 1
            return
        if isinstance(value, date):
            self.counts["date"] += 1
            return
        if isinstance(value, Integral):
            self._observe_integer(int(value))
            return
        if isinstance(value, (Real, Decimal)):
            if isinstance(value, Decimal):
                force_double = value.is_finite() and value != value.to_integral_value()
            else:
                try:
                    force_double = bool(not float(value).is_integer())
                except (OverflowError, ValueError):
                    force_double = True
            self._observe_decimal(value, force_double=force_double)
            return

        text = _strip_balanced_quotes(str(value))
        lowered = text.casefold()
        if lowered in _TRUE_TEXT or lowered in _FALSE_TEXT:
            self.counts["boolean"] += 1
            if lowered in _WIRE_TRUE_TEXT or lowered in _WIRE_FALSE_TEXT:
                self.wire_boolean_text_count += 1
            return
        parsed_datetime = _parse_datetime_text(text)
        if parsed_datetime:
            kind, parsed = parsed_datetime
            self.counts[kind] += 1
            wire_types = _wire_temporal_types(text, kind)
            if "date" in wire_types:
                self.wire_date_text_count += 1
            if "timestamp" in wire_types:
                self.wire_timestamp_text_count += 1
            if kind == "timestamp" and isinstance(parsed, datetime) and parsed.time() != datetime.min.time():
                self.timestamp_with_time_count += 1
            return
        if _NUMBER_RE.fullmatch(text) or _GROUPED_NUMBER_RE.fullmatch(text):
            self.numeric_text_count += 1
            if _LEADING_ZERO_RE.fullmatch(text) and set(text.lstrip("+-")) != {"0"}:
                self.leading_zero_count += 1
            normalized = text.rstrip("%").replace(",", "")
            try:
                decimal_value = Decimal(normalized)
            except InvalidOperation:
                self.counts["varchar"] += 1
                return
            self._observe_decimal(
                decimal_value,
                force_double=("." in normalized or "e" in normalized.casefold() or text.endswith("%")),
            )
            return
        self._observe_string_text(text)

    def _observe_value_tag(self, value: Any) -> None:
        """维护「值标签」：去重集合（受限）+ 频次表（受限）+ 数值/日期范围。

        为什么在这里：本累加器已是文件全量入库的单遍流式画像，加这几个 O(1) 计数不增加
        扫描次数、内存也恒定（去重上限 64、频次表上限 32），却能把「空率 / 唯一率 /
        最高频值 / 疑似枚举及枚举值域 / 取值范围」变成确定性事实，供建模阶段直接消费。

        去重超过上限即判定「不是枚举」——枚举的判定本就是「取值只有很少几种」，
        超过上限后再精确计数对结论没有增量价值，因此不再扩张内存。
        """
        try:
            sample = _sample_value(value)
        except Exception:  # noqa: BLE001 - 单个异常值不影响整体画像
            return
        marker = repr(sample)
        try:
            length = len(sample)
        except TypeError:
            length = None
        if length is not None and (self.min_length is None or length < self.min_length):
            self.min_length = length
        if marker not in self._distinct_samples:
            if len(self._distinct_samples) < self._distinct_cap:
                self._distinct_samples[marker] = sample
            else:
                self._distinct_capped = True
        count = self._frequency.get(marker)
        if count is None:
            if len(self._frequency) < self._frequency_cap:
                self._frequency[marker] = 1
                self._frequency_samples[marker] = sample
        else:
            self._frequency[marker] = count + 1
        if isinstance(value, datetime):
            observed_at = value
        elif isinstance(value, date):
            observed_at = datetime.combine(value, datetime.min.time())
        else:
            observed_at = None
        if observed_at is not None:
            if self._date_min is None or observed_at < self._date_min:
                self._date_min = observed_at
            if self._date_max is None or observed_at > self._date_max:
                self._date_max = observed_at
            return
        if isinstance(value, bool):
            return
        if isinstance(value, Integral):
            self._observe_decimal_range(Decimal(int(value)))
        elif isinstance(value, (Real, Decimal)):
            try:
                self._observe_decimal_range(Decimal(str(value)))
            except Exception:  # noqa: BLE001
                return

    def _observe_decimal_range(self, value: Decimal) -> None:
        if not value.is_finite():
            return
        if self._decimal_min is None or value < self._decimal_min:
            self._decimal_min = value
        if self._decimal_max is None or value > self._decimal_max:
            self._decimal_max = value

    def value_tags(self) -> dict[str, Any]:
        """把累计到的值域标签整理成可直接下发的紧凑结构（不含长样本）。"""
        non_null = self.non_null_count
        total = non_null + self.null_count
        distinct_count = len(self._distinct_samples)
        # 去重被截断时如实标 capped：调用方据此判断「不是枚举」而不是拿到假精确值。
        enum_suspected = (
            not self._distinct_capped and 1 < distinct_count <= 24 and non_null >= 2
        )
        top_values = sorted(
            self._frequency.items(), key=lambda item: item[1], reverse=True
        )[:5]
        tags: dict[str, Any] = {
            "basis": "full_scan",
            "null_rate": round(self.null_count / total, 4) if total else 0.0,
            "distinct_count": distinct_count,
            "distinct_count_capped": self._distinct_capped,
            "distinct_ratio": round(distinct_count / non_null, 4) if non_null else 0.0,
            "top_values": [
                {
                    "value": _bounded_tag_value(self._frequency_samples.get(marker)),
                    "count": count,
                    "share": round(count / non_null, 4) if non_null else 0.0,
                }
                for marker, count in top_values
            ],
        }
        if self.min_length is not None:
            tags["min_length"] = self.min_length
        if self.max_length:
            tags["max_length"] = self.max_length
        if self._string_count:
            tags["avg_length"] = round(self._string_length_sum / self._string_count, 1)
        # 长文本标记：字段目录级只有带上它才会把这一列摆到模型面前（见
        # `data_access._value_tags_are_notable`）。判据用最长值超 255，与
        # 「值域类型判 text」的阈值同口径；权威的长文本候选清单另按 over_255_ratio
        # 全量统计给出，两者互补（这里保证任何读取级别都不会漏掉这一列）。
        if self.max_length and self.max_length > _TEXT_LENGTH_THRESHOLD:
            tags["long_text"] = True
        if enum_suspected:
            enum_values = [
                _bounded_tag_value(self._distinct_samples[marker])
                for marker in sorted(self._distinct_samples)
            ]
            enum_tag: dict[str, Any] = {
                "suspected": True,
                "values": enum_values[:VALUE_TAG_ENUM_VALUES],
            }
            if len(enum_values) > VALUE_TAG_ENUM_VALUES:
                enum_tag["values_truncated"] = True
            tags["enum"] = enum_tag
        value_range: dict[str, Any] = {}
        if self._decimal_min is not None and self._decimal_max is not None:
            value_range["min"] = _json_number(self._decimal_min)
            value_range["max"] = _json_number(self._decimal_max)
        elif self._date_min is not None and self._date_max is not None:
            value_range["min"] = self._date_min.isoformat()
            value_range["max"] = self._date_max.isoformat()
        if value_range:
            tags["range"] = value_range
        return {
            key: value
            for key, value in tags.items()
            if value not in (None, "", [], {})
        }

    def _observe_string_text(self, text: str) -> None:
        """按长度把普通字符串计入 varchar/text 桶并维护长度画像。

        普通字符串（非布尔/日期/数值文本）按长度区分治理类型：超过
        _TEXT_LENGTH_THRESHOLD 的计入 text，否则计入 varchar。长度画像供
        长度启发式与内容感知重抽样复用。
        """
        text_length = len(text)
        self._string_length_sum += text_length
        self._string_count += 1
        if text_length > self.max_length:
            self.max_length = text_length
        if text_length > _TEXT_LENGTH_THRESHOLD:
            self.over_255_count += 1
            self.counts["text"] += 1
        else:
            self.counts["varchar"] += 1

    def _observe_raw_value_type(self, value: Any) -> None:
        if isinstance(value, str):
            self.raw_value_types["text"] += 1
        elif isinstance(value, bool):
            self.raw_value_types["boolean"] += 1
        elif isinstance(value, datetime):
            self.raw_value_types["timestamp"] += 1
        elif isinstance(value, date):
            self.raw_value_types["date"] += 1
        elif isinstance(value, Integral):
            self.raw_value_types["integer"] += 1
        elif isinstance(value, (Real, Decimal)):
            self.raw_value_types["decimal"] += 1
        else:
            item = getattr(value, "item", None)
            if callable(item):
                try:
                    native = item()
                except Exception:
                    native = value
                if native is not value:
                    self._observe_raw_value_type(native)
                    return
            self.raw_value_types["other"] += 1

    def _observe_decimal(self, value: Any, *, force_double: bool = False) -> None:
        try:
            decimal_value = Decimal(str(value))
        except (InvalidOperation, ValueError):
            self.counts["varchar"] += 1
            return
        if not decimal_value.is_finite():
            self.counts["varchar"] += 1
            return
        if decimal_value == decimal_value.to_integral_value() and not force_double:
            self._observe_integer(int(decimal_value))
        else:
            self.counts["double"] += 1
            if Decimal("1") <= decimal_value <= Decimal("2958465"):
                self.excel_serial_candidate_count += 1

    def _observe_integer(self, value: int) -> None:
        self.counts["integer"] += 1
        if 1 <= value <= 2_958_465:
            self.excel_serial_candidate_count += 1
        self.integer_min = value if self.integer_min is None else min(self.integer_min, value)
        self.integer_max = value if self.integer_max is None else max(self.integer_max, value)
        if value in (0, 1):
            self.boolean_numeric_count += 1
        magnitude = abs(value)
        if (
            946_684_800 <= magnitude <= 4_102_444_800
            or 946_684_800_000 <= magnitude <= 4_102_444_800_000
            or 946_684_800_000_000 <= magnitude <= 4_102_444_800_000_000
        ):
            self.epoch_candidate_count += 1
        if _COMPACT_DATE_RE.fullmatch(str(magnitude)):
            try:
                datetime.strptime(str(magnitude), "%Y%m%d")
                self.compact_date_candidate_count += 1
            except ValueError:
                pass

    def build_evidence(
        self,
        *,
        declared_type: Any = "",
        physical_type: Any = "",
        type_semantics: Mapping[str, Any] | None = None,
        source_kind: Any = "",
    ) -> dict[str, Any]:
        semantics = dict(type_semantics or {})
        raw_semantic_family = str(semantics.get("family") or "").strip()
        semantic_family = _normalize_semantic_family(raw_semantic_family)
        semantic_reason = str(semantics.get("reason") or "").strip()
        raw_semantic_evidence = semantics.get("evidence")
        semantic_evidence = [
            str(item).strip()
            for item in (raw_semantic_evidence if isinstance(raw_semantic_evidence, list) else [])
            if str(item).strip()
        ]
        semantic_complete = bool(semantic_family and semantic_reason and semantic_evidence)
        declared = canonical_governance_type(declared_type)
        physical = canonical_governance_type(physical_type)
        normalized_source_kind = canonical_source_kind(source_kind)
        excel_serial_candidate = self._excel_serial_candidate(
            source_kind=normalized_source_kind,
        )
        value_type = self._value_type()
        recommended = value_type
        status = "confirmed"
        issues: list[dict[str, Any]] = []
        reasons: list[str] = []

        if raw_semantic_family and not semantic_family:
            issues.append({
                "code": "semantic_family_invalid",
                "message": "Agent 提交的字段语义类别不在受控取值范围内。",
            })
        elif semantics and not semantic_complete:
            issues.append({
                "code": "semantic_evidence_incomplete",
                "message": "已提供的字段语义说明不完整，未参与类型判断。",
            })

        if value_type == "unknown":
            recommended = declared or physical or "varchar"
            # An empty value domain cannot validate a declared or inferred
            # type.  Keep this fact independent of optional Agent prose:
            # semantic descriptions explain a field, but they do not create
            # physical type evidence.
            status = "insufficient"
            issues.append({
                "code": "type_evidence_insufficient",
                "message": "字段没有非空业务值，暂时无法用值域验证字段类型。",
            })
            reasons.append("没有可用于类型验证的非空业务值")
        elif semantic_complete and semantic_family == "identifier":
            if declared and declared not in {"varchar", "text"}:
                # 来源已声明非文本类型（SQL DDL 的 int/bigint 等），identifier 语义
                # 不强制 varchar，保留来源声明；excel/csv 的 declared 为空，行为不变。
                reasons.append("来源声明了非文本类型，identifier 语义保留来源声明类型")
            else:
                recommended = "varchar"
                reasons.append("Agent 确认该字段是编号、编码或标识，需保留前导零、字母数字混合形式和原始精度")
        elif self._integer_out_of_range():
            recommended = "varchar"
            status = "conflict"
            issues.append({
                "code": "integer_out_of_range",
                "message": "字段整数值超出 bigint 安全范围，不能静默按整数或 double 保存。",
            })
            reasons.append("整数值超出 bigint 安全范围，存在精度丢失风险")
        elif (
            value_type == "mixed"
            and semantic_complete
            and semantic_family == "text"
            and (
                declared in {"varchar", "text"}
                or _is_file_source_kind(normalized_source_kind)
            )
        ):
            recommended = declared
            if not recommended:
                recommended = "varchar"
            reasons.append("Agent 明确按文本保留混合源值；非文本原始值需在映射阶段显式转换")
        elif value_type == "mixed":
            recommended = declared or "varchar"
            status = "conflict"
            issues.append({
                "code": "mixed_value_types",
                "message": "字段同时存在互不兼容的值类型，不能静默降级为 varchar。",
            })
            reasons.append("实际值域包含互不兼容的类型")
        elif not semantic_complete:
            reasons.append("实际值域稳定支持当前推荐类型")
        elif semantic_family in {"date", "timestamp"}:
            recommended, temporal_conflict = self._temporal_recommendation(
                semantic_family=semantic_family,
                value_type=value_type,
                excel_serial_candidate=excel_serial_candidate,
            )
            if temporal_conflict:
                status = "conflict"
                issues.append({
                    "code": "semantic_value_type_conflict",
                    "message": "字段语义是日期/时间，但实际值不能稳定解析为日期或时间戳。",
                })
            else:
                reasons.append("日期/时间语义与实际值格式相互验证")
        elif semantic_family == "numeric":
            if value_type in {"int", "bigint", "double"}:
                recommended = value_type
                reasons.append("数值业务语义与实际值域相互验证")
            else:
                recommended = declared or "varchar"
                status = "conflict"
                issues.append({
                    "code": "semantic_value_type_conflict",
                    "message": "字段语义是金额、数量或度量值，但实际值域不是稳定数值。",
                })
        elif semantic_family == "boolean":
            if value_type == "boolean" or (
                self.counts["integer"] == self.non_null_count
                and self.boolean_numeric_count == self.non_null_count
            ):
                recommended = "boolean"
                reasons.append("布尔语义与实际真假值相互验证")
            else:
                recommended = declared or "varchar"
                status = "conflict"
                issues.append({
                    "code": "semantic_value_type_conflict",
                    "message": "字段语义是布尔标志，但实际值域不是稳定真假值。",
                })
        elif semantic_family == "text":
            if value_type in {"varchar", "text"}:
                # 文本语义 + 字符值域：declared 为空（文件源无声明类型）默认
                # text；仅当显式声明为 varchar（短编码/短文本）时保留 varchar，
                # 避免把长自由文本静默降级为 varchar(255)。
                recommended = "varchar" if declared == "varchar" else "text"
                reasons.append("文本语义与实际字符值域相互验证")
            else:
                recommended = "varchar"
                status = "conflict"
                issues.append({
                    "code": "semantic_value_type_conflict",
                    "message": "字段语义是普通文本，但实际值域呈现为其他稳定类型。",
                })

        declared_mismatch = bool(declared and recommended and declared != recommended)
        if declared_mismatch:
            issues.append({
                "code": "declared_type_mismatch",
                "message": f"原声明类型 {declared} 与当前依据推荐类型 {recommended} 不一致。",
            })

        wire_compatible_types = self._wire_compatible_types(
            recommended_type=recommended,
            source_kind=normalized_source_kind,
        )
        # direct 只认「存储里就是该类型的原生表示」。``wire_compatible_types`` 说明的是
        # 「这些文本值看着能被目标类型接受」，直连却是原值透传、不做解析——2026-09-16 真机：
        # Excel 时间文本 direct 到 datetime，4 行正常、空串那一行写失败，而它风险判低、
        # 写入时根本不验证。所以文本形态一律要求显式转换（type_cast/date_format/null_normalize），
        # wire_compatible_types 继续作为「建议用什么转换」的依据保留。
        direct_mapping_safe = bool(
            status == "confirmed" and self._is_native_representation_for(recommended)
        )
        suggested_transforms: list[str] = []
        if status == "confirmed" and not direct_mapping_safe:
            suggested_transforms.append(
                "date_format" if recommended in {"date", "timestamp"} else "type_cast"
            )
        confidence = self._confidence(status=status, has_semantic=semantic_complete)
        value_tags = self.value_tags()
        # 数值/日期/布尔列不做「疑似枚举」：它们的取值范围由 range 表达，低基数的
        # 整数（如 1~5 的评分）报枚举会把建模判断带偏。
        if recommended in {"int", "bigint", "double", "date", "timestamp", "boolean"}:
            value_tags.pop("enum", None)
        return {
            "contract": TYPE_EVIDENCE_CONTRACT,
            "status": status,
            # 原有 max_length 不含被解析为数值的字符串；仅在本冲突下补充原始宽度，供直连判断。
            **(
                {"raw_text_max_length": self._raw_text_max_length}
                if status == "conflict"
                and self._raw_text_length_complete
                and self._integer_out_of_range()
                and self.raw_value_types["text"] == self.non_null_count
                else {}
            ),
            "confidence": confidence,
            "declared_type": declared or None,
            "physical_type": physical or None,
            "source_kind": normalized_source_kind or None,
            "value_type": value_type,
            "semantic_family": semantic_family or None,
            "semantic_reason": semantic_reason or None,
            "semantic_evidence": semantic_evidence,
            "recommended_type": recommended,
            "declared_type_mismatch": declared_mismatch,
            "non_null_count": self.non_null_count,
            "null_count": self.null_count,
            # 空值的构成（真缺失 = null_count - blank - sentinel）。空白字符串与
            # "null"/"none"/"nan"/"[null]" 这类文本哨兵在非文本目标上会被写成 NULL，
            # 这里显式计数，避免「空串被当 null」这类口径隐藏在笼统的 null_count 里。
            "null_representation": {
                "blank_text_count": self.blank_text_count,
                "null_sentinel_count": self.null_sentinel_count,
            },
            "observed_types": dict(self.counts),
            "raw_value_types": dict(self.raw_value_types),
            "wire_compatible_types": sorted(wire_compatible_types),
            "direct_mapping_safe": direct_mapping_safe,
            "suggested_transform_types": suggested_transforms,
            "excel_serial_candidate": excel_serial_candidate,
            "sample_values": list(self.samples) + [
                sample for _length, sample in sorted(self._longest_samples, key=lambda item: item[0], reverse=True)
            ],
            "integer_min": self.integer_min,
            "integer_max": self.integer_max,
            "leading_zero_count": self.leading_zero_count,
            "max_length": self.max_length,
            "avg_length": (
                round(self._string_length_sum / self._string_count, 1)
                if self._string_count
                else 0
            ),
            "over_255_count": self.over_255_count,
            "over_255_ratio": (
                round(self.over_255_count / self.non_null_count, 4)
                if self.non_null_count
                else 0.0
            ),
            "reasons": reasons,
            "issues": issues,
            # 值域标签：空率 / 唯一率 / 最高频值 / 疑似枚举与枚举值域 / 数值日期范围 /
            # 长度区间。建模阶段据此判断「枚举要不要落属性」「长文本要不要结构化」，
            # 不再依赖模型自己抽样猜（2026-09-13）。
            "value_tags": value_tags,
        }

    def _is_native_representation_for(self, recommended_type: str) -> bool:
        if self.non_null_count <= 0:
            return False
        raw = self.raw_value_types
        if recommended_type in {"varchar", "text"}:
            compatible = raw["text"]
        elif recommended_type in {"int", "bigint"}:
            compatible = raw["integer"]
        elif recommended_type in {"double", "decimal"}:
            # decimal 与 double 同属「数值原生表示」：DB 的 DECIMAL/NUMERIC 列读出来是
            # Decimal，浮点列读出来是 float，两者的值域桶都是 decimal/integer。
            compatible = raw["integer"] + raw["decimal"]
        elif recommended_type == "boolean":
            compatible = raw["boolean"]
        elif recommended_type == "date":
            compatible = raw["date"]
        elif recommended_type == "timestamp":
            compatible = raw["timestamp"]
        else:
            return False
        return compatible == self.non_null_count

    def _excel_serial_candidate(self, *, source_kind: str) -> bool:
        """Identify numeric values that can be parsed as Excel 1900 serials.

        This is only a physical representation hint.  The target attribute
        still determines whether a date conversion is appropriate, and the
        generated rule must pass a real-sample sample trial run.
        """

        if not _is_file_source_kind(source_kind) or self.non_null_count <= 0:
            return False
        if self.raw_value_types["decimal"] + self.raw_value_types["integer"] != self.non_null_count:
            return False
        return self.excel_serial_candidate_count == self.non_null_count

    def _wire_compatible_types(
        self,
        *,
        recommended_type: str,
        source_kind: str,
    ) -> set[str]:
        """Identify file values already accepted by the target M3 wire normalizer.

        Structured files do not carry a database-style field type. Numeric text
        remains explicit-conversion-only because it can be a code or contain
        formatting/precision semantics; canonical temporal and boolean tokens
        have deterministic wire representations and are safe to pass through.
        """

        if not _is_file_source_kind(source_kind) or self.non_null_count <= 0:
            return set()
        compatible: set[str] = set()
        if recommended_type == "boolean":
            boolean_values = self.raw_value_types["boolean"] + self.wire_boolean_text_count
            if (
                boolean_values == self.non_null_count
                or (
                    self.counts["integer"] == self.non_null_count
                    and self.boolean_numeric_count == self.non_null_count
                )
            ):
                compatible.add("boolean")
        elif recommended_type == "date":
            date_values = self.raw_value_types["date"] + self.wire_date_text_count
            if date_values == self.non_null_count:
                compatible.add("date")
        elif recommended_type == "timestamp":
            timestamp_values = (
                self.raw_value_types["timestamp"]
                + self.wire_timestamp_text_count
            )
            if timestamp_values == self.non_null_count:
                compatible.add("timestamp")
        return compatible

    def _value_type(self) -> str:
        if self.non_null_count == 0:
            return "unknown"
        if self.leading_zero_count and not self.counts["varchar"] and not self.counts["date"] and not self.counts["timestamp"]:
            return "varchar"
        populated = {key for key, count in self.counts.items() if count}
        if populated <= {"integer", "double"}:
            if self.counts["double"]:
                return "double"
            if self._integer_out_of_range():
                return "bigint"
            if self.integer_min is not None and self.integer_max is not None:
                if self.integer_min >= _INT32_MIN and self.integer_max <= _INT32_MAX:
                    return "int"
            return "bigint"
        if populated <= {"date", "timestamp"}:
            return "timestamp" if self.counts["timestamp"] else "date"
        if populated == {"boolean"}:
            return "boolean"
        if populated <= {"varchar", "text", "boolean"}:
            # 只要存在超过阈值的长文本值，就按 text 处理，避免 varchar(255) 截断。
            #
            # `boolean` 也算"文本类"（2026-10-11 真机修）：文件源里 `是/否` 与其它文本混在一列是常态
            # （例：`是 / 否 / 不适用`，7 行全是文本）。这类列的本质仍是文本，但此前
            # `populated = {"boolean", "text"}` 会掉进 `mixed` ⇒ 产出**假冲突**
            # （落库证据里 recommended=varchar 且 raw_value_types 全是 text，却报 mixed_value_types，
            #  用户看到"数据类型已经是文本了，为什么还说冲突"）。
            # 纯布尔列在上面的 `populated == {"boolean"}` 分支已返回 boolean，不受本改动影响。
            return "text" if self.counts.get("text", 0) else "varchar"
        return "mixed"

    def _integer_out_of_range(self) -> bool:
        return bool(
            self.integer_min is not None
            and self.integer_max is not None
            and (self.integer_min < _INT64_MIN or self.integer_max > _INT64_MAX)
        )

    def _temporal_recommendation(
        self,
        *,
        semantic_family: str,
        value_type: str,
        excel_serial_candidate: bool,
    ) -> tuple[str, bool]:
        if excel_serial_candidate:
            return semantic_family, False
        if (
            self.counts["integer"] == self.non_null_count
            and self.epoch_candidate_count == self.non_null_count
        ):
            return "timestamp", False
        if (
            semantic_family == "date"
            and self.counts["integer"] == self.non_null_count
            and self.compact_date_candidate_count == self.non_null_count
        ):
            return "date", False
        if value_type == "date":
            return ("timestamp" if semantic_family == "timestamp" else "date"), False
        if value_type == "timestamp":
            if semantic_family == "date" and self.timestamp_with_time_count == 0:
                return "date", False
            return "timestamp", False
        return "varchar", True

    def _confidence(self, *, status: str, has_semantic: bool) -> float:
        if status == "insufficient":
            return 0.2
        base = 0.55 if status == "conflict" else 0.78
        base += min(0.16, math.log10(max(self.non_null_count, 1) + 1) * 0.08)
        if has_semantic:
            base += 0.05
        return round(min(0.99, base), 2)


def analyze_field_type(
    values: Iterable[Any],
    *,
    declared_type: Any = "",
    physical_type: Any = "",
    type_semantics: Mapping[str, Any] | None = None,
    source_kind: Any = "",
) -> dict[str, Any]:
    accumulator = FieldTypeAccumulator()
    accumulator.extend(values)
    return accumulator.build_evidence(
        declared_type=declared_type,
        physical_type=physical_type,
        type_semantics=type_semantics,
        source_kind=source_kind,
    )


def apply_type_evidence_to_column(
    column: Mapping[str, Any],
    values: Iterable[Any] | FieldTypeAccumulator,
    *,
    physical_type: Any = "",
    source_kind: Any = "",
) -> dict[str, Any]:
    updated = dict(column or {})
    accumulator = values if isinstance(values, FieldTypeAccumulator) else FieldTypeAccumulator().extend(values)
    source_ref = updated.get("source_ref") if isinstance(updated.get("source_ref"), Mapping) else {}
    normalized_source_kind = canonical_source_kind(
        source_kind or source_ref.get("source_kind")
    )
    file_without_declared_type = normalized_source_kind in {
        "excel",
        "csv",
        "json",
        "staging",
    }
    declared_type = (
        (
            updated.get("declared_type")
            if file_without_declared_type
            else updated.get("type")
        )
        or updated.get("data_type")
        or updated.get("inferred_type")
        or ""
    )
    if file_without_declared_type:
        declared_type = updated.get("declared_type") or ""
    effective_physical_type = (
        ""
        if file_without_declared_type
        else physical_type or updated.get("physical_type") or declared_type
    )
    evidence = accumulator.build_evidence(
        declared_type=declared_type,
        physical_type=effective_physical_type,
        type_semantics=(
            updated.get("type_semantics")
            if isinstance(updated.get("type_semantics"), Mapping)
            else None
        ),
        source_kind=normalized_source_kind,
    )
    current = canonical_governance_type(declared_type) or "varchar"
    recommended = str(evidence.get("recommended_type") or "").strip()
    resolved = recommended if evidence.get("status") == "confirmed" and recommended else current
    # 声明类型优先（2026-10-15）：模板/工作簿里**显式声明**的类型是来源事实，值域画像只是佐证。
    # 只有"声明与值域**不相容**"（如声明 varchar 而值是金额）才以值域为准并留痕——
    # 与 `services/source_type_adjudication.types_are_compatible` 同一口径。
    # 真机问题：托管导入把模板声明的 `decimal` 落成 `double`（金额语义被收窄），
    # 根因就是这里"值域确认就无条件覆盖声明"。
    if declared_type and recommended and evidence.get("status") == "confirmed":
        # 局部导入避免与 `source_type_adjudication` 成环（它反过来 import 本模块）。
        from services.source_type_adjudication import types_are_compatible

        if types_are_compatible(current, recommended):
            # 相容（同族，或声明更宽，如 timestamp ⊇ date）→ 保留声明
            resolved = current
            evidence = {
                **evidence,
                "decision_source": "declared",
                "profile_over_declared": False,
                # 相容差异**不是问题**：把那条"声明与推荐不一致"的信息性 issue 改写成解释，
                # 否则前端会渲染成"类型不对"的告警（真机 A 组：decimal 已按声明保留，却仍报不一致）。
                # `declared_type_mismatch` 这个**事实标志**保留（它说的就是"两者不同"）。
                "issues": [
                    {
                        **issue,
                        "code": "declared_type_retained",
                        "message": (
                            f"声明类型 {current} 与值域推荐 {recommended} 相容（同族或声明更宽），"
                            f"按来源声明保留 {current}；如需收窄请显式修正类型。"
                        ),
                    }
                    if str(issue.get("code")) == "declared_type_mismatch"
                    else issue
                    for issue in (evidence.get("issues") or [])
                ],
            }
        else:
            # 不相容 → 以值域为准，并明确留痕（谁覆盖了谁）
            evidence = {
                **evidence,
                "decision_source": "profile_over_declared",
                "profile_over_declared": True,
            }
    updated["type"] = resolved
    updated["data_type"] = resolved
    updated["type_evidence"] = evidence
    updated["type_validation_status"] = evidence["status"]
    return updated


def identity_string_cast_eligible(
    evidence: Mapping[str, Any] | None,
    *,
    target_type: Any,
    allow_numeric_component: bool = False,
    declared_source_type: Any = None,
) -> bool:
    """Whether an identity can be stringified without changing its identity.

    Numeric IDs in file sources are commonly materialized as integers by the
    workbook reader while the ontology deliberately stores identifiers as
    strings.  Composite identities may additionally contain confirmed numeric
    business-key components, such as density bands in a price identity.  Both
    are physical stringification steps, not semantic field mappings.  Mixed or
    unresolved values remain blocked.
    """

    contract = dict(evidence or {})
    target = canonical_governance_type(target_type)
    if target not in {"varchar", "text"}:
        return False
    if contract.get("contract") != TYPE_EVIDENCE_CONTRACT:
        # 在线关系型数据源（MySQL/PostgreSQL 等）通常不生成值域类型依据，
        # 退化为按声明列类型确定性判定：整型主键、时间/日期列写入字符串身份属性
        # 都必须显式字符串化（hash 执行端已用 isoformat 处理 datetime/date）。
        return canonical_governance_type(declared_source_type) in {"int", "bigint", "timestamp", "date"}
    status = str(contract.get("status") or "").strip().lower()
    if status not in {"confirmed", "conflict"}:
        return False
    semantic_family = str(contract.get("semantic_family") or "").strip().lower()
    if (
        semantic_family
        and semantic_family != "identifier"
        and not allow_numeric_component
    ):
        return False
    try:
        non_null_count = int(contract.get("non_null_count") or 0)
    except (TypeError, ValueError):
        return False
    raw_types = contract.get("raw_value_types")
    observed_types = contract.get("observed_types")
    if (
        not isinstance(raw_types, Mapping)
        or not isinstance(observed_types, Mapping)
        or non_null_count <= 0
    ):
        return False

    def _counts(value: Mapping[str, Any]) -> dict[str, int] | None:
        parsed: dict[str, int] = {}
        for key, raw_count in value.items():
            try:
                count = int(raw_count or 0)
            except (TypeError, ValueError):
                return None
            if count < 0:
                return None
            if count:
                parsed[str(key)] = count
        return parsed

    raw_counts = _counts(raw_types)
    observed_counts = _counts(observed_types)
    if raw_counts is None or observed_counts is None:
        return False

    # File readers may preserve the raw value as text while the value profiler
    # proves that it is integer-like.  Identity data can also legitimately mix
    # numeric and alphanumeric codes.  Temporal components (timestamp/date) are
    # also stringifiable: the file reader materializes them as text and the
    # hash executor renders datetime/date via isoformat().  All these cases are
    # safe only through an explicit string cast; direct mapping remains governed
    # by its own check.
    allowed_raw_types = {"text", "integer"}
    allowed_observed_types = {"integer", "varchar", "text", "timestamp", "date"}
    if allow_numeric_component:
        allowed_raw_types.update({"decimal"})
        allowed_observed_types.update({"double"})
    if set(raw_counts) - allowed_raw_types:
        return False
    if set(observed_counts) - allowed_observed_types:
        return False
    if sum(raw_counts.values()) != non_null_count:
        return False
    if sum(observed_counts.values()) != non_null_count:
        return False
    return True


def deterministic_direct_mapping_safe(
    evidence: Mapping[str, Any],
    *,
    source_kind: str,
    source_type: str,
    target_type: str,
) -> bool:
    """Public alias for the tiered field-mapping batch compiler (P0).

    Same contract as the private helper below: answers only whether the
    observed representation can be written directly to the target type.
    """
    return _deterministic_direct_mapping_safe(
        evidence,
        source_kind=source_kind,
        source_type=source_type,
        target_type=target_type,
    )


def _deterministic_direct_mapping_safe(
    evidence: Mapping[str, Any],
    *,
    source_kind: str,
    source_type: str,
    target_type: str,
) -> bool:
    """Check physical compatibility without requiring an Agent semantic label.

    The target attribute and mapping itself already provide the semantic choice.
    This helper only answers whether the observed representation can be written
    directly, keeping that physical decision independent from optional prose
    evidence about the field's business meaning.
    """

    if str(evidence.get("status") or "").strip().lower() in {
        "conflict",
        "insufficient",
    }:
        return False
    try:
        non_null_count = int(evidence.get("non_null_count") or 0)
    except (TypeError, ValueError):
        return False
    if non_null_count <= 0:
        return False
    raw_types = evidence.get("raw_value_types")
    if not isinstance(raw_types, Mapping):
        return False
    counts = {
        str(key): int(value or 0)
        for key, value in raw_types.items()
        if str(key)
    }
    if target_type in {"varchar", "text"}:
        return counts.get("text", 0) == non_null_count
    if target_type == "int":
        return source_type == "int" and counts.get("integer", 0) == non_null_count
    if target_type == "bigint":
        return source_type in {"int", "bigint"} and counts.get("integer", 0) == non_null_count
    if target_type in {"double", "decimal"}:
        return (
            source_type in {"int", "bigint", "double", "decimal"}
            and counts.get("integer", 0) + counts.get("decimal", 0) == non_null_count
        )
    if target_type == "boolean":
        # 只有真实布尔值才能直连。文本形式的「是/否」「true/false」要靠 type_cast 转换：
        # 直连是原值透传，不解析，一旦样本之外出现空串或非受控值就会写失败
        # （2026-09-16 真机：Excel 时间文本 direct 到 datetime，空串那一行写失败）。
        return counts.get("boolean", 0) == non_null_count
    if target_type in {"date", "timestamp"}:
        return counts.get("date" if target_type == "date" else "timestamp", 0) == non_null_count
    return False


def _is_raw_text_integer_overflow(evidence: Mapping[str, Any]) -> bool:
    if evidence.get("contract") != TYPE_EVIDENCE_CONTRACT or evidence.get("status") != "conflict":
        return False
    issues = evidence.get("issues")
    if (
        not isinstance(issues, list)
        or len(issues) != 1
        or not isinstance(issues[0], Mapping)
        or issues[0].get("code") != "integer_out_of_range"
    ):
        return False
    raw_types = evidence.get("raw_value_types")
    count = evidence.get("non_null_count")
    return (
        type(count) is int
        and count > 0
        and isinstance(raw_types, Mapping)
        and raw_types.get("text") == count
        and all(type(value) is int and (key == "text" or value == 0) for key, value in raw_types.items())
    )


def _raw_text_fits_varchar(evidence: Mapping[str, Any], target_type: Any) -> bool:
    width = _TEXT_LENGTH_THRESHOLD
    target_declaration = str(target_type)
    if "(" in target_declaration:
        declared_width = re.search(r"\(\s*([0-9]{1,9})\s*\)\s*$", target_declaration)
        if not declared_width:
            return False
        width = min(width, int(declared_width.group(1)))
    raw_max_length = evidence.get("raw_text_max_length")
    if raw_max_length is not None:
        return type(raw_max_length) is int and 0 < raw_max_length <= width

    # 旧证据仅在样本覆盖了每个非空值、且没有未纳入样本的空文本时才能证明宽度。
    nulls = evidence.get("null_representation")
    samples = evidence.get("sample_values")
    return (
        isinstance(nulls, Mapping)
        and nulls.get("blank_text_count") == nulls.get("null_sentinel_count") == 0
        and isinstance(samples, list)
        and all(isinstance(value, str) and len(value) <= width for value in samples)
        and len(set(samples)) == evidence.get("non_null_count")
    )


def validate_mapping_type_contract(
    *,
    source_evidence: Mapping[str, Any] | None,
    source_kind: Any = "",
    target_type: Any,
    mapping_type: Any,
    explicit_transform_types: Iterable[Any] | None = None,
    allow_implicit_identity_string_cast: bool = False,
    allow_numeric_identity_component: bool = False,
    allow_generated_identity_component: bool = False,
) -> dict[str, Any] | None:
    evidence = dict(source_evidence or {})
    normalized_source_kind = canonical_source_kind(
        source_kind or evidence.get("source_kind")
    )
    source_type = canonical_governance_type(
        evidence.get("recommended_type") or evidence.get("value_type") or evidence.get("declared_type")
    )
    target = canonical_governance_type(target_type)
    normalized_mapping_type = str(mapping_type or "direct").strip().lower()
    normalized_transform_types = {
        str(item or "").strip().lower()
        for item in (explicit_transform_types or [])
        if str(item or "").strip()
    }
    is_direct_mapping = normalized_mapping_type in {"direct", "identity"}
    can_resolve_type = normalized_mapping_type in _TYPE_RESOLVING_MAPPING_TYPES

    if (
        source_type in {"varchar", "text"}
        and target in {"varchar", "text"}
        and _is_raw_text_integer_overflow(evidence)
    ):
        # 只对原样消费文本的操作放行：画像仍保留整数溢出冲突，不授权任何数值转换。
        if (
            normalized_mapping_type == "direct"
            and not normalized_transform_types
            and (target == "text" or _raw_text_fits_varchar(evidence, target_type))
        ):
            return None
        if (
            normalized_mapping_type == "identity"
            and allow_generated_identity_component
            and normalized_transform_types <= {"identity"}
        ):
            # 系统步骤消费的是身份分量，不把分量按目标字段宽度直接写出。
            return None

    identity_cast_allowed = (
        normalized_mapping_type == "identity"
        and identity_string_cast_eligible(
            evidence,
            target_type=target,
            allow_numeric_component=allow_numeric_identity_component,
        )
        and (
            allow_implicit_identity_string_cast
            or "type_cast" in normalized_transform_types
        )
    )
    if evidence.get("status") == "conflict" and not can_resolve_type and not identity_cast_allowed:
        return {
            "code": "source_type_evidence_conflict",
            "source_type": source_type or None,
            "target_type": target or None,
            "message": (
                "源字段的语义与实际值域存在类型冲突，当前规则不能解决该冲突；"
                "请修正源数据，或使用类型转换、日期转换、枚举/查表或表达式等"
                "能够处理实际异常值的明确规则并完成样例试跑。"
            ),
        }
    if normalized_mapping_type == "llm_structuring":
        samples = [
            item
            for item in (evidence.get("sample_values") or [])
            if item is not None and str(item).strip()
        ]
        if source_type not in {"varchar", "text"} or not samples:
            return {
                "code": "llm_structuring_source_not_text",
                "source_type": source_type or None,
                "target_type": target or None,
                "message": "文本结构化映射需要包含真实样本的文本源字段。",
            }
    # An empty source column is not a type failure.  There is no value for the
    # mapping executor to convert in the current materialized snapshot, so a
    # direct/identity mapping remains executable and preserves NULL.  Keep the
    # evidence gap in the profile for reporting, but do not turn absence of
    # data into a governance blocker.  LLM structuring is the exception because
    # it cannot produce a meaningful structured value without text samples.
    if evidence.get("status") == "insufficient" and int(evidence.get("non_null_count") or 0) == 0:
        if normalized_mapping_type != "llm_structuring":
            return None
    if evidence.get("status") == "insufficient":
        return {
            "code": "source_type_evidence_insufficient",
            "source_type": source_type or None,
            "target_type": target or None,
            "message": "源字段缺少足够的非空值域依据，不能保存直接映射。",
        }
    if not source_type or not target:
        return {
            "code": "type_evidence_missing",
            "source_type": source_type or None,
            "target_type": target or None,
            "message": "源字段或目标属性缺少可验证的规范类型。",
        }
    if allow_generated_identity_component and target in {"varchar", "text"}:
        # The authoritative system slot writes a complete rendered object RID.
        # Each input is an identity component, not a direct scalar-to-text map.
        # Source availability/evidence checks above still apply.
        return None
    if identity_cast_allowed:
        return None
    if int(evidence.get("non_null_count") or 0) <= 0 and normalized_mapping_type != "llm_structuring":
        # 空值域没有可转换的值：直连/恒等只是原样保留 NULL，不算「静默写入」。
        # 缺少证据本身仍由上面的 type_evidence_missing 报出，这里不把「没数据」升级成阻断。
        return None
    # 先判「类型族是否相容」，再判「存储表示能否直连」：
    #   · 类型族不相容（如源 double、目标 varchar）是目标类型选错了 → direct_mapping_type_mismatch，
    #     发布侧据此还能给出「修正目标属性类型」这一路解法；
    #   · 类型族相容但存储值不是原生表示（如文本里的时间、是/否）→ 必须显式转换。
    # 顺序很重要：若先判表示，会把「目标类型选错」也报成"要加转换"，丢掉修正目标类型的解法。
    raw_types = evidence.get("raw_value_types")
    raw_types = raw_types if isinstance(raw_types, Mapping) else {}
    if (normalized_mapping_type == "direct" and target in {"varchar", "text"}
            and _is_file_source_kind(normalized_source_kind)
            and raw_types.get("text") == evidence.get("non_null_count")):
        return None
    compatible = (
        source_type == target
        or {source_type, target} <= {"varchar", "text"}
        or target in _NUMERIC_DIRECT_TARGETS.get(source_type, frozenset())
    )
    if not compatible:
        if not is_direct_mapping and can_resolve_type:
            return None
        if not is_direct_mapping:
            return {
                "code": "mapping_type_does_not_resolve_type_mismatch",
                "source_type": source_type,
                "target_type": target,
                "mapping_type": normalized_mapping_type,
                "message": (
                    f"规则类型 {normalized_mapping_type} 不能把源字段类型 {source_type} 转换为目标类型 {target}；"
                    "请在规则画布中增加明确的类型或日期转换节点并完成样例试跑。"
                ),
            }
        return {
            "code": "direct_mapping_type_mismatch",
            "source_type": source_type,
            "target_type": target,
            "mapping_type": normalized_mapping_type,
            "message": (
                f"直接映射不能把源字段类型 {source_type} 静默写入目标类型 {target}；"
                "请修正本体属性类型，或使用明确的类型/日期转换规则。"
            ),
        }
    # 不采信落库时算好的 ``direct_mapping_safe``：它是历史画像，口径一旦收紧就会残留旧的 True
    # （2026-09-16：Excel 时间文本入库时 direct_mapping_safe=true，直连后空串那一行写失败）。
    # 这里按值域依据重新裁决，落库字段只留作展示。
    direct_mapping_safe = _deterministic_direct_mapping_safe(
        evidence,
        source_kind=normalized_source_kind,
        source_type=source_type,
        target_type=target,
    )
    if direct_mapping_safe:
        return None
    if is_direct_mapping or not can_resolve_type:
        suggestions = [
            str(item).strip()
            for item in (evidence.get("suggested_transform_types") or [])
            if str(item).strip()
        ]
        return {
            "code": "source_representation_requires_transform",
            "source_type": source_type,
            "target_type": target,
            "suggested_transform_types": suggestions or ["type_cast", "date_format", "null_normalize"],
            "message": (
                "源字段的实际存储值不是目标类型可直接写入的原生表示（直连是原值透传、不做解析）；"
                "请改用明确的转换规则——数值文本用 type_cast、日期/时间文本用 date_format、"
                "空值/占位符用 null_normalize（必要时组合）——并完成样例试跑。"
            ),
        }
    return None


def deterministic_transform_for_target(
    *,
    source_evidence: Mapping[str, Any] | None,
    source_kind: Any = "",
    source_type: Any = "",
    target_type: Any,
) -> str | None:
    """「文本承载 + 非文本目标」时该用哪个显式转换——**唯一实现**。

    为什么要有它（2026-09-17）：这个判断以前有两份——`recommended_simple_mapping_type`
    （写入漏斗用来把 AI 声明的 direct 改成确定转换）和 `field_mapping_compiler`
    （批量编译器的确定性转换层）。两份实现必然漂移：收紧 direct 之后，编译器那一份
    还在给文本布尔发 `direct`，于是「AI 被拒、确定性层照发」。

    口径（只按**已确认的值域依据**判，不按值的"外观"）：
    · 目标 date/timestamp：日期/时间文本、或已证实的 Excel 序列号 → ``date_format``；
    · 目标 int/bigint/double/decimal：纯数值文本 → ``type_cast``；
      目标布尔：受控布尔文本 → ``type_cast``；
    · 依据不足/冲突 → ``None``（交回语义层，不猜）。

    返回 ``None`` 表示「确定性层判不出来」，调用方必须走语义/治理路径，不得默认直连。
    """

    evidence = dict(source_evidence or {})
    if (
        evidence.get("contract") != TYPE_EVIDENCE_CONTRACT
        or str(evidence.get("status") or "").strip().lower() != "confirmed"
    ):
        return None
    target = canonical_governance_type(target_type)
    if not target:
        return None
    observed_raw = evidence.get("observed_types") if isinstance(evidence.get("observed_types"), Mapping) else {}
    observed = {str(key): int(value or 0) for key, value in observed_raw.items() if str(key)}
    wire_compatible = {
        canonical_governance_type(item)
        for item in (evidence.get("wire_compatible_types") or [])
        if canonical_governance_type(item)
    }
    try:
        non_null = int(evidence.get("non_null_count") or 0)
    except (TypeError, ValueError):
        return None
    if non_null <= 0:
        return None
    canonical_source = canonical_governance_type(
        source_type or evidence.get("recommended_type") or evidence.get("value_type")
    )
    # 「文本承载」由**来源形态**决定：文件/staging 的列永远是文本承载（哪怕值看起来是数字），
    # 在线关系库的列才是原生类型。只看 recommended_type 会把文件里的数字列误判成原生。
    text_carrier = (
        _is_file_source_kind(canonical_source_kind(source_kind))
        or canonical_source in {"varchar", "text"}
    )
    file_source = _is_file_source_kind(canonical_source_kind(source_kind))
    numeric_total = observed.get("integer", 0) + observed.get("double", 0)

    if target in {"date", "timestamp"}:
        # Excel 序列号：数值且目标明确是日期时才算日期（业务时间意图由目标属性提供）
        if (
            file_source
            and evidence.get("excel_serial_candidate") is True
            and numeric_total == non_null
        ):
            return "date_format"
        # 值域被解析成日期/时间（含 `2024/1/5` 这类非 ISO 形态）→ 显式日期解析
        if text_carrier and (
            observed.get("date" if target == "date" else "timestamp", 0) == non_null
            or target in wire_compatible
        ):
            return "date_format"
        # 解析不出日期形态（中文日期、"待定"、自由文本）→ 交语义层，不生成规则
        return None

    if target in {"int", "bigint", "double", "decimal"}:
        if text_carrier and numeric_total == non_null:
            return "type_cast"
        return None

    if target == "boolean":
        if text_carrier and evidence.get("boolean_text_like") is True:
            return "type_cast"
        if text_carrier and (
            observed.get("boolean", 0) == non_null or target in wire_compatible
        ):
            return "type_cast"
        # 原生数值的 0/1 布尔列（MySQL tinyint(1)、SQL Server bit 归一后）：
        # 值域受控样本只在 {0,1} 时，`type_cast` 会把 0/1 转成 false/true；
        # 这是来源声明 + 样本共同证明的确定性转换，不需要语义层再判断。
        if (
            not text_carrier
            and canonical_source in {"int", "bigint"}
            and evidence.get("boolean_like") is True
        ):
            return "type_cast"
        return None

    if target in {"varchar", "text"}:
        # 目标就是字符串：只要**存储值不是文本**（原生数值/日期/布尔）就需要字符串化。
        # 这里看的是原始表示（raw），不是 recommended_type——标识符语义的整数列
        # recommended 可能就是 varchar，但存储里是整数，仍需 type_cast。
        raw = evidence.get("raw_value_types") if isinstance(evidence.get("raw_value_types"), Mapping) else {}
        raw_text = int(raw.get("text") or 0)
        if raw_text != non_null:
            return "type_cast"
        return None

    return None


def recommended_simple_mapping_type(
    *,
    source_evidence: Mapping[str, Any] | None,
    source_kind: Any = "",
    target_type: Any,
    requested_mapping_type: Any = "direct",
) -> str | None:
    """Choose a deterministic simple rule from physical evidence.

    This only replaces an initially requested direct mapping. Explicit complex
    rules remain the Agent's decision. A conflict can only keep an existing
    direct mapping when the operation-specific contract accepts it.
    """

    requested = str(requested_mapping_type or "direct").strip().lower()
    if requested != "direct":
        return requested

    evidence = dict(source_evidence or {})
    if evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
        return None
    confirmed = str(evidence.get("status") or "").strip().lower() == "confirmed"
    if not confirmed and evidence.get("status") != "conflict":
        return None

    direct_issue = validate_mapping_type_contract(
        source_evidence=evidence,
        source_kind=source_kind,
        target_type=target_type,
        mapping_type="direct",
    )
    if direct_issue is None:
        return "direct"
    if not confirmed or str(direct_issue.get("code") or "") not in {
        "source_representation_requires_transform",
        "direct_mapping_type_mismatch",
    }:
        return None

    # 非原生表示 → 用同一个「该用什么转换」实现决定（与批量编译器同口径）。
    # 这里不再自己列候选/看 suggestions：候选清单本身就是第二份口径，会与唯一实现漂移
    # （2026-09-17：自由文本 → 日期属性时它会凭 type_cast 兜底放行，产出样例试跑必炸的规则）。
    transform = deterministic_transform_for_target(
        source_evidence=evidence,
        source_kind=source_kind,
        target_type=target_type,
    )
    if not transform:
        return None
    if validate_mapping_type_contract(
        source_evidence=evidence,
        source_kind=source_kind,
        target_type=target_type,
        mapping_type=transform,
    ) is None:
        return transform
    return None
