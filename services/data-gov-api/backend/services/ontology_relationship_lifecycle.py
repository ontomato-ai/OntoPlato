"""Lifecycle contract for formal ontology relationships.

The ontology relationship row stores two deliberately separate concerns:
the semantic edge (which may be useful before data is available) and the
optional source-backed rule that can materialize edge instances.  All write
boundaries use this module so API, Repository and Harness tools cannot derive
different lifecycle states for the same payload.
"""

from __future__ import annotations

from typing import Any, Mapping

from services.relationship_validation_evidence import relationship_source_evidence_state

MATERIALIZATION_MODES = ("semantic_only", "source_backed", "deferred")
MATERIALIZATION_STATUSES = (
    "not_required",
    "pending",
    "validated",
    "blocked",
    "stale",
)
SEMANTIC_STRENGTHS = ("strong", "medium", "weak")
RELATIONSHIP_RULE_VERSION = "relationship_rule/v2"

_RULE_FIELDS = ("join_condition", "from_id_expression", "to_id_expression")


class RelationshipLifecycleError(ValueError):
    """Raised when a relationship mixes semantic and execution contracts."""

    def __init__(self, message: str, *, issues: list[dict[str, Any]] | None = None):
        self.issues = [dict(item) for item in (issues or [])]
        super().__init__(message)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _source_field_ref_identity(value: Any) -> tuple[str, str] | None:
    """Return the stable table/field identity used to reconcile form refs.

    ``datasource_id`` is deliberately excluded: this helper is only used to
    recover a missing binding from the already-authoritative persisted ref. An
    explicitly supplied datasource id remains a material binding change.
    """

    if not isinstance(value, Mapping):
        return None
    table_name = _text(value.get("table_name") or value.get("table"))
    field_name = _text(value.get("field_name") or value.get("field"))
    if not table_name or not field_name:
        return None
    return table_name.lower(), field_name.lower()


def _has_bound_datasource(value: Mapping[str, Any]) -> bool:
    try:
        return int(value.get("datasource_id") or 0) > 0
    except (TypeError, ValueError):
        return False


def _restore_missing_source_bindings(current: Any, existing: Any) -> list[Any]:
    """Preserve authoritative source metadata for stale editor representations.

    Relation forms historically serialized the same table/field pair without
    ``datasource_id`` after validation. That representation does not express a
    binding change, so carry forward only the missing metadata from one exact
    existing table/field match. Ambiguous, changed, and explicitly rebound refs
    are left untouched and will therefore still invalidate validation.
    """

    current_refs = _list(current)
    existing_by_identity: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for ref in _list(existing):
        identity = _source_field_ref_identity(ref)
        if identity is not None and isinstance(ref, Mapping) and _has_bound_datasource(ref):
            existing_by_identity.setdefault(identity, []).append(ref)

    restored: list[Any] = []
    for ref in current_refs:
        if not isinstance(ref, Mapping) or _has_bound_datasource(ref):
            restored.append(ref)
            continue
        candidates = existing_by_identity.get(_source_field_ref_identity(ref) or (), [])
        if len(candidates) != 1:
            restored.append(ref)
            continue
        persisted = candidates[0]
        # Do not overwrite any explicit form value; only fill metadata absent
        # from the UI's older source-reference shape.
        restored.append({
            **dict(ref),
            **{
                key: persisted.get(key)
                for key in ("datasource_id", "schema_name", "table_ref")
                if not _text(ref.get(key)) and persisted.get(key) is not None
            },
        })
    return restored


def relationship_rule_is_complete(value: Any) -> bool:
    """Return whether a rule has the minimum deterministic join contract."""

    rule = _dict(value)
    if any(not _text(rule.get(field)) for field in _RULE_FIELDS):
        return False
    driver = _dict(rule.get("materialization_driver"))
    return bool(_text(driver.get("table")))


def relationship_rule_issues(value: Any) -> list[dict[str, Any]]:
    """Return stable, user-facing issues without mutating the supplied rule."""

    rule = _dict(value)
    if not rule:
        return [
            {
                "code": "relationship_rule_missing",
                "severity": "error",
                "message": "source_backed 关系尚未配置数据生成规则。",
                "missing_fields": list(_RULE_FIELDS) + ["materialization_driver.table"],
            }
        ]
    missing = [field for field in _RULE_FIELDS if not _text(rule.get(field))]
    driver = _dict(rule.get("materialization_driver"))
    if not _text(driver.get("table")):
        missing.append("materialization_driver.table")
    if not missing:
        return []
    return [
        {
            "code": "relationship_rule_incomplete",
            "severity": "error",
            "message": "source_backed 关系的数据生成规则尚未完整。",
            "missing_fields": missing,
        }
    ]


def _binding_changed(current: Mapping[str, Any], existing: Mapping[str, Any]) -> bool:
    """Detect changes that invalidate a previously validated source rule."""

    comparable = (
        "source_entity_key",
        "target_entity_key",
        "from_class",
        "to_class",
        "relationship_definition",
        "relationship_mapping",
        "relationship_rule",
        "source_field_refs",
        "source_fields",
        "source_scope_hash",
        "schema_fingerprint",
    )
    for key in comparable:
        if key not in current:
            continue
        if key == 'relationship_mapping' and not current.get(key) and not existing.get(key):
            continue
        if current.get(key) != existing.get(key):
            return True
    return False


def _has_source_validation_evidence(value: Any) -> bool:
    """Only preserve ``validated`` when a deterministic source audit exists."""

    return relationship_source_evidence_state({"evidence_refs": value})["current"]


def _normalize_rule(value: Any) -> dict[str, Any]:
    rule = _dict(value)
    if not rule:
        return {}
    return rule


def version_relationship_rule(value: Any) -> dict[str, Any]:
    """Return a persistence-ready v2 rule without dropping legacy keys."""

    rule = _normalize_rule(value)
    if rule:
        rule.setdefault("version", RELATIONSHIP_RULE_VERSION)
    return rule


def normalize_relationship_lifecycle(
    payload: Mapping[str, Any] | None,
    *,
    existing: Mapping[str, Any] | None = None,
    default_mode: str = "source_backed",
    reject_weak: bool = False,
) -> dict[str, Any]:
    """Normalize one relationship payload and derive its safe lifecycle state.

    Missing mode intentionally defaults to ``source_backed``.  This is a
    compatibility-safe choice for historical AI writes: old rows must never
    become publishable merely because a new column was introduced.  The manual
    API can explicitly submit ``semantic_only`` for a semantic edge.
    """

    raw = dict(payload or {})
    previous = dict(existing or {})
    definition = raw.get('relationship_definition') if 'relationship_definition' in raw else previous.get('relationship_definition')
    if definition:
        from services.object_relationship_definition import normalize_relationship_definition
        try:
            definition = normalize_relationship_definition(definition)
        except ValueError as exc:
            raise RelationshipLifecycleError(str(exc)) from exc
        realization = definition['realization']
        raw['materialization_mode'] = {'deferred': 'deferred', 'materialize': 'source_backed', 'semantic_only': 'semantic_only'}[realization]
        raw['relationship_definition'] = definition
        # 用户维护对象级定义；来源规则只能由编译器生成，不接受客户端伪造执行状态。
        raw['relationship_rule'] = {}
        raw['source_field_refs'] = []
        raw['materialization_status'] = 'not_required' if realization == 'semantic_only' else 'pending'
    explicit_mode = _text(raw.get("materialization_mode"))
    mode = explicit_mode or _text(previous.get("materialization_mode")) or default_mode
    if mode not in MATERIALIZATION_MODES:
        raise RelationshipLifecycleError(
            f"materialization_mode 必须是 {', '.join(MATERIALIZATION_MODES)}。"
        )

    rule_input = raw.get("relationship_rule")
    if (
        rule_input is None
        and "relationship_rule" not in raw
        and explicit_mode != "semantic_only"
    ):
        rule_input = previous.get("relationship_rule")
    rule = _normalize_rule(rule_input)
    if mode == "semantic_only" and rule:
        raise RelationshipLifecycleError(
            "semantic_only 关系不能同时保存 relationship_rule；请切换为 source_backed。"
        )

    strength = _text(raw.get("semantic_strength")) or _text(
        previous.get("semantic_strength")
    ) or "medium"
    if strength not in SEMANTIC_STRENGTHS:
        raise RelationshipLifecycleError(
            f"semantic_strength 必须是 {', '.join(SEMANTIC_STRENGTHS)}。"
        )
    if reject_weak and strength == "weak":
        raise RelationshipLifecycleError(
            "弱关系不能直接写入正式本体；请补充业务依据、改进谓词/端点，或将其留在候选评估中。"
        )

    result = dict(raw)
    from services.object_relationship_binding import normalize_relationship_mapping
    try:
        result['relationship_mapping'] = normalize_relationship_mapping(
            raw.get('relationship_mapping') if 'relationship_mapping' in raw else previous.get('relationship_mapping') or {})
    except ValueError as exc:
        raise RelationshipLifecycleError(str(exc)) from exc
    result["relationship_rule"] = rule
    result["materialization_mode"] = mode
    result["semantic_strength"] = strength
    result["decision_reason"] = (
        raw.get("decision_reason")
        if "decision_reason" in raw
        else previous.get("decision_reason")
    )
    result["evidence_refs"] = _list(
        raw.get("evidence_refs")
        if "evidence_refs" in raw
        else previous.get("evidence_refs")
    )
    result["source_field_refs"] = _list(
        raw.get("source_field_refs")
        if "source_field_refs" in raw
        else raw.get("source_fields")
        if "source_fields" in raw
        else previous.get("source_field_refs") or previous.get("source_fields")
    )
    result["source_field_refs"] = _restore_missing_source_bindings(
        result["source_field_refs"],
        previous.get("source_field_refs") or previous.get("source_fields"),
    )
    from services.relationship_source_roles import bind_relationship_role_refs
    result = bind_relationship_role_refs(result)
    for key in ("source_scope_hash", "schema_fingerprint"):
        value = raw.get(key) if key in raw else previous.get(key)
        # 编辑弹框的保存载荷经常不携带校验后写入的指纹（前端表单没有这两项）；
        # 空值视为“未提供”，保留已有指纹，避免一次无关保存把 validated 关系打成 stale。
        if value is None or (isinstance(value, str) and not value.strip()):
            value = previous.get(key)
        result[key] = _text(value) or None

    if definition:
        result['relationship_definition'] = definition
        result['source_scope_hash'] = None
        result['schema_fingerprint'] = None
        result['materialization_status'] = 'not_required' if mode == 'semantic_only' else 'pending'
        return result

    if mode == "deferred":
        result['relationship_rule'] = {}
        result['materialization_status'] = 'pending'
        return result

    if mode == "semantic_only":
        if not _text(result.get("decision_reason")) and not result["evidence_refs"]:
            raise RelationshipLifecycleError(
                "semantic_only 关系必须提供 decision_reason 或 evidence_refs。"
            )
        # A semantic-only relation must not retain stale source bindings from
        # a previous source-backed edit.
        result["source_field_refs"] = []
        result["source_scope_hash"] = None
        result["schema_fingerprint"] = None
        result["materialization_status"] = "not_required"
        return result

    requested_status = _text(raw.get("materialization_status"))
    previous_status = _text(previous.get("materialization_status"))
    changed = bool(previous) and _binding_changed(result, previous)
    if (
        previous_status == "validated"
        and not changed
        and _has_source_validation_evidence(previous.get("evidence_refs"))
    ):
        # Preserve an existing evidence-backed validation on unrelated edits.
        # A client must never be able to manufacture this state on a new row.
        status = "validated"
    elif previous_status == "validated":
        # Unchanged legacy evidence is stale too: it did not prove real
        # endpoint presence and cannot be revived by an ordinary edit/import.
        status = "stale"
    elif changed:
        status = "pending"
    elif requested_status in {"blocked", "stale", "pending"}:
        status = requested_status
    elif requested_status == "validated" and _has_source_validation_evidence(result.get("evidence_refs")):
        # 版本回退/快照导入等无 previous 的场景：快照里已携带
        # validated 状态 + 确定性来源校验依据（relationship_source_validation），
        # 应原样保留，避免「回退后关系物化被打回 pending」。
        status = "validated"
    elif requested_status == "validated" and relationship_source_evidence_state(result)["reason"] != "source_validation_missing":
        status = "stale"
    else:
        # Rule completeness proves only that the relation can be checked. It
        # does not prove that current source rows join or yield endpoint IDs.
        status = "pending"
    result["materialization_status"] = status
    return result


def validate_relationship_lifecycle(
    payload: Mapping[str, Any] | None,
    *,
    persist_status: bool = False,
) -> dict[str, Any]:
    """Run the deterministic structural check for one normalized relation."""

    try:
        normalized = normalize_relationship_lifecycle(payload or {}, reject_weak=True)
    except RelationshipLifecycleError as exc:
        raw = dict(payload or {})
        issue = {
            "code": "relationship_lifecycle_invalid",
            "severity": "error",
            "message": str(exc),
        }
        return {
            "passed": False,
            "materialization_mode": _text(raw.get("materialization_mode")) or "source_backed",
            "materialization_status": "blocked",
            "issues": [issue],
            "normalized": raw,
        }
    mode = normalized["materialization_mode"]
    if normalized.get('relationship_definition'):
        return {'passed': True, 'definition_valid': True, 'instances_verified': False,
            'materialization_mode': mode, 'materialization_status': normalized['materialization_status'],
            'issues': [], 'normalized': normalized}
    if mode == "semantic_only":
        return {
            "passed": True,
            "materialization_mode": mode,
            "materialization_status": "not_required",
            "issues": [],
            "normalized": normalized,
        }
    issues = relationship_rule_issues(normalized.get("relationship_rule"))
    # Structural success remains pending until the repository records actual
    # source-data evidence through ontology_relationship_validation.
    status = "pending" if not issues else "blocked"
    normalized["materialization_status"] = status
    return {
        "passed": not issues,
        "materialization_mode": mode,
        "materialization_status": status,
        "issues": issues,
        "normalized": normalized,
    }


__all__ = [
    "MATERIALIZATION_MODES",
    "MATERIALIZATION_STATUSES",
    "RELATIONSHIP_RULE_VERSION",
    "RelationshipLifecycleError",
    "normalize_relationship_lifecycle",
    "relationship_rule_is_complete",
    "relationship_rule_issues",
    "version_relationship_rule",
    "validate_relationship_lifecycle",
]
