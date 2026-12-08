"""M3 schema protocol encoding used by structure preview and publication."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from app.m3_incremental import M3ValueError

from ..property_descriptions import property_enum_suffix, strip_legacy_enum_suffix


M3_RESERVED_WORDS = frozenset(
    {
        "keys", "indexs", "values", "order", "group", "select", "insert",
        "update", "delete", "create", "drop", "from", "to", "by", "with",
        "as", "where", "limit", "offset", "and", "or", "not", "null",
        "true", "false", "is",
    }
)

M3_TYPE_MAP = {
    "string": "varchar",
    "varchar": "varchar",
    "char": "varchar",
    "text": "text",
    "reference": "varchar",
    "enum": "varchar",
    "int": "int",
    "integer": "int",
    "smallint": "int",
    "bigint": "bigint",
    "long": "bigint",
    "number": "double",
    "float": "double",
    "double": "double",
    "decimal": "double",
    "numeric": "double",
    "date": "date",
    "datetime": "timestamp",
    "timestamp": "timestamp",
    "boolean": "boolean",
    "bool": "boolean",
    "json": "text",
    "array": "text",
    "object": "text",
}


def bounded_m3_identifier(value: str, *, fallback: str) -> str:
    if len(value) <= 64:
        return value
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
    prefix = value[: 64 - len(digest) - 1].rstrip("_") or fallback
    return f"{prefix}_{digest}"


# ── M3 对象 RID 的**唯一语法**（写入与回读共用；2026-10-10 归一 / 2026-10-19 放宽）────
#
# 真机缺陷（生产项目 12 / 同步记录 #50）：对象 RID `..._weather_observation:2025-08-19 06:00`
# **写入成功并真的落在 M3 上**，但回读校验的正则不允许空格 ⇒ 任务跑到 100% 后报
# "M3 关系查询节点 ID 无效"。根因是"能写不能读"：写入侧只转义单引号、其余原样落库，
# 回读侧却另有一套更窄的字符集。现在把语法提成一处，**写入前先校验**（不再等到最后一步）。
#
# 语法：`[/]<nickname>[:<segment>]*`。段内**只排除真正会破坏 MQL 字面量的字符**：
#   禁止：双引号 `"`（回读 MATCH 用双引号包裹 RID）、反斜杠 `\`（转义语义，实测按 id 查不回来）、
#         通配星号 `*`（MQL 里是通配符，含它的 RID 无法精确回查）、控制字符（含换行/制表）、
#         空片段、片段首尾空白。
#   其余字符一律放行（空格、`/`、`;`、`'`、全角标点……）：它们只是引号内的普通字面量。
#   2026-10-19 真机实测（M3 测试环境，探针命名空间用完即删）：id 含 `/` / `;` / `'` / `（B1）`
#   的对象，insert → `where id=` 精确查询 → `create (…)-[:rel]->(…)` 建关系 → `delete … where id=`
#   全部成功；含反斜杠的 id `where id=` 查不回来；`*` 在精确 MATCH 里是通配符。证据记录见
#   `docs/integration/m3-relation-mql-verification.md`。
M3_RID_FORBIDDEN_CHARS = '"\\*'
# 段字符集：除 `:`（片段分隔）、上面三类禁用字符、控制字符以外的任意字符。
M3_RID_SEGMENT_CLASS = r'[^:"\\*\x00-\x1f\x7f]'
M3_RID_WILDCARD_SEGMENT_CLASS = r'[^:"\\\x00-\x1f\x7f]'
M3_RID_PATTERN = rf"/?[\w\-]+(?::{M3_RID_SEGMENT_CLASS}+)*"
M3_RID_WILDCARD_PATTERN = rf"/?[\w\-*]+(?::{M3_RID_WILDCARD_SEGMENT_CLASS}+)*"


def m3_rid_token_issue(value: Any, *, allow_wildcard: bool = False) -> str | None:
    """返回 RID 不合法的**原因**（`None` = 合法）。写入与回读共用本判据。

    调用方负责决定是报错还是渲染成提示；这里只回答"合不合法、为什么"。
    """

    text = str(value or "")
    if not text.strip():
        return "身份值为空"
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        return "身份值含控制字符（换行/制表等）"
    if '"' in text:
        return "身份值含双引号（回读用的 MATCH 节点用双引号包裹）"
    if "\\" in text:
        return "身份值含反斜杠"
    if "*" in text and not allow_wildcard:
        return "身份值含通配星号（MQL 里是通配符，含它的 RID 无法精确回查）"
    body = text.strip("/")
    if not body:
        return "身份值只有分隔符"
    for segment in body.split(":"):
        if not segment:
            return "身份值含空片段（连续的冒号）"
        if segment != segment.strip():
            return "身份值片段首尾有空白"
    pattern = M3_RID_WILDCARD_PATTERN if allow_wildcard else M3_RID_PATTERN
    if not re.fullmatch(pattern, text):
        return "身份值含 M3 节点语法不支持的字符"
    return None


def m3_identity_token_hint(table_field: str = "") -> str:
    """写入侧报错时给的可执行出路（避免只报"不合法"）。"""

    token = table_field or "<表.字段>"
    return (
        "请把身份换成稳定的业务键；若业务上必须用这个值，"
        f"在身份表达式里用 hash_v1({{{token}}}) 规范化（哈希结果只含字母数字，天然是安全 token）。"
    )


def m3_identifier(value: Any, fallback: str = "item") -> str:
    # L0/L2 契约：M3 物理标识只消费技术键，统一 ASCII 严格口径
    # （与 m3_relation_type_name 一致）。中文等非 ASCII 展示名在计划层
    # 已被确定性折叠为技术键，此处只做 M3 特有样式归一化（小写、保留字、
    # 64 字符截断）。
    text = re.sub(r"[^0-9A-Za-z_]+", "_", str(value or "").strip())
    text = text.strip("_").lower() or fallback
    if text[0].isdigit():
        text = f"t_{text}"
    if text in M3_RESERVED_WORDS:
        text = f"f_{text}"
    return bounded_m3_identifier(text, fallback=fallback)


def m3_scoped_identifier(namespace: Any, local_name: Any, *, fallback: str) -> str:
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    local = m3_identifier(local_name, fallback=fallback)
    return bounded_m3_identifier(f"{namespace_name}_{local}", fallback=fallback)


def m3_field_name(value: Any) -> str:
    return m3_identifier(value, fallback="unknown_field")


def m3_class_name(class_def_or_name: Any) -> str:
    # L0/L2 契约：M3 类名唯一来源是对象技术键（class_name/entity_key）；
    # name_en/name/className 等展示名不得进入 M3 物理标识路径。
    if isinstance(class_def_or_name, dict):
        value = (
            class_def_or_name.get("m3_class_name")
            or class_def_or_name.get("class_name")
            or class_def_or_name.get("entity_key")
        )
    else:
        value = class_def_or_name
    text = str(value or "").strip()
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    return m3_identifier(text, fallback="class")


def m3_existing_identifier(value: Any) -> str:
    # 只读回读：解析 M3 端已有标识（存量环境可能仍含中文名），保持宽容。
    # 写入投影统一走 m3_identifier 的 ASCII 严格口径。
    text = str(value or "").strip()
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    if not re.fullmatch(r"[0-9A-Za-z_\u4e00-\u9fff]+", text):
        return ""
    return text


def m3_edge_name(value: Any) -> str:
    return m3_identifier(value, fallback="relation")


def m3_relation_class_name(value: Any) -> str:
    text = str(value or "").strip()
    if not text or "." in text or "/" in text:
        return ""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text):
        return ""
    if len(text) > 64:
        return ""
    # M3 persists edge type identifiers case-insensitively as lowercase. Keep
    # the technical name deterministic across schema, data, JSONRule, and
    # remote readback instead of emitting a name that M3 silently rewrites.
    return text.lower()


class M3UnsupportedFieldTypeError(ValueError):
    """字段类型不是 M3 能表达的物理类型。

    2026-10-11（P0 防静默降级）：此前 `m3_type()` 对未知类型**兜底 varchar**，
    于是平台还没表达的类型（array/struct/inet/… 一旦漏过上游校验）会被静默写成字符串，
    用户以为同步成功、实际类型已经变了。现在未知类型一律显式报错。
    """


def m3_type(value: Any) -> str:
    """治理类型 → M3 物理类型；**未知类型返回空串**（不再兜底 varchar）。"""

    raw = str(value or "").split("(", 1)[0].strip().lower()
    return M3_TYPE_MAP.get(raw, "")


def require_m3_type(value: Any, *, field_name: str = "") -> str:
    """取 M3 物理类型；未知类型直接报错（调用方不得静默兜底）。"""

    resolved = m3_type(value)
    if resolved:
        return resolved
    suffix = f"（字段 {field_name}）" if field_name else ""
    raise M3UnsupportedFieldTypeError(
        f"目标端 M3 不支持字段类型 {value!r}{suffix}：请先在平台侧为该字段选定受支持的类型"
        "（文本/整数/长整数/小数/日期/时间/真假），或把该字段标记为不参与同步。"
    )


def m3_comment(value: Any) -> str:
    return str(value or "").replace('"', "'").replace("'", "''")


_INTERNAL_EVIDENCE_QUALIFIER_RE = re.compile(
    r"[\s；;，,]*完整值域证据不足[\s；;，,]*"
    r"|[\s；;，,]*值域证据不足[\s；;，,]*"
    r"|[\s；;，,]*值域证据不完整[\s；;，,]*"
)

_PLACEHOLDER_RE = re.compile(
    r"不足以(?:确认|支撑|判断|确定|识别)"
    r"|样本不足|数据不足|当前样本不足"
    r"|无法(?:识别|判断|确定|确认)"
    r"|暂无|待补充|待确认"
    r"|无业务含义|无可用信息|未知含义"
)


def sanitize_public_description(text: Any, fallback: str = "") -> str:
    """清理供 M3/SmartQA 等外部系统消费的属性/字段说明。

    本体阶段 description 按证据范围标注（可选值 / 值域 / 样本已观察值），其中
    「样本已观察值」会带「完整值域证据不足」这类内部证据限定语。同步到 M3 的
    field comment 与 SmartQA JSONRule 的 desc 时必须只保留业务语义，不能把
    内部证据话术暴露给最终用户。

    规则与主后端 `ontology_enum_contract.sanitize_public_description` 保持一致。
    """
    content = str(text or "").strip()
    if not content:
        return str(fallback or "").strip()
    content = _INTERNAL_EVIDENCE_QUALIFIER_RE.sub("", content)
    if _PLACEHOLDER_RE.search(content):
        content = ""
    else:
        content = content.replace("样本已观察值", "样本值")
    # 清理可能残留的空括号与两端空白（不删除正常闭合括号）
    content = re.sub(r"[（(]\s*[）)]", "", content).strip()
    if not content:
        return str(fallback or "").strip()
    return content


def class_properties(class_def: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("properties", "attrs", "attributes"):
        value = class_def.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def class_alias(class_def: dict[str, Any], fallback: str) -> str:
    return str(
        class_def.get("class_alias")
        or class_def.get("classNameCn")
        or class_def.get("class_name_cn")
        or class_def.get("alias")
        or class_def.get("label")
        or class_def.get("showName")
        or class_def.get("name_zh")
        or fallback
    ).replace("'", "''")


def property_name(prop: dict[str, Any]) -> str:
    # L0/L2 契约：属性物理名只接受技术键（field_name 是 attr_key 的恒等
    # 拷贝，attr_key 本身同为技术键）；展示名绝不进入 M3 字段名。
    field_name = str(
        prop.get("field_name")
        or prop.get("attr_key")
        or ""
    ).strip()
    if not field_name:
        raise ValueError("本体属性缺少发布计划必需的技术键 field_name/attr_key")
    return field_name


def property_alias(prop: dict[str, Any], fallback: str) -> str:
    return str(
        prop.get("alias")
        or prop.get("label")
        or prop.get("showName")
        or prop.get("name_zh")
        or prop.get("comment")
        or prop.get("description")
        or fallback
    )


def property_description(prop: dict[str, Any], fallback: str) -> str:
    raw = str(
        prop.get("description")
        or prop.get("desc")
        or prop.get("comment")
        or property_alias(prop, fallback)
        or fallback
    )
    suffix = property_enum_suffix(prop)
    alias = property_alias(prop, fallback) or fallback
    if suffix:
        raw = strip_legacy_enum_suffix(raw)
        alias = strip_legacy_enum_suffix(alias) or fallback
    return sanitize_public_description(raw, alias) + suffix


def build_m3_class_fields(
    class_def: dict[str, Any],
    reserved_field_names: set[str] | None = None,
) -> list[tuple[str, str, str]]:
    reserved = {
        m3_field_name(item).replace("_", "")
        for item in (reserved_field_names or set())
    }
    fields: dict[str, tuple[str, str, str]] = {}
    order: list[str] = []
    for prop in class_properties(class_def):
        name = m3_field_name(property_name(prop))
        key = name.replace("_", "")
        if key in reserved and key != "id":
            continue
        if key not in fields:
            order.append(key)
        fields[key] = (
            name,
            # `id` 列固定 varchar（M3 约定）；其余类型必须能落到 M3，未知即显式报错。
            "varchar" if name == "id" else require_m3_type(
                prop.get("canonical_type")
                or prop.get("data_type")
                or prop.get("dataType")
                or prop.get("type"),
                field_name=name,
            ),
            m3_comment(property_description(prop, name)),
        )
    if "id" not in fields:
        order.insert(0, "id")
        fields["id"] = ("id", "varchar", "对象ID")
    return [fields[key] for key in order]


def build_create_namespace_mql(namespace: str) -> str:
    name = m3_identifier(namespace or "default", fallback="default")
    return (
        f"create class if not exists /{name}() with autosearch=true, "
        f"version=false, key=manu, alias='{name}', nickname='{name}', "
        f"namespace='{name}'"
    )


def m3_class_nickname(namespace: Any, class_name: Any) -> str:
    return m3_scoped_identifier(
        namespace,
        m3_class_name(class_name),
        fallback="class",
    )


def _snake_case_prefix(value: Any) -> str:
    """把 PascalCase 形态的类名前缀归一化为 snake_case（与 M3 技术键口径一致）。

    L0/L2 契约只认 class_name/entity_key 作为 M3 物理标识，但早期建模在
    id_expression 里误用了 name_en（PascalCase，如 ``CustomerServiceSession``），
    导致 ``{namespace}_CustomerServiceSession`` 与 M3 nickname
    ``{namespace}_customer_service_session`` 不一致。此处只做前缀形态归一化
    以兼容历史/误写身份，不改变 M3 类名唯一来源契约。
    """
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value or ""))
    return words.strip("_").lower()


def m3_object_rid(
    namespace: Any,
    class_name: Any,
    object_id: Any,
    *,
    require_queryable: bool = True,
    identity_prefixes: frozenset[str] = frozenset(),
) -> str:
    """把平台身份渲染成 M3 对象 RID。

    ``require_queryable``（2026-10-11 用户拍板的分级口径）：
    - **True（默认）**：调用方接下来要**按 RID 精确查询**（删除对象 `delete … where id='rid'`、
      关系端点与关系回读 MATCH）。RID 不可回查 ⇒ 当场 `M3ValueError`，并给 `hash_v1`/稳定业务键的出路。
    - **False**：调用方只是**写入对象**——M3 侧把 RID 当普通字符串存，写入这一步不需要回查。
      客户现场**已发布身份**不该因为我们新增的校验而断流，所以这里原样返回，由调用方**留痕**
      （`M3MQLContract.unqueryable_object_identities`），等它真的需要回查时再失败。
    """

    value = str(object_id or "").strip()
    if not value:
        raise M3ValueError("missing_m3_object_id", "M3 对象缺少稳定身份")
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    raw_class_name = str(class_name or "").strip()
    class_technical_name = m3_class_name(raw_class_name)
    nickname = m3_class_nickname(namespace_name, class_technical_name)
    local_id = value
    if ":" in value:
        prefix, suffix = value.split(":", 1)
        source_identity_match = re.fullmatch(
            r"datasource_\d+_(.+)",
            prefix.strip(),
            flags=re.IGNORECASE,
        )
        recognized_prefixes = {
            nickname.lower(),
            class_technical_name.lower(),
            raw_class_name.lower(),
            f"{namespace_name}_{raw_class_name}".lower(),
        }
        if (
            prefix.lower() in recognized_prefixes
            or _snake_case_prefix(prefix) in recognized_prefixes
            or prefix in identity_prefixes
        ):
            local_id = suffix
        elif source_identity_match:
            source_class_name = m3_class_name(source_identity_match.group(1))
            if source_class_name != class_technical_name:
                raise M3ValueError(
                    "m3_object_rid_class_mismatch",
                    f"对象身份 {value} 与类 {raw_class_name} 的数据源身份前缀不一致",
                )
            # The pipeline keeps datasource-scoped logical identities so
            # source objects and relationship endpoints use the same key.
            # M3 owns its own namespace/class RID prefix, therefore retain
            # only the logical local value when crossing this target boundary.
            local_id = suffix
        elif prefix.lower().startswith(f"{namespace_name}_"):
            raise M3ValueError(
                "m3_object_rid_class_mismatch",
                f"对象身份 {value} 与类 {raw_class_name} 的 M3 nickname 不一致",
            )
    if not local_id:
        raise M3ValueError("missing_m3_object_id", "M3 对象缺少稳定身份")
    rid = f"{nickname}:{local_id}"
    # 写入前就用**回读的同一套语法**校验：能落库的对象必须能精确回查。
    # 以前只在校验（100% 之后）报错，用户看到的是"同步完成却失败"，且已经写进 M3 了。
    issue = m3_rid_token_issue(rid)
    if issue is not None and require_queryable:
        raise M3ValueError(
            "invalid_m3_object_rid",
            f"M3 对象 RID 不是可安全回查的身份（{issue}）：{rid}。{m3_identity_token_hint()}",
        )
    return rid


def m3_relation_type_name(edge_name: Any) -> str:
    text = str(edge_name or "").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text):
        raise M3ValueError(
            "invalid_m3_relation_name",
            f"关系 edge_name 不是合法 M3 技术名：{edge_name or '<empty>'}",
        )
    return bounded_m3_identifier(text.lower(), fallback="relation")


def build_create_class_mql(
    namespace: str,
    class_def: dict[str, Any],
    reserved_field_names: set[str] | None = None,
) -> str:
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    class_name = m3_class_name(class_def)
    alias = class_alias(class_def, class_name)
    fields = ", ".join(
        f'{name} {field_type} "{comment}"'
        for name, field_type, comment in build_m3_class_fields(
            class_def,
            reserved_field_names,
        )
    )
    nickname = m3_class_nickname(namespace_name, class_name)
    return (
        f"create class if not exists /{namespace_name}/{class_name}({fields}) "
        f"with core='memory', autosearch=true, version=false, key=manu, "
        f"alias='{alias}', nickname='{nickname}', namespace='{namespace_name}'"
    )


def build_add_class_field_mql(
    namespace: str,
    class_name: str,
    field: dict[str, Any],
) -> str:
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    normalized_class_name = m3_class_name(class_name)
    name = m3_field_name(field.get("name"))
    field_type = require_m3_type(field.get("type"), field_name=name)
    comment = m3_comment(field.get("comment") or name)
    return (
        f'alter class /{namespace_name}/{normalized_class_name} add column '
        f'{name} {field_type} "{comment}"'
    )


def build_drop_class_field_mql(
    namespace: str,
    class_name: str,
    field_name: str,
) -> str:
    """生成删除 M3 对象类字段的语句（实测 alter class drop column 会真正移除字段）。"""
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    normalized_class_name = m3_class_name(class_name)
    name = m3_field_name(field_name)
    return f"alter class /{namespace_name}/{normalized_class_name} drop column {name}"


def build_rename_class_field_mql(
    namespace: str,
    class_name: str,
    old_name: str,
    new_name: str,
) -> str:
    """生成重命名 M3 对象类字段的语句（实测 alter class rename 保留数据）。"""
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    normalized_class_name = m3_class_name(class_name)
    old_field = m3_field_name(old_name)
    new_field = m3_field_name(new_name)
    return f"alter class /{namespace_name}/{normalized_class_name} rename {old_field} {new_field}"


def relation_definition_base_edge_name(relation_def: dict[str, Any]) -> str:
    edge_name = str(relation_def.get("edge_name") or "").strip()
    if not edge_name:
        raise M3ValueError(
            "missing_m3_relation_name",
            "发布计划关系缺少必需的 edge_name",
        )
    return m3_relation_type_name(edge_name)


def relation_definition_relationship_key(relation_def: dict[str, Any]) -> str:
    relationship_key = str(relation_def.get("relationship_key") or "").strip()
    if not relationship_key:
        raise M3ValueError(
            "missing_relationship_key",
            "发布计划关系缺少必需的 relationship_key",
        )
    return relationship_key


def relation_definition_m3_edge_name(
    relation_def: dict[str, Any],
) -> str:
    relation_definition_relationship_key(relation_def)
    return relation_definition_base_edge_name(relation_def)


def resolve_relation_edge_names(
    relationships: list[dict[str, Any]],
) -> list[str]:
    """Resolve semantic predicates to unique M3 relation type names.

    Ontology predicates are business vocabulary and may repeat for different
    endpoint pairs. M3 relation types are technical identifiers and must be
    unique within a namespace, so only collisions are scoped by the stable
    relationship key. Existing unique edge names remain unchanged.
    """
    base_names = [
        relation_definition_base_edge_name(item)
        for item in relationships
    ]
    counts: dict[str, int] = {}
    for name in base_names:
        counts[name] = counts.get(name, 0) + 1
    used: set[str] = set()
    resolved: list[str] = []
    for item, base_name in zip(relationships, base_names):
        relationship_key = relation_definition_relationship_key(item)
        candidate = (
            m3_relation_type_name(relationship_key)
            if counts[base_name] > 1
            else base_name
        )
        suffix = 2
        while candidate in used:
            candidate = m3_relation_type_name(f"{relationship_key}_{suffix}")
            suffix += 1
        used.add(candidate)
        resolved.append(candidate)
    return resolved


def build_create_resolved_edge_mql(
    namespace: str,
    relation_name: Any,
    *,
    description: Any = None,
) -> str:
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    edge = m3_relation_class_name(relation_name)
    if not edge:
        raise M3ValueError("missing_m3_relation_name", "M3 关系类型缺少规范技术名")
    return f"create edge type {namespace_name}.{edge} '{m3_comment(description or edge)}'"


def build_create_edge_mql(
    namespace: str,
    relation_def: dict[str, Any],
    *,
    edge_name: str | None = None,
) -> str:
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    edge = m3_relation_class_name(edge_name or relation_definition_m3_edge_name(relation_def))
    description = (
        relation_def.get("edge_alias")
        or relation_def.get("relation_alias")
        or relation_def.get("chinese_desc")
        or relation_def.get("description")
        or relation_def.get("desc")
        or edge
    )
    return build_create_resolved_edge_mql(
        namespace_name,
        edge,
        description=description,
    )


def build_drop_edge_mql(namespace: str, relation_name: Any) -> str:
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    edge = m3_relation_class_name(relation_name)
    if not edge:
        raise M3ValueError("missing_m3_relation_name", "待移除的 M3 关系类型缺少规范技术名")
    return f"drop edge type {namespace_name}.{edge}"


def build_drop_class_mql(namespace: str, class_name: Any) -> list[str]:
    """生成删除 M3 对象类的语句序列：先清空类数据，再 drop class。

    实测 M3 有数据的类不能直接 ``drop class``（报 ``Class Has Data, Can't Drop``），
    必须先 ``delete from /ns/cls with version`` 清空对象数据；对象删除会连带删除
    其关系边，因此这两条语句也覆盖了「对象类删除」的结构收敛。
    """
    namespace_name = m3_identifier(namespace or "default", fallback="default")
    normalized_class_name = m3_class_name(class_name)
    return [
        f"delete from /{namespace_name}/{normalized_class_name} with version",
        f"drop class if exists /{namespace_name}/{normalized_class_name}",
    ]


def extract_remote_m3_relation_names(remote_rows: list[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for item in remote_rows:
        if not isinstance(item, dict):
            continue
        relation_payload = item.get("relation")
        if isinstance(relation_payload, dict):
            relation_items = relation_payload.items()
        elif isinstance(relation_payload, list):
            relation_items = ((None, value) for value in relation_payload)
        else:
            relation_items = ()
        for key, value in relation_items:
            raw_name = (
                value.get("name")
                if isinstance(value, dict)
                else value
            ) or key
            if str(raw_name or "").strip().startswith("_"):
                continue
            name = m3_relation_class_name(raw_name)
            if name:
                names.add(name)

        top_level_name = item.get("edge_name") or item.get("relation_name") or item.get("relationship_name")
        if not top_level_name and not relation_payload and not {"fields", "fieldsObj"}.intersection(item):
            candidate = str(item.get("name") or "").strip()
            if candidate and "/" not in candidate:
                top_level_name = candidate
        if str(top_level_name or "").strip().startswith("_"):
            continue
        name = m3_relation_class_name(top_level_name) if top_level_name else ""
        if name:
            names.add(name)
    return names



def build_schema_ddl(
    namespace: str,
    classes: list[dict[str, Any]],
    relationships: list[dict[str, Any]],
    class_modifications: list[dict[str, Any]] | None = None,
    removed_relationships: list[dict[str, Any]] | None = None,
    removed_classes: list[dict[str, Any]] | None = None,
    attribute_renames: dict[str, dict[str, str]] | None = None,
    new_class_names: set[str] | None = None,
) -> dict[str, Any]:
    seen_class_nicknames: dict[str, str] = {}
    for item in classes:
        if not isinstance(item, dict) or not m3_class_name(item):
            continue
        raw_class_name = str(
            item.get("m3_class_name")
            or item.get("class_name")
            or item.get("entity_key")
            or ""
        ).strip()
        if not raw_class_name:
            raise M3ValueError("missing_m3_class_name", "本体对象缺少可发布的英文技术名")
        nickname = m3_class_nickname(namespace, raw_class_name)
        previous = seen_class_nicknames.get(nickname)
        if previous and previous != raw_class_name:
            raise M3ValueError(
                "duplicate_m3_class_nickname",
                f"对象 {previous} 与 {raw_class_name} 生成了相同 M3 nickname {nickname}",
            )
        seen_class_nicknames[nickname] = raw_class_name

    relation_items = [item for item in relationships if isinstance(item, dict)]
    # 2026-10-21 真机缺陷（项目 601 连续两次同步失败）：结构预览只把「新增/变更」的关系
    # 传进本函数；若这里再按这个**子集**做重名消歧，会和全量关系集算出的技术名不一致——
    # 例如全量里 base name `covers` 有冲突、已消歧为 `purchase_contract_line_covers_material`，
    # 子集里只剩一条时又被还原成 `covers` ⇒ 创建的边名 ≠ 结构回读校验期望的边名，永远失败。
    # 预览路径已在 item 上带 `m3_edge_name`（全量消歧结果），此时必须原样使用。
    explicit_edges = [
        m3_relation_class_name(item.get("m3_edge_name") or "")
        for item in relation_items
    ]
    resolved_edges = (
        explicit_edges
        if relation_items and all(explicit_edges)
        else resolve_relation_edge_names(relation_items)
    )
    reserved = set(resolved_edges)
    edge_ddls: list[str] = []
    for item, edge in zip(relation_items, resolved_edges):
        if not edge:
            continue
        edge_ddls.append(build_create_edge_mql(namespace, item, edge_name=edge))

    # A newly-created class is rendered with its complete target field list.
    # Applying a legacy rename (for example record_id -> id) to it is invalid:
    # the class does not exist yet, and the target field may already be present
    # in the CREATE CLASS statement.  Renames are only meaningful for classes
    # that already exist in the remote schema.
    new_class_keys = {
        m3_class_name(name)
        for name in (new_class_names or set())
        if str(name or "").strip()
    }
    effective_attribute_renames = {
        entity_key: renames
        for entity_key, renames in (attribute_renames or {}).items()
        if m3_class_name(entity_key) not in new_class_keys
    }

    return {
        "namespace_ddl": build_create_namespace_mql(namespace),
        "edge_drop_ddls": [
            build_drop_edge_mql(
                namespace,
                item.get("name") or item.get("edge_name") or item.get("relation_name"),
            )
            for item in (removed_relationships or [])
            if isinstance(item, dict)
            and (item.get("name") or item.get("edge_name") or item.get("relation_name"))
        ],
        "class_drop_ddls": [
            statement
            for item in (removed_classes or [])
            if isinstance(item, dict)
            for statement in build_drop_class_mql(
                namespace,
                item.get("name") or item.get("class_name") or item.get("m3_class_name"),
            )
        ],
        "class_rename_field_ddls": [
            build_rename_class_field_mql(namespace, entity_key, old_name, new_name)
            for entity_key, renames in effective_attribute_renames.items()
            if isinstance(renames, dict)
            for old_name, new_name in renames.items()
            if str(old_name or "").strip() and str(new_name or "").strip()
        ],
        "class_ddls": [
            build_create_class_mql(namespace, item, reserved)
            for item in classes
            if isinstance(item, dict) and m3_class_name(item)
        ],
        "class_alter_ddls": [
            build_add_class_field_mql(
                namespace,
                item.get("local") or item.get("name") or "",
                field,
            )
            for item in (class_modifications or [])
            if isinstance(item, dict)
            for field in (item.get("added_fields") or [])
            if isinstance(field, dict) and field.get("name")
        ],
        "class_drop_field_ddls": [
            build_drop_class_field_mql(
                namespace,
                item.get("local") or item.get("name") or "",
                field.get("name"),
            )
            for item in (class_modifications or [])
            if isinstance(item, dict)
            for field in (item.get("removed_fields") or [])
            if isinstance(field, dict) and field.get("name")
        ],
        "edge_ddls": edge_ddls,
    }


def render_schema_mql(payload: dict[str, Any]) -> str:
    statements = [
        payload.get("namespace_ddl"),
        *(payload.get("edge_drop_ddls") or []),
        *(payload.get("class_drop_ddls") or []),
        *(payload.get("class_ddls") or []),
        *(payload.get("class_rename_field_ddls") or []),
        *(payload.get("class_drop_field_ddls") or []),
        *(payload.get("class_alter_ddls") or []),
        *(payload.get("edge_ddls") or []),
    ]
    rendered = "\n\n".join(
        str(item).strip().rstrip(";") + ";"
        for item in statements
        if str(item or "").strip()
    )
    return rendered.strip() + "\n"


__all__ = [
    "build_add_class_field_mql",
    "build_create_class_mql",
    "build_create_edge_mql",
    "build_create_namespace_mql",
    "build_create_resolved_edge_mql",
    "build_drop_class_mql",
    "build_drop_class_field_mql",
    "build_drop_edge_mql",
    "build_m3_class_fields",
    "build_schema_ddl",
    "class_alias",
    "class_properties",
    "m3_class_name",
    "m3_edge_name",
    "m3_existing_identifier",
    "m3_field_name",
    "m3_identifier",
    "m3_object_rid",
    "m3_relation_class_name",
    "m3_relation_type_name",
    "m3_scoped_identifier",
    "m3_type",
    "property_alias",
    "property_description",
    "property_name",
    "relation_definition_base_edge_name",
    "relation_definition_m3_edge_name",
    "resolve_relation_edge_names",
    "relation_definition_relationship_key",
    "render_schema_mql",
]
