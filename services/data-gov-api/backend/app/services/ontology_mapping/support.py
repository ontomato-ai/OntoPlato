"""本体映射运行契约的纯函数辅助逻辑。"""
import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.services.mapping_value_executor import apply_mapping_transform
from services.platform_object_id import ALGORITHM, render_platform_id
from services.source_value_binding import canonical_identity_value


def _identity_rule_is_deterministic(identity_rule: Any) -> bool:
    if not isinstance(identity_rule, dict):
        return False
    strategy = str(identity_rule.get("strategy") or identity_rule.get("rule_type") or "").strip()
    if strategy == "identity_unresolved" or identity_rule.get("needs_confirmation") is True:
        return False
    fields = [str(field).strip() for field in (identity_rule.get("source_key_fields") or []) if str(field).strip()]
    expression = str(identity_rule.get("id_expression") or "").strip()
    primary_source_table = str(identity_rule.get("primary_source_table") or "").strip()
    if not (strategy and fields and expression and primary_source_table):
        return False
    if re.search(
        r"\b(?:uuid(?:1|4)?|random|rand|now)\s*\(|\bcurrent_(?:timestamp|time|date)\b|"
        r"\{(?:row_index|batch_id|run_id|current_time)\}",
        expression,
        flags=re.IGNORECASE,
    ):
        return False
    if strategy == "multi_table_merge":
        mappings = identity_rule.get("source_key_mappings")
        if not isinstance(mappings, list) or len(mappings) < 2:
            return False
        valid_mappings = [item for item in mappings if isinstance(item, dict)]
        if len(valid_mappings) != len(mappings):
            return False
        if any(
            not str(item.get("table_name") or "").strip()
            or len([field for field in (item.get("source_key_fields") or []) if str(field).strip()]) != len(fields)
            for item in valid_mappings
        ):
            return False
        if primary_source_table.lower() not in {
            str(item.get("table_name") or "").strip().lower()
            for item in valid_mappings
        }:
            return False
    return True


def _collect_identity_publish_blockers(model_json: Dict[str, Any], definitions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    classes = {
        str(item.get("class_name") or "").strip(): item
        for item in (model_json.get("classes") or [])
        if isinstance(item, dict) and str(item.get("class_name") or "").strip()
    }
    target_classes = sorted({
        str((item.get("target") if isinstance(item.get("target"), dict) else {}).get("class_name") or "").strip()
        for item in definitions or []
        if isinstance(item, dict)
        and not item.get("scope_suppressed", False)
        and item.get("status") not in ("ignored", "unresolved", "deleted", "rejected")
        and str((item.get("target") if isinstance(item.get("target"), dict) else {}).get("class_name") or "").strip()
    })
    blockers: List[Dict[str, Any]] = []
    for class_name in target_classes:
        class_item = classes.get(class_name) or {}
        if not class_item:
            continue
        identity_rule = class_item.get("identity_rule") if isinstance(class_item, dict) else {}
        if _identity_rule_is_deterministic(identity_rule):
            continue
        blockers.append({
            "class_name": class_name,
            "source_table": (identity_rule or {}).get("primary_source_table") if isinstance(identity_rule, dict) else None,
            "reason": "对象身份规则未解析，无法生成稳定本体对象 ID",
            "severity": "blocking",
        })
    return blockers

def _apply_mapping_transform(raw_value: Any, definition: Dict[str, Any], row_data: Optional[Dict[str, Any]] = None) -> Any:
    return apply_mapping_transform(raw_value, definition, row_data=row_data)


def _json_safe_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe_value(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe_value(item) for item in value]
    return value


def _normalize_relationship_join_conditions(value: Any) -> List[Dict[str, Any]]:
    """将关系连接条件统一成结构化列表。

    只做结构归一，不做业务语义推断。
    """
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    normalized: List[Dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            from_table = str(item.get("from_table") or item.get("left_table") or item.get("source_table") or "").strip()
            from_field = str(item.get("from_field") or item.get("left_field") or item.get("source_field") or "").strip()
            to_table = str(item.get("to_table") or item.get("right_table") or item.get("target_table") or "").strip()
            to_field = str(item.get("to_field") or item.get("right_field") or item.get("target_field") or "").strip()
        elif isinstance(item, str):
            parts = re.split(r"\s*=\s*", item.strip(), maxsplit=1)
            if len(parts) != 2:
                continue
            left_table, left_field = ("", "")
            right_table, right_field = ("", "")
            if "." in parts[0]:
                left_table, left_field = [part.strip() for part in parts[0].rsplit(".", 1)]
            if "." in parts[1]:
                right_table, right_field = [part.strip() for part in parts[1].rsplit(".", 1)]
            from_table, from_field, to_table, to_field = left_table, left_field, right_table, right_field
        else:
            continue

        if from_table and from_field and to_table and to_field:
            normalized.append({
                "from_table": from_table,
                "from_field": from_field,
                "to_table": to_table,
                "to_field": to_field,
            })
    return normalized


def _render_identity_expression(
    expression: Any,
    *,
    namespace: str,
    row_by_table: Dict[str, Dict[str, Any]],
    entity_key: str | None = None,
) -> Optional[str]:
    if not isinstance(expression, str) or not expression.strip():
        return None
    if expression.startswith(ALGORITHM + "("):
        return render_platform_id(expression, row_by_table)
    rendered = expression.replace("{namespace}", namespace).replace("{datagov}", namespace)
    expected_entity = str(entity_key or "").strip()
    expected_entity_token = re.sub(r"[^A-Za-z0-9]+", "", expected_entity).casefold()
    if expected_entity_token:
        expected_entity_literal = expected_entity.rsplit("/", 1)[-1]

        def replace_entity_prefix(match: re.Match[str]) -> str:
            token = re.sub(r"[^A-Za-z0-9]+", "", match.group(1)).casefold()
            return expected_entity_literal if token == expected_entity_token else match.group(0)

        rendered = re.sub(r"\{([^{}]+)\}(?=:)", replace_entity_prefix, rendered)

    def resolve_token(token: str) -> Any:
        if re.fullmatch(r"datasource_\d+", str(token or "").strip()):
            return str(token).strip()
        if "." not in token:
            return None
        table_name, field_name = token.split(".", 1)
        row = row_by_table.get(str(table_name).strip())
        if not isinstance(row, dict):
            return None
        value = row.get(str(field_name).strip())
        if value in (None, ""):
            return None
        return _json_safe_value(canonical_identity_value(value))

    # Historical single-field rules may store the token without braces.
    if re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*", rendered):
        value = resolve_token(rendered)
        return str(value).strip() or None if value is not None else None

    # hash_v1 uses the ordered source values rather than a delimiter-joined
    # string, so values containing separators cannot collapse to the same ID.
    hash_pattern = re.compile(r"\bhash(?:_v1)?\(([^()]*)\)", re.IGNORECASE)
    while True:
        match = hash_pattern.search(rendered)
        if not match:
            break
        tokens = [part.strip().strip("{}").strip() for part in match.group(1).split(",") if part.strip()]
        if not tokens:
            return None
        components: List[Any] = []
        for token in tokens:
            value = resolve_token(token)
            if value is None:
                return None
            components.append(value)
        canonical = json.dumps(
            {"algorithm": "sha256-128-v1", "values": components},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
        rendered = rendered[: match.start()] + digest + rendered[match.end() :]

    missing = False

    def substitute(match: re.Match[str]) -> str:
        nonlocal missing
        value = resolve_token(match.group(1))
        if value is None:
            missing = True
            return ""
        return str(value).strip()

    result = re.sub(r"\{([^{}]+)\}", substitute, rendered).strip()
    return None if missing or not result else result
