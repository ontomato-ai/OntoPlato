"""Deterministic relationship materialization contract helpers."""

from __future__ import annotations

import re
from typing import Any

from services.relationship_source_roles import role_identity_expression
from services.relationship_source_usage import relationship_source_path, source_paths_are_distinct


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def relationship_rule_materialization_driver_table(relationship_rule: Any) -> str:
    """Return the physical table that drives relationship materialization."""

    rule = _as_dict(relationship_rule)
    driver = _as_dict(rule.get("materialization_driver"))
    return str(driver.get("table") or "").strip()


def has_relationship_materialization_driver_table(relationship_rule: Any) -> bool:
    """True when a relationship rule can name the source rows that emit edges."""

    return bool(relationship_rule_materialization_driver_table(relationship_rule))


def non_materialized_relationship(item: Any) -> bool:
    """A deferred definition is not a row writer, even if a legacy rule remains."""
    mode = str(_relationship_value(item, "materialization_mode") or "").strip().lower()
    definition = _as_dict(_relationship_value(item, "relationship_definition"))
    return mode in {"semantic_only", "deferred"} or definition.get("realization") in {"semantic_only", "deferred"}


def requires_relationship_materialization(relationship_rule: Any) -> bool:
    """Return whether a relationship rule is an executable row-materialization rule.

    ``semantic_only`` relationships are ontology facts that stay visible in the
    graph but intentionally have no executable relation dataset in a data-sync
    release, so deterministic gates must not demand a driver table from them.
    """

    rule = _as_dict(relationship_rule)
    if not rule:
        return False
    return str(rule.get("materialization_type") or "").strip().lower() != "semantic_only"


_QUALIFIED_FIELD_EQUALITY_RE = re.compile(
    r"^\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*=\s*"
    r"([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*$"
)


def find_same_table_split_strategy_conflicts(
    relationships: list[Any],
) -> list[dict[str, Any]]:
    """Find tautological same-row joins that lack an explicit split strategy."""

    conflicts: list[dict[str, Any]] = []
    for relationship in relationships:
        rule = _as_dict(_relationship_value(relationship, "relationship_rule"))
        condition = str(rule.get("join_condition") or "").strip()
        if not condition:
            continue
        self_equalities: list[dict[str, str]] = []
        for clause in re.split(r"\s+and\s+", condition, flags=re.IGNORECASE):
            match = _QUALIFIED_FIELD_EQUALITY_RE.fullmatch(clause)
            if not match:
                continue
            left_table, left_field, right_table, right_field = match.groups()
            if (left_table.casefold(), left_field.casefold()) != (
                right_table.casefold(),
                right_field.casefold(),
            ):
                continue
            self_equalities.append(
                {
                    "table_name": left_table,
                    "field_name": left_field,
                    "expression": f"{left_table}.{left_field} = {right_table}.{right_field}",
                }
            )
        if not self_equalities:
            continue
        strategy = str(rule.get("edge_generation_strategy") or "").strip()
        if strategy == "same_table_split":
            continue
        conflicts.append(
            {
                "relationship_key": relationship_identity_key(relationship),
                "edge_generation_strategy": strategy or None,
                "self_equalities": self_equalities,
                "required_strategy": "same_table_split",
            }
        )
    return conflicts


def _relationship_value(relationship: Any, *keys: str) -> Any:
    if isinstance(relationship, dict):
        for key in keys:
            if relationship.get(key) is not None:
                return relationship.get(key)
        return None
    for key in keys:
        value = getattr(relationship, key, None)
        if value is not None:
            return value
    return None


def _relationship_endpoint_key(
    value: Any,
    entity_key_by_id: dict[int, str] | None = None,
) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int)):
        value = (
            getattr(value, "entity_key", None)
            or getattr(value, "name_en", None)
            or getattr(value, "name_zh", None)
            or getattr(value, "id", value)
        )
    if isinstance(value, int) and entity_key_by_id:
        value = entity_key_by_id.get(value, value)
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.rsplit("/", 1)[-1]
    return re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]+", "", text).lower()


def _relationship_display_endpoint(
    value: Any,
    entity_key_by_id: dict[int, str] | None = None,
) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int)):
        value = (
            getattr(value, "entity_key", None)
            or getattr(value, "name_en", None)
            or getattr(value, "name_zh", None)
            or getattr(value, "id", value)
        )
    if isinstance(value, int) and entity_key_by_id:
        return str(entity_key_by_id.get(value, value))
    return str(value or "").strip()


def relationship_identity_key(relationship: Any) -> str:
    """Return the stable ontology relationship key used for upsert replacement."""

    return str(
        _relationship_value(
            relationship,
            "relationship_key",
            "edge_name",
            "predicate_en",
            "name",
        )
        or ""
    ).strip()


def merge_relationship_upserts(
    existing_relationships: list[Any],
    incoming_relationships: list[Any],
) -> list[Any]:
    """Build the final graph after replacing existing rows with matching keys."""

    incoming_keys = {
        relationship_identity_key(relationship)
        for relationship in incoming_relationships
        if relationship_identity_key(relationship)
    }
    return [
        relationship
        for relationship in existing_relationships
        if relationship_identity_key(relationship) not in incoming_keys
    ] + list(incoming_relationships)


_IDENTITY_FIELD_RE = re.compile(r"\{\s*([^{}.\s]+)\.([^{}.\s]+)\s*\}")


def identity_expression_variants(identity_rule: Any) -> list[str]:
    """Return every acceptable identity expression for an entity identity rule.

    For ``multi_table_merge`` objects, ``source_key_mappings`` declare a local
    key per merged source table.  A relationship materialized against one of
    those sources may use that source's local-key expression instead of the
    primary ``id_expression`` (both render the same business identity), so the
    consistency check must accept all of them rather than only the primary one.
    """
    rule = _as_dict(identity_rule)
    primary = str(rule.get("id_expression") or "").strip()
    variants: list[str] = []
    if primary:
        variants.append(primary)
    if str(rule.get("strategy") or rule.get("rule_type") or "").strip().lower() != "multi_table_merge":
        return variants
    mappings = rule.get("source_key_mappings")
    if not isinstance(mappings, list):
        return variants
    primary_fields = [
        str(field).strip()
        for field in (rule.get("source_key_fields") or [])
        if str(field or "").strip()
    ]
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        table = str(mapping.get("table_name") or "").strip()
        fields = [
            str(field).strip()
            for field in (mapping.get("source_key_fields") or [])
            if str(field or "").strip()
        ]
        if not table or not fields or len(fields) != len(primary_fields):
            continue
        alternative = _substitute_identity_source(primary, table, fields)
        if alternative and alternative != primary:
            variants.append(alternative)
    return list(dict.fromkeys(variants))


def _substitute_identity_source(
    expression: str,
    table: str,
    fields: list[str],
) -> str:
    """Rebuild ``expression`` with ``{table.field}`` refs swapped to ``table`` + ``fields``.

    Field references appear in order; each positional field replaces the
    corresponding reference.  Non-reference text (namespace/entity prefix,
    ``hash_v1`` wrapper) is preserved verbatim.  Returns ``""`` when the
    reference count does not match the key-field count (no reliable variant).
    """
    state = {"index": 0}

    def replace(match: re.Match[str]) -> str:
        index = state["index"]
        field = fields[index] if index < len(fields) else match.group(2)
        state["index"] += 1
        return f"{{{table}.{field}}}"

    substituted = _IDENTITY_FIELD_RE.sub(replace, expression)
    if state["index"] != len(fields):
        return ""
    return substituted


def relationship_endpoint_identity_expressions(
    identity_rule: Any, relationship_rule: dict[str, Any], direction: str
) -> list[str]:
    """Return the primary and declared local-key expressions for this endpoint role."""
    return [
        role_identity_expression(expression, relationship_rule, direction)
        for expression in identity_expression_variants(identity_rule)
    ]


def find_relationship_identity_expression_conflicts(
    relationships: list[Any],
    *,
    identity_rules_by_entity: dict[str, dict[str, Any]],
    entity_key_by_id: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    """Find relationship endpoints that do not reuse object identity expressions."""

    normalized_rules = {
        _relationship_endpoint_key(entity_key): _as_dict(identity_rule)
        for entity_key, identity_rule in identity_rules_by_entity.items()
        if _relationship_endpoint_key(entity_key)
    }
    conflicts: list[dict[str, Any]] = []
    for relationship in relationships:
        if non_materialized_relationship(relationship):
            # Semantic edges intentionally have no executable endpoint
            # expressions; identity consistency is enforced when they are
            # later promoted to source-backed materialization.
            continue
        rule = _as_dict(
            _relationship_value(relationship, "relationship_rule")
        )
        for direction, endpoint_keys, expression_key in (
            (
                "source",
                ("source_entity_key", "from_class", "source_entity", "from"),
                "from_id_expression",
            ),
            (
                "target",
                ("target_entity_key", "to_class", "target_entity", "to"),
                "to_id_expression",
            ),
        ):
            endpoint = _relationship_value(relationship, *endpoint_keys)
            identity_rule = normalized_rules.get(
                _relationship_endpoint_key(endpoint, entity_key_by_id)
            )
            expected_variants = relationship_endpoint_identity_expressions(
                identity_rule, rule, direction
            )
            expected = expected_variants[0] if expected_variants else ""
            actual = str(rule.get(expression_key) or "").strip()
            if not expected_variants or actual in expected_variants:
                continue
            conflicts.append(
                {
                    "relationship_key": relationship_identity_key(relationship),
                    "direction": direction,
                    "endpoint": _relationship_display_endpoint(
                        endpoint,
                        entity_key_by_id,
                    ),
                    "expression_key": expression_key,
                    "expected_expression": expected,
                    "accepted_expressions": expected_variants,
                    "actual_expression": actual,
                }
            )
    return conflicts


def find_bidirectional_relationship_conflicts(
    relationships: list[Any],
    *,
    entity_key_by_id: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    """Reject reverse mirrors, while retaining independently bound business paths."""

    seen_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}
    conflicts: list[dict[str, Any]] = []
    reported_pairs: set[tuple[str, str]] = set()
    for relationship in relationships:
        if isinstance(relationship, dict):
            raw_source = _relationship_value(
                relationship,
                "source_entity_key",
                "source_entity",
                "from_class",
                "from",
                "source_entity_id",
            )
            raw_target = _relationship_value(
                relationship,
                "target_entity_key",
                "target_entity",
                "to_class",
                "to",
                "target_entity_id",
            )
        else:
            raw_source = _relationship_value(
                relationship,
                "source_entity_id",
                "source_entity_key",
                "from_class",
                "from",
                "source_entity",
            )
            raw_target = _relationship_value(
                relationship,
                "target_entity_id",
                "target_entity_key",
                "to_class",
                "to",
                "target_entity",
            )
        source_key = _relationship_endpoint_key(raw_source, entity_key_by_id)
        target_key = _relationship_endpoint_key(raw_target, entity_key_by_id)
        if not source_key or not target_key or source_key == target_key:
            continue
        pair = tuple(sorted((source_key, target_key)))
        current = {
            "relationship_key": relationship_identity_key(relationship),
            "source_entity": _relationship_display_endpoint(
                raw_source, entity_key_by_id
            ),
            "target_entity": _relationship_display_endpoint(
                raw_target, entity_key_by_id
            ),
            "predicate_zh": str(
                _relationship_value(
                    relationship, "predicate_zh", "predicate", "desc"
                )
                or ""
            ).strip(),
            "predicate_en": str(
                _relationship_value(
                    relationship, "predicate_en", "relation_type"
                )
                or ""
            ).strip(),
            "direction": (source_key, target_key),
            "_source_path": relationship_source_path(relationship),
            "_inverse_of": str(_relationship_value(relationship, "inverse_of", "inverse_relationship_key", "inverseOf")
                or _as_dict(_relationship_value(relationship, "relationship_rule")).get("inverse_of")
                or _as_dict(_relationship_value(relationship, "relationship_rule")).get("inverse_relationship_key")
                or _as_dict(_relationship_value(relationship, "relationship_rule")).get("inverseOf") or "").strip(),
        }
        for previous in seen_by_pair.get(pair, []):
            if previous["direction"] == current["direction"] or pair in reported_pairs:
                continue
            explicit_inverse = bool(previous["_inverse_of"] and previous["_inverse_of"] == current["relationship_key"]) or bool(current["_inverse_of"] and current["_inverse_of"] == previous["relationship_key"])
            if not explicit_inverse and source_paths_are_distinct(previous["_source_path"], current["_source_path"]):
                continue
            reported_pairs.add(pair)
            conflicts.append(
                {
                    "object_pair": [
                        previous["source_entity"],
                        previous["target_entity"],
                    ],
                    "relationships": [
                        {
                            key: value
                            for key, value in previous.items()
                            if key != "direction" and not key.startswith("_")
                        },
                        {
                            key: value
                            for key, value in current.items()
                            if key != "direction" and not key.startswith("_")
                        },
                    ],
                }
            )
        seen_by_pair.setdefault(pair, []).append(current)
    return conflicts


class BidirectionalRelationshipConflictError(ValueError):
    """Raised when a persisted ontology graph would contain mirror edges."""

    def __init__(self, conflicts: list[dict[str, Any]]):
        self.conflicts = conflicts
        super().__init__(
            f"检测到 {len(conflicts)} 组镜像或未明确来源路径的反向关系；相同来源路径保留一个方向，不同业务路径需明确绑定数据源、表与连接字段。"
        )


__all__ = [
    "BidirectionalRelationshipConflictError",
    "find_bidirectional_relationship_conflicts",
    "find_relationship_identity_expression_conflicts",
    "find_same_table_split_strategy_conflicts",
    "has_relationship_materialization_driver_table",
    "merge_relationship_upserts",
    "relationship_identity_key",
    "relationship_rule_materialization_driver_table",
    "requires_relationship_materialization",
]
