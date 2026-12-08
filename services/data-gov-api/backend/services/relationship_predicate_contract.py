"""Deterministic pure-predicate validation shared by knowledge and ontology."""

from __future__ import annotations

import re
from typing import Any, Literal, Sequence


RelationshipPredicateLanguage = Literal["zh", "en"]


class RelationshipPredicateContractError(ValueError):
    """Raised when a relationship name is not a reusable pure predicate."""


def _compact(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def _camel_tokens(value: str) -> list[str]:
    return [
        token.casefold()
        for token in re.findall(
            r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+",
            value,
        )
        if token
    ]


def _validate_endpoint_repetition(
    predicate: str,
    *,
    language: RelationshipPredicateLanguage,
    endpoint_names: Sequence[Any],
    field_name: str,
) -> None:
    compact_predicate = _compact(predicate)
    predicate_folded = compact_predicate.casefold()
    predicate_tokens = _camel_tokens(compact_predicate) if language == "en" else []

    for raw_endpoint in endpoint_names:
        endpoint = _compact(raw_endpoint)
        if len(endpoint) < 2:
            continue
        endpoint_folded = endpoint.casefold()
        if language == "zh":
            if endpoint_folded in predicate_folded:
                raise RelationshipPredicateContractError(
                    f"{field_name} 关系谓词重复了关系两端：{endpoint}"
                )
            endpoint_suffixes = {
                endpoint_folded[start:]
                for start in range(1, len(endpoint_folded) - 1)
            }
            if any(suffix in predicate_folded for suffix in endpoint_suffixes):
                raise RelationshipPredicateContractError(
                    f"{field_name} 关系谓词拼接了关系两端中的名词：{endpoint}"
                )
            continue

        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", endpoint):
            continue
        endpoint_tokens = _camel_tokens(endpoint)
        repeated = False
        if len(endpoint_tokens) == 1:
            repeated = endpoint_tokens[0] in predicate_tokens
        elif endpoint_tokens:
            width = len(endpoint_tokens)
            repeated = any(
                predicate_tokens[index : index + width] == endpoint_tokens
                for index in range(len(predicate_tokens) - width + 1)
            )
        repeated_token = any(
            token in predicate_tokens
            for token in endpoint_tokens
            if len(token) >= 3
        )
        if repeated or repeated_token:
            raise RelationshipPredicateContractError(
                f"{field_name} 关系谓词拼接了关系两端：{endpoint}"
            )


def normalize_relationship_predicate(
    value: Any,
    *,
    language: RelationshipPredicateLanguage | None = None,
    endpoint_names: Sequence[Any] = (),
    field_name: str = "predicate",
) -> str:
    """Strip and validate one Chinese or English relationship predicate.

    只做不依赖业务词表的确定性格式校验：非空、英文字符格式、长度上限、以及
    谓词不能把端点名词拼进去（那是同一关系的自指，不是独立语义）。**不做**任何
    「泛化兜底/被动结构/名词尾巴」这类关键词枚举——接入方在关系 Sheet 里填了什么
    谓词（含「关联」「归属于」这类词）就如实接受，写入本体不被这类枚举拦截。
    """

    predicate = str(value or "").strip()
    if not predicate:
        raise RelationshipPredicateContractError(f"{field_name} 关系谓词不能为空")
    if language is None:
        # 2026-10-15：原判定是 `re.fullmatch(r"[A-Za-z0-9_.\-\s]+")` ⇒ 只要含一个符号（如 `bad!key`）就被当成"中文"
        # 走中文分支放行。改成**按有没有中文字符**判定：没有中文就按英文规则校验（拦掉符号垃圾）。
        language = "zh" if re.search(r"[\u4e00-\u9fff]", predicate) else "en"

    if language == "en":
        # 2026-10-15 真机（项目 507，编辑关系）：这条原先**禁下划线**（`[A-Za-z][A-Za-z0-9\s\-]*`），
        # 但平台自己产出的英文谓词全是 snake_case —— AI 建议/关系命名给的是 `has_purchase_order`，
        # 本体里既有的也是 `bom_contains_bom_line` / `md_material_to_md_supplier` / `vehicle_model_defines_bom`，
        # 而 `predicate_en` 就是关系的**技术键**（关系 key / M3 关系标识）。规则与产物互相打脸：
        # 用户被自己的 AI 结果卡住、且不知道该改成什么（提示只说"不要下划线"，没人告诉他该填什么）。
        # ⇒ 放开下划线（与连字符同视为合法技术分隔符），仍然拦非英文、数字开头与其它符号。
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9\s_\-]*", predicate):
            raise RelationshipPredicateContractError(
                f"{field_name} 必须是以英文字母开头的谓词（可用空格、下划线、连字符，不能有其它符号）"
            )
    else:
        compact_predicate = _compact(predicate)
        if len(compact_predicate) > 12:
            raise RelationshipPredicateContractError(
                f"{field_name} 关系谓词过长，必须使用简短纯谓词"
            )

    _validate_endpoint_repetition(
        predicate,
        language=language,
        endpoint_names=endpoint_names,
        field_name=field_name,
    )
    return predicate
