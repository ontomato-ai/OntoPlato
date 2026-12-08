"""Evidence-backed ontology enum description contract."""

from __future__ import annotations

import re
from typing import Any, Iterable

from services.text_integrity import is_text_corrupted


MAX_ENUM_VALUES = 20

_ENUM_HINT_TOKENS = {
    "status",
    "state",
    "type",
    "category",
    "classification",
    "level",
    "grade",
    "channel",
    "mode",
    "stage",
    "phase",
    "priority",
    "flag",
    "region",
    "area",
    "warehouse",
    "carrier",
    "color",
    "language",
    "relevance",
    "confidence",
    "vehicle",
    "method",
    "source",
    "role",
    "kind",
}
_ENUM_HINT_PHRASES = {
    "状态",
    "类型",
    "分类",
    "类别",
    "等级",
    "渠道",
    "方式",
    "模式",
    "阶段",
    "区域",
    "地区",
    "仓库",
    "承运商",
    "颜色",
    "语言",
    "车型",
    "车辆类型",
    "置信度",
    "相关性",
    "来源",
    "标志",
    "是否",
    "优先级",
    "角色",
}
_HARD_EXCLUSION_TOKENS = {
    "id",
    "identifier",
    "uuid",
    "phone",
    "mobile",
    "email",
    "address",
    "url",
    "uri",
    "description",
    "remark",
    "note",
    "comment",
    "content",
    "text",
    "detail",
    "summary",
    "title",
    "memo",
}
_HARD_EXCLUSION_PHRASES = {
    "身份证",
    "手机号",
    "电话号码",
    "邮箱",
    "地址",
    "住址",
    "备注",
    "说明文本",
    "详细描述",
    "自由文本",
}
_GENERIC_TEXT_TOKENS = {"name", "label"}
_GENERIC_TEXT_PHRASES = {"姓名", "名称", "标题"}
_DOMAIN_RE = re.compile(
    r"[（(]\s*(可选值|值域|样本值)\s*[：:]\s*([^）)]*)[）)]"
)


def _words(value: Any) -> set[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(value or ""))
    return {
        token.casefold()
        for token in re.split(r"[^A-Za-z0-9]+", text)
        if token
    }


def _contains_phrase(values: Iterable[Any], phrases: set[str]) -> bool:
    text = " ".join(str(value or "") for value in values)
    return any(phrase in text for phrase in phrases)


def _plain_enum_value(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("value", value.get("code", value.get("key")))
    if value is None or isinstance(value, (list, tuple, set, dict)):
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).strip()
    if not text or len(text) > 80:
        return ""
    return text


def _normalize_values(value: Any) -> list[str]:
    if isinstance(value, dict):
        value = [
            {"value": key}
            for key in value
        ]
    elif not isinstance(value, (list, tuple, set)):
        value = [value]
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = _plain_enum_value(item)
        marker = text.casefold()
        if not text or marker in seen:
            continue
        seen.add(marker)
        result.append(text)
    return result


def _first_values(container: dict[str, Any], keys: Iterable[str]) -> tuple[list[str], str]:
    for key in keys:
        if key not in container:
            continue
        values = _normalize_values(container.get(key))
        if values:
            return values, key
    return [], ""


def _values_contain_corrupted_text(values: Iterable[Any]) -> bool:
    """值域证据里是否有确定已损坏的文本（U+FFFD/控制字符/代理项）。

    2026-10-19 内网达梦：单个枚举字段的样本值在转码边界变成 ``�`` 后，
    "属性说明必须逐字列出样本值" / "技术码映射目标值必须含中文" 两条门禁
    都永远无法满足——AI 照抄不是中文、改写又对不上 evidence，于是无限
    重生成。证据已损坏时直接放弃该枚举门禁，由结构识别的
    ``encoding_warnings`` 如实暴露，而不是让 AI 去猜原文。
    """

    return any(is_text_corrupted(str(value)) for value in values)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def detect_enum_value_evidence(
    *,
    attribute_names: Iterable[Any],
    data_type: Any,
    column: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Return bounded enum evidence only when semantics and values agree."""

    source = dict(column or {})
    names = [
        *attribute_names,
        source.get("name"),
        source.get("field_name"),
        source.get("display_name"),
        source.get("label"),
    ]
    semantic_context = [
        *names,
        source.get("comment"),
        source.get("description"),
    ]
    type_evidence = source.get("type_evidence")
    semantic_family = ""
    if isinstance(type_evidence, dict):
        semantic_family = str(
            type_evidence.get("semantic_family") or ""
        ).strip().casefold()
    # 布尔字段的值域（真/假）自明，不算需要写「可选值/值域说明」的枚举；否则 1:1 直映
    # 把 boolean 列直映成 boolean 属性后，is_primary_unit / milestone_flag 这类是/否标记
    # 也会被当成「枚举属性缺少值域说明」误报。
    explicit_enum_type = str(data_type or "").strip().casefold() in {"enum"}
    explicit_enum_semantics = explicit_enum_type
    if isinstance(type_evidence, dict):
        explicit_enum_semantics = explicit_enum_semantics or (
            semantic_family == "enum"
        )
        explicit_enum_type = explicit_enum_semantics

    # A confirmed field semantic is stronger evidence than a name token. In
    # particular, identifiers and measures commonly contain words such as
    # "source", "type", or "status" without being finite-domain fields.
    non_enum_semantics = {
        "identifier",
        "numeric",
        "date",
        "timestamp",
        "text",
    }

    name_tokens = set().union(*(_words(value) for value in names))
    semantic_tokens = set().union(*(_words(value) for value in semantic_context))
    has_enum_semantics = bool(
        explicit_enum_type
        or (
            semantic_family not in non_enum_semantics
            and (
                semantic_tokens & _ENUM_HINT_TOKENS
                or _contains_phrase(semantic_context, _ENUM_HINT_PHRASES)
            )
        )
    )
    has_hard_exclusion = bool(
        name_tokens & _HARD_EXCLUSION_TOKENS
        or _contains_phrase(names, _HARD_EXCLUSION_PHRASES)
    )
    if has_hard_exclusion:
        return None
    if (
        name_tokens & _GENERIC_TEXT_TOKENS
        or _contains_phrase(names, _GENERIC_TEXT_PHRASES)
    ) and not has_enum_semantics:
        return None

    declared_values, declared_source = _first_values(
        source,
        ("enum_values", "allowed_values", "options"),
    )
    annotations = source.get("annotations")
    if not declared_values and isinstance(annotations, dict):
        declared_values, declared_source = _first_values(
            annotations,
            ("enum", "enum_values", "allowed_values", "options"),
        )
    enum_summary = source.get("enum_summary")
    if not declared_values and isinstance(enum_summary, dict) and enum_summary.get("complete") is True:
        declared_values, _ = _first_values(
            enum_summary,
            ("values", "enum_values", "allowed_values", "options"),
        )
        if declared_values:
            declared_source = "enum_summary"
    if declared_values:
        if _values_contain_corrupted_text(declared_values):
            return None
        if 2 <= len(declared_values) <= MAX_ENUM_VALUES:
            return {
                "scope": "declared",
                "source": declared_source,
                "values": declared_values,
            }
        return None

    unique_count = _as_int(
        source.get("unique_count", source.get("distinct_count"))
    )
    if unique_count is not None and unique_count > MAX_ENUM_VALUES:
        return None
    unique_rate = _as_float(source.get("unique_rate"))
    row_count = _as_int(
        source.get("row_count", source.get("_table_row_count"))
    )
    if unique_rate is not None and row_count and row_count > 40 and unique_rate > 0.5:
        return None
    # A field name and a handful of sampled values are not enough to establish
    # a finite domain. Large tables often expose only a small sample, and
    # treating that sample as an enum creates a self-contradictory completion
    # gate. Require explicit enum/boolean semantics or a connector-provided
    # complete unique_values profile before using sample evidence.
    complete_unique_values = _normalize_values(source.get("unique_values"))
    if not explicit_enum_semantics and not complete_unique_values:
        return None
    if not has_enum_semantics:
        return None

    sample_values, sample_source = _first_values(
        source,
        (
            "unique_values",
            "sample_values",
            "samples",
            "typical_values",
            "top_values",
        ),
    )
    if not sample_values and isinstance(enum_summary, dict):
        sample_values, _ = _first_values(
            enum_summary,
            ("values", "observed_values", "unique_values"),
        )
        if sample_values:
            sample_source = "enum_summary"
    if not sample_values and isinstance(type_evidence, dict):
        sample_values, _ = _first_values(type_evidence, ("sample_values",))
        if sample_values:
            sample_source = "type_evidence.sample_values"
    if _values_contain_corrupted_text(sample_values):
        return None
    if not 2 <= len(sample_values) <= MAX_ENUM_VALUES:
        return None
    return {
        "scope": "sample",
        "source": sample_source,
        "values": sample_values,
    }


def merge_enum_value_evidence(
    items: Iterable[dict[str, Any] | None],
) -> dict[str, Any] | None:
    evidences = [item for item in items if isinstance(item, dict)]
    if not evidences:
        return None
    declared = [item for item in evidences if item.get("scope") == "declared"]
    selected = declared or evidences
    values = _normalize_values(
        [value for item in selected for value in item.get("values") or []]
    )
    if _values_contain_corrupted_text(values):
        return None
    if not 2 <= len(values) <= MAX_ENUM_VALUES:
        return None
    return {
        "scope": "declared" if declared else "sample",
        "source": selected[0].get("source") or "schema",
        "values": values,
    }


def _description_mentions_value(content: str, value: str) -> bool:
    expected = re.sub(r"\s+", "", value).casefold()
    if not expected:
        return False
    for item in re.split(r"[、,，;；]", content):
        token = re.sub(r"\s+", "", item).casefold()
        if token == expected or token.startswith(
            (f"{expected}=", f"{expected}:", f"{expected}：")
        ):
            return True
    return False


def validate_enum_description(
    description: Any,
    evidence: dict[str, Any] | None,
) -> str | None:
    if not evidence:
        return None
    evidence_values = list(evidence.get("values") or [])
    if _values_contain_corrupted_text(evidence_values):
        # 证据本身已损坏：不让 AI 逐字复现一段乱码（它只会照抄或改写后仍对不上）。
        return None
    matches = list(_DOMAIN_RE.finditer(str(description or "").strip()))
    if not matches:
        return "missing_value_domain"
    scope = str(evidence.get("scope") or "sample")
    if scope == "sample":
        # 样本值域只写「样本值：值1、值2」，不得标注「完整值域依据不足」这类内部依据话术
        match = next(
            (item for item in matches if item.group(1) == "样本值"),
            None,
        )
        if match is None:
            return "sample_scope_overstated"
    else:
        match = next(
            (item for item in matches if item.group(1) in {"可选值", "值域"}),
            None,
        )
        if match is None:
            return "declared_domain_not_marked"
    content = match.group(2)
    if not all(
        _description_mentions_value(content, str(value))
        for value in evidence.get("values") or []
    ):
        return "evidence_values_missing"
    return None


_CJK_RE = re.compile(
    r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF"
    r"\U00020000-\U0002A6DF\U0002A700-\U0002B73F]"
)


def _has_cjk(text: Any) -> bool:
    """Return True when the text contains at least one CJK ideograph."""
    return bool(_CJK_RE.search(str(text or "")))


def _enum_map_target_value(value: Any) -> str:
    """Normalize a single enum_map target value for readability checks."""
    if isinstance(value, dict):
        for key in ("value", "label", "name", "text", "target", "key"):
            if value.get(key) not in (None, ""):
                return str(value.get(key))
        return ""
    if value is None or isinstance(value, (list, tuple, set, dict)):
        return ""
    return str(value).strip()


def validate_enum_map_targets_readable(mappings: Any, *, output_kind: str | None = None) -> str | None:
    """Validate that enum_map target values are business-readable Chinese semantics.

    When the source values are technical codes (no CJK, e.g. ``A``/``I``/``P``/
    ``N``), the target values must be business-readable Chinese semantics (e.g.
    ``A=有效``、``I=停用``), not another opaque technical code (``A=active``、
    ``1=1``). When the source values already contain Chinese (semantic→target-code
    direction, e.g. ``待支付=PENDING``), this constraint does not apply because
    the mapping direction is reversed.

    Returns an error message (Chinese) on violation, or ``None`` when acceptable.
    """
    if output_kind not in (None, "label", "code"):
        return "枚举映射 output_kind 只支持 code 或 label"
    if not isinstance(mappings, dict) or not mappings:
        return "枚举映射缺少源值到目标值的映射表"
    if output_kind == "code":
        from math import isfinite

        for value in mappings.values():
            valid = isinstance(value, (str, bool, int, float))
            if not valid or (isinstance(value, float) and not isfinite(value)) or (
                isinstance(value, str) and (not value.strip() or is_text_corrupted(value))
            ):
                return "标准编码必须是非空、有限且无乱码的标量"
        return None

    # 源值本身已损坏（例如从达梦读到的样本值变成 `�`）：这条门禁要求
    # "技术码 → 中文语义"没有意义，直接放行，由结构识别的编码告警暴露。
    if any(is_text_corrupted(str(key)) for key in mappings):
        return None

    targets: list[str] = []
    source_has_cjk = False
    for key, value in mappings.items():
        if isinstance(key, str) and _has_cjk(key):
            source_has_cjk = True
        target = _enum_map_target_value(value)
        if target == "":
            return "枚举映射的目标值为空"
        targets.append(target)

    if not targets:
        return "枚举映射缺少源值到目标值的映射表"
    if any(is_text_corrupted(target) for target in targets):
        return (
            "枚举映射的目标值含乱码替换字符（编码异常）；请先修正源数据或"
            "模型输出的编码，不要反复重生成同样的乱码"
        )

    # 语义→目标编码方向（源值已含中文）：不强制目标值中文。
    if source_has_cjk:
        return None

    # 技术编码→语义方向（源值不含中文）：目标值必须含中文业务可读语义。
    if not any(_has_cjk(target) for target in targets):
        return (
            "枚举映射的目标值必须是中文业务可读语义值（如 A=有效、I=停用、"
            "P=正向、N=负向），不能仍是看不懂的技术码（如 A=active、1=1）"
        )
    return None


_INTERNAL_EVIDENCE_QUALIFIER_RE = re.compile(
    r"[\s；;，,]*完整值域依据不足[\s；;，,]*"
    r"|[\s；;，,]*值域依据不足[\s；;，,]*"
    r"|[\s；;，,]*值域依据不完整[\s；;，,]*"
)

_PLACEHOLDER_RE = re.compile(
    r"不足以(?:确认|支撑|判断|确定|识别)"
    r"|样本不足|数据不足|当前样本不足"
    r"|无法(?:识别|判断|确定|确认)"
    r"|暂无|待补充|待确认"
    r"|无业务含义|无可用信息|未知含义"
)


def sanitize_public_description(text: Any, fallback: str = "") -> str:
    """清理供 M3/JSONRule 等外部系统消费的属性/字段说明。

    本体阶段 description 按依据范围标注（可选值 / 值域 / 样本已观察值），其中
    「样本已观察值」会带「完整值域依据不足」这类内部依据限定语；透传语义识别
    的 LLM 也可能输出「数据不足以支撑 / 无法识别」等占位话术。同步到外部系统
    时必须只保留业务语义，不能把内部话术暴露给最终用户。

    规则：
    - 去掉「完整值域依据不足 / 值域依据不足」等内部依据限定语，保留值域内容本身；
    - 命中「数据不足以支撑 / 无法识别 / 待补充」等占位话术时回退到业务兜底
      （fallback，通常是字段注释或技术名）；
    - 去掉「样本已观察值」的「已观察」依据措辞，改为中性「样本值」。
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


def detect_non_business_description(text: Any) -> str | None:
    """检测中文业务语义注释里是否混入了系统内部/技术性内容。

    本体、本体对象、本体属性的 description 必须只承载业务语义；「完整值域
    依据不足」「样本已观察值」「数据不足以支撑」「当前样本不足以确认字段业务
    含义」「无法识别」等依据状态与占位话术都是系统内部语言，不得写入业务注释。
    返回命中的话术原文（供质检反馈），无问题时返回 None。
    """
    content = str(text or "").strip()
    if not content:
        return None
    if "样本已观察值" in content:
        return "样本已观察值"
    qualifier = _INTERNAL_EVIDENCE_QUALIFIER_RE.search(content)
    if qualifier:
        return qualifier.group(0).strip()
    placeholder = _PLACEHOLDER_RE.search(content)
    if placeholder:
        return placeholder.group(0)
    return None
