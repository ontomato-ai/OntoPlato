from __future__ import annotations

from typing import Any

from fastapi import HTTPException


IDENTITY_CONFLICT_POLICY_BLOCK = "block"
IDENTITY_CONFLICT_POLICY_EXCLUDE = "exclude_conflicting_objects"
IDENTITY_CONFLICT_POLICIES = {
    IDENTITY_CONFLICT_POLICY_BLOCK,
    IDENTITY_CONFLICT_POLICY_EXCLUDE,
}
SUPPORTED_ISSUE_PUBLISH_POLICIES = frozenset({
    IDENTITY_CONFLICT_POLICY_EXCLUDE,
})
TARGET_ELIGIBILITY_STATES = frozenset({"ready", "blocked", "stale", "not_evaluated"})

# 允许用户选择「跳过该问题影响的部分继续同步」的问题码与跳过粒度。
# 未列入此表的问题码始终硬阻断（如整体性基础设施/契约错误）。
ISSUE_SKIP_LEVELS: dict[str, str] = {
    # 属性级：跳过该对象的该属性写入，其余数据继续。
    "mapping_ir_missing": "attribute",
    "mapping_rule_dry_run_required": "attribute",
    "mapping_ir_target_type_stale": "attribute",
    "mapping_rule_version_unbound": "attribute",
    "mapping_rule_version_not_executable": "attribute",
    # 映射覆盖（历史 code，候选收集已统一为 source_field_coverage_incomplete）
    "mapping_coverage_incomplete": "attribute",
    "source_schema_not_found": "attribute",
    "source_schema_ambiguous": "attribute",
    "source_field_not_found": "attribute",
    "source_field_ambiguous": "attribute",
    "source_type_evidence_missing": "attribute",
    "mapping_target_class_unresolved": "attribute",
    # 源字段覆盖（本体完成校验同步子集口径，与 mapping_coverage_incomplete 同粒度）
    "source_field_coverage_incomplete": "attribute",
    # 关系级：跳过这些关系的物化，对象数据继续。
    "relationship_materialization_not_validated": "relationship",
    "relationship_materialization_driver_missing": "relationship",
    "relationship_materialization_data_blocked": "relationship",
    "relationship_source_class_unresolved": "relationship",
    "relationship_target_class_unresolved": "relationship",
    "missing_relationship_key": "relationship",
    "duplicate_m3_relation_name": "relationship",
    # 关系结构（本体完成校验同步子集口径：端点/谓词/物化规则/驱动表/自连接/双向重复/标识重复）
    "missing_relationship_source": "relationship",
    "missing_relationship_target": "relationship",
    "missing_relationship_predicate": "relationship",
    "missing_relationship_rule": "relationship",
    "missing_relationship_materialization_driver_table": "relationship",
    "same_table_split_strategy_required": "relationship",
    "bidirectional_duplicate_relationships": "relationship",
    "duplicate_m3_relationship_key": "relationship",
    "relationship_rule_endpoint_mismatch": "relationship",
    "relationship_rule_identity_expression_mismatch": "relationship",
    # 类级：跳过该对象的全部数据，其余对象与关系继续。
    "missing_identity_rule": "class",
    "constant_materialized_identity": "class",
    "missing_m3_class_name": "class",
    "ambiguous_m3_class_alias": "class",
    "duplicate_m3_class_nickname": "class",
    # 身份规则/身份源数据（本体完成校验同步子集口径）
    "non_deterministic_identity_rule": "class",
    "invalid_identity_source_key_mappings": "class",
    "identity_source_schema_not_found": "class",
    "identity_source_schema_ambiguous": "class",
    "identity_source_schema_unavailable": "class",
    "identity_source_field_not_found": "class",
    "identity_expression_field_not_found": "class",
    "identity_source_data_unavailable": "class",
    "empty_materialized_identity": "class",
    "identity_field_mapping_out_of_sync": "class",
}


def issue_skip_level(code: str) -> str | None:
    return ISSUE_SKIP_LEVELS.get(str(code or "").strip())


def _issue_text(value: Any) -> str:
    return str(value or "").strip()


def _issue_class_name(issue: dict[str, Any]) -> str:
    details = issue.get("details") if isinstance(issue.get("details"), dict) else {}
    target = issue.get("target")
    if isinstance(target, dict):
        return _issue_text(
            target.get("class_name") or target.get("entity_key") or target.get("target_object")
        )
    # 平台 `_issue(target_type="entity", target=<对象 key>)` 形状：标量 target 就是对象标识
    # （身份类问题全线用它；不认这种形状的话，被忽略的问题会跳过范围为空 → 真机表现为
    # "忽略了但同步仍整条失败"，2026-09-21 ⑮）。
    if isinstance(target, str) and str(issue.get("target_type") or "").strip().lower() in {
        "entity",
        "object",
        "ontology_entity",
    }:
        return _issue_text(target)
    return _issue_text(
        issue.get("target_object")
        or issue.get("entity_key")
        or issue.get("class_name")
        or details.get("target_object")
        or details.get("class_name")
    )


def _issue_field_name(issue: dict[str, Any]) -> str:
    details = issue.get("details") if isinstance(issue.get("details"), dict) else {}
    target = issue.get("target")
    if isinstance(target, dict):
        return _issue_text(
            target.get("field_name") or target.get("attribute_name") or target.get("target_field")
        )
    return _issue_text(
        issue.get("target_field")
        or issue.get("field_name")
        or details.get("target_field")
        or details.get("field_name")
    )


def _issue_relationship_key(issue: dict[str, Any]) -> str:
    details = issue.get("details") if isinstance(issue.get("details"), dict) else {}
    names = (
        details.get("relationship_names")
        or issue.get("relationship_names")
        or []
    )
    first_name = _issue_text((names[0]) if isinstance(names, list) and names else "")
    return _issue_text(
        issue.get("relationship_key")
        or issue.get("relation_name")
        or issue.get("edge_name")
        or first_name
    )


_IDENTITY_DATA_SKIP_CODES = {
    'missing_identity_rule', 'invalid_platform_identity', 'constant_materialized_identity',
    'non_deterministic_identity_rule', 'invalid_identity_source_key_mappings',
    'identity_source_schema_not_found', 'identity_source_schema_unavailable',
    'identity_source_field_not_found', 'identity_expression_field_not_found',
    'identity_source_data_unavailable', 'empty_materialized_identity',
    'identity_field_mapping_out_of_sync',
}


def dispatch_scope_skips(plan, receipts, sync_scope=None):
    """Filter findings through the same object and relationship selection as the writer."""
    from app.pipeline.orchestrator import resolve_pipeline_scope

    release = plan.get("release_scope") or {}
    scope = {**release, **(sync_scope or {})}
    api = release.get("api_source_sync") or {}
    if not receipts:
        return receipts
    narrowed_sources = release.get("scope_type") == "incremental" or release.get("source_tables") or release.get("source_revisions")
    if scope.get("selected_classes") or api.get("resource_binding_ids") or api.get("resource_binding_id") or narrowed_sources:
        execution = resolve_pipeline_scope(plan, scope, validate_sources=False)
        classes = execution["enabled_classes"]
        if classes is None and narrowed_sources and not api:
            classes = execution.get("source_backed_classes")
        if classes is not None:
            ontology = plan.get("ontology") or {}
            outside = {str(item[key]).casefold() for item in ontology.get("classes") or []
                       if (item.get("class_name") or item.get("entity_key")) not in classes
                       for key in ("class_name", "entity_key") if item.get(key)}
            excluded = set(execution.get("skipped_api_relations") or []) | set(execution.get("skipped_relationship_keys") or [])
            for edge in ontology.get("relationships") or ontology.get("relations") or []:
                endpoints = {edge.get("from_class"), edge.get("to_class")}
                seeds = execution["relation_scope_classes"]
                # A delta may contain just the middle-table driver. Its relation evidence
                # remains in scope even when neither endpoint is materialized as an object.
                if execution["enabled_classes"] is not None and (
                        (seeds is not None and endpoints.isdisjoint(seeds))
                        or any(str(name or "").casefold() in outside for name in endpoints)):
                    excluded.add(edge.get("relationship_key") or edge.get("edge_name"))
            return [item for item in receipts if _issue_text(_issue_class_name(item)).casefold() not in outside
                    and not (item.get("relationship_key") and item["relationship_key"] in excluded)]
    return _legacy_api_scope_skips(plan, receipts)


def _legacy_api_scope_skips(plan, receipts):
    """Keep quality omissions in the frozen API read scope; retain unassigned findings."""
    from app.pipeline.mapping_ir import _canonical_source_token, _class_identity_rule

    release = plan.get('release_scope') or {}
    api = release.get('api_source_sync') or {}
    if not receipts or not release.get('api_source_dispatch_key') or not api:
        return receipts
    resources = [*(api.get('resource_ids') or []), api.get('resource_id')]
    resources.extend(item.get('resource_id') for item in api.get('resources') or [] if isinstance(item, dict))
    tables = {_canonical_source_token(value) for value in resources if value}
    if not tables:
        return receipts
    # Joined and lookup sources in the plan can still affect the selected objects.
    for scan in plan.get('sources') or []:
        tables.update(_canonical_source_token(scan[key]) for key in
                      ('table_name', 'table_ref', 'scan_alias', 'source_alias', 'alias') if scan.get(key))
    ontology = plan.get('ontology') or {}
    outside = set()
    selected = {str(name).casefold() for name in release.get('selected_classes') or []}
    for item in ontology.get('classes') or []:
        identity = _class_identity_rule(item)
        primary = _canonical_source_token(identity.get('primary_source_table'))
        alternate = {_canonical_source_token(ref.get('table_name')) for ref in identity.get('source_key_mappings') or []
                     if isinstance(ref, dict)}
        if (primary and primary not in tables and not alternate.intersection(tables)
                and not any(_issue_text(item.get(key)).casefold() in selected for key in ('class_name', 'entity_key'))):
            outside.update(_issue_text(item[key]).casefold() for key in ('class_name', 'entity_key') if item.get(key))
    deferred = {
        item.get('relationship_key') or item.get('edge_name')
        for item in ontology.get('relationships') or ontology.get('relations') or []
        if any(_issue_text(item.get(side)).casefold() in outside for side in ('from_class', 'to_class'))
    }
    return [item for item in receipts
            if _issue_text(item.get('class_name')).casefold() not in outside
            and not (item.get('relationship_key') and item['relationship_key'] in deferred)]


def data_sync_skip_receipts(plan: dict[str, Any], *, dispatch_only: bool = True, sync_scope=None) -> list[dict[str, Any]]:
    """只把定位到具体对象、属性或关系的问题转成实例执行范围。"""
    from app.pipeline.mapping_ir import _class_identity_rule, _canonical_source_token
    from app.pipeline.platform_object_id import ALGORITHM, parse_platform_identity_expression

    ontology = plan.get('ontology') or {}
    policy = plan.get('quality_policy') or {}
    classes = {}
    aliases = {}
    for item in ontology.get('classes') or []:
        if not isinstance(item, dict):
            continue
        name = _issue_text(item.get('class_name') or item.get('entity_key'))
        if name:
            classes[name] = item
            for key in (name, _issue_text(item.get('entity_key'))):
                if key:
                    aliases[key.casefold()] = name
    relationships = {
        key: item for item in (ontology.get('relationships') or ontology.get('relations') or [])
        if isinstance(item, dict)
        and (key := _issue_text(item.get('relationship_key') or item.get('edge_name')))
    }

    def _non_data_relationship(relation: dict[str, Any]) -> bool:
        """Semantic/deferred relations have no instance plan to skip or repair."""
        mode = _issue_text(relation.get('materialization_mode')).lower()
        if mode in {'semantic_only', 'deferred'}:
            return True
        definition = relation.get('relationship_definition')
        return isinstance(definition, dict) and _issue_text(definition.get('realization')).lower() in {'semantic_only', 'deferred'}

    semantic_relationships = {key for key, item in relationships.items() if _non_data_relationship(item)}
    receipts: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    skipped_classes = set()

    def add(code, level, *, name='', field='', relationship='', message='', mapping_id='', **details):
        if not code or (level == 'class' and not name):
            return
        if level == 'attribute' and not (name and field):
            if not mapping_id:
                return
            # 已由生产方移出映射包的规则可能只保留规则 ID，仍需出具回执。
            name, field = '', ''
        if level == 'relationship' and not relationship:
            return
        # Frozen legacy plans may still carry semantic skip receipts. They are
        # declarations, not execution gaps; pending materialized relations stay.
        if level == 'relationship' and relationship in semantic_relationships:
            return
        if level == 'class':
            skipped_classes.add(name)
        if mapping_id:
            details['mapping_definition_id'] = mapping_id
        receipts.setdefault((level, name, field, relationship or mapping_id), {
            'code': code, 'level': level, 'class_name': name, 'field_name': field,
            'relationship_key': relationship,
            'message': message or f'本次跳过 {name or relationship or mapping_id} 的实例写入。',
            **details,
        })

    for item in policy.get('unavailable_source_tables') or []:
        if not isinstance(item, dict):
            continue
        code = _issue_text(item.get('code'))
        datasource_id = item.get('datasource_id')
        table_name = _issue_text(item.get('table_name'))
        if code and datasource_id is not None and table_name:
            receipts[('source', str(datasource_id), table_name, code)] = {
                'code': code, 'level': 'source', 'datasource_id': datasource_id, 'table_name': table_name,
                'message': _issue_text(item.get('message')) or f'本次跳过数据源 {datasource_id} 的表 {table_name}。',
            }

    for item in policy.get('data_sync_skips') or []:
        if not isinstance(item, dict):
            continue
        level = item.get('level') or 'class'
        if level in {'class', 'attribute', 'relationship'}:
            add(_issue_text(item.get('code')), level, name=aliases.get(_issue_class_name(item).casefold(), ''),
                field=_issue_field_name(item), relationship=_issue_relationship_key(item),
                message=_issue_text(item.get('message') or item.get('reason')),
                mapping_id=_issue_text(item.get('mapping_definition_id')),
                **{key: item[key] for key in ('datasource_id', 'table_name') if item.get(key) is not None})

    completion = policy.get('ontology_completion') or {}
    advisories = [*(policy.get('warnings') or []), *(completion.get('warnings') or [])]
    for item in advisories:
        if isinstance(item, dict) and item.get('code') in _IDENTITY_DATA_SKIP_CODES:
            add(item['code'], 'class', name=aliases.get(_issue_class_name(item).casefold(), ''),
                message=_issue_text(item.get('message')))

    release_scope = plan.get('release_scope') or {}
    narrowed = str(release_scope.get('scope_type') or 'full').lower() in {'incremental', 'full_incremental'} or bool(release_scope.get('source_tables'))
    primary_scans = {}
    if not narrowed:
        from app.pipeline.orchestrator import _resolve_plan_class_tables, class_source_scans
        resolved = _resolve_plan_class_tables(plan, ontology)
        resolved["sources"] = [scan for scan in resolved["sources"] if scan.get("source_role") != "lookup"]
        primary_scans, _ = class_source_scans(resolved, require_unique=False)
    for name, item in classes.items():
        identity = _class_identity_rule(item)
        table = _issue_text(identity.get('primary_source_table'))
        expression = _issue_text(identity.get('id_expression'))
        if not table:
            add('object_source_missing', 'class', name=name, message=f'对象 {name} 未声明可物化的主来源表，本次跳过实例写入。')
        elif not expression:
            add('missing_identity_rule', 'class', name=name, message=f'对象 {name} 缺少可执行的身份表达式，本次跳过实例写入。')
        elif expression.startswith(ALGORITHM + '(') and not parse_platform_identity_expression(expression):
            add('invalid_platform_identity', 'class', name=name, message=f'对象 {name} 的物理身份表达式不完整，本次跳过实例写入。')
        elif not narrowed and not primary_scans.get(name):
            add('object_source_scan_missing', 'class', name=name,
                message=f'对象 {name} 的主来源表 {table} 缺少可读扫描，本次跳过实例写入。')
    for key, relation in relationships.items():
        endpoints = {aliases.get(_issue_text(relation.get(side)).casefold()) for side in ('from_class', 'to_class')}
        skipped = sorted(endpoints & skipped_classes)
        if skipped:
            add('relationship_endpoint_skipped', 'relationship', relationship=key, skipped_classes=skipped,
                message=f'关系 {key} 的端点对象 {"、".join(skipped)} 已跳过，本次跳过关系实例写入。')
    items = [item for item in receipts.values()
             if not (item.get('level') == 'relationship' and item.get('relationship_key') in semantic_relationships)]
    return dispatch_scope_skips(plan, items, sync_scope) if dispatch_only else items


def build_execution_skip_scope(
    execution_skips: list[dict[str, Any]],
) -> dict[str, Any]:
    """把逐问题的跳过决定折叠成管线可执行的跳过范围。"""
    classes: set[str] = set()
    relationships: set[str] = set()
    class_attributes: dict[str, set[str]] = {}
    for item in execution_skips:
        if not isinstance(item, dict):
            continue
        level = str(item.get("level") or "").strip()
        class_name = _issue_text(item.get("class_name"))
        if level == "class" and class_name:
            classes.add(class_name)
        elif level == "relationship":
            relationship_key = _issue_text(item.get("relationship_key"))
            if relationship_key:
                relationships.add(relationship_key)
        elif level == "attribute" and class_name:
            field_name = _issue_text(item.get("field_name"))
            class_attributes.setdefault(class_name, set())
            if field_name:
                class_attributes[class_name].add(field_name)
    return {
        "classes": sorted(classes),
        "relationships": sorted(relationships),
        "class_attributes": {
            class_name: sorted(fields)
            for class_name, fields in sorted(class_attributes.items())
        },
    }


def build_execution_skips(
    issues: list[dict[str, Any]],
    handling: Mapping[str, str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按用户决定把硬阻断问题拆成「跳过项」与「仍阻断项」。

    ``handling`` 的键为问题码，值为 ``skip`` 时跳过；只有列入
    ISSUE_SKIP_LEVELS 的问题码支持跳过，其余保持阻断。
    """
    decisions = {
        str(key or "").strip(): str(value or "").strip().lower()
        for key, value in (handling or {}).items()
    }
    execution_skips: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        code = _issue_text(issue.get("code"))
        level = issue_skip_level(code)
        if decisions.get(code) == "skip" and level:
            execution_skips.append({
                "code": code,
                "level": level,
                "class_name": _issue_class_name(issue),
                "field_name": _issue_field_name(issue),
                "relationship_key": _issue_relationship_key(issue),
                "message": _issue_text(
                    issue.get("message") or issue.get("reason")
                ) or f"已跳过问题 {code} 涉及的内容。",
            })
        else:
            remaining.append(issue)
    return execution_skips, remaining


def target_eligibility_status(plan: dict[str, Any], target_key: str) -> str:
    from .contracts import is_lineage_execution
    lineage = is_lineage_execution(plan)
    quality_status = str(plan.get("release_quality_status") or "").strip().lower()
    if not lineage and quality_status not in {"passed", "released_with_waiver"}:
        return "blocked"
    eligibility = plan.get("target_eligibility")
    if not isinstance(eligibility, dict):
        return "not_evaluated"
    state = eligibility.get(str(target_key or "").strip(), eligibility.get("*", "not_evaluated"))
    normalized = str(state or "not_evaluated").strip().lower()
    return normalized if normalized in TARGET_ELIGIBILITY_STATES else "not_evaluated"


def require_target_ready(plan: dict[str, Any], target_key: str) -> None:
    eligibility = target_eligibility_status(plan, target_key)
    if eligibility == "ready":
        return
    raise HTTPException(
        status_code=409,
        detail={
            "code": "release_target_not_ready",
            "target": str(target_key or "").strip(),
            "eligibility": eligibility,
            "release_quality_status": str(
                plan.get("release_quality_status") or "not_evaluated"
            ).strip().lower(),
            "release_validation_snapshot_id": plan.get(
                "release_validation_snapshot_id"
            ),
            "validation_snapshot_hash": plan.get("validation_snapshot_hash"),
            "required_action": "refresh_validation",
        },
    )


def normalize_identity_conflict_policy(value: Any) -> str:
    policy = str(value or IDENTITY_CONFLICT_POLICY_BLOCK).strip().lower()
    if policy not in IDENTITY_CONFLICT_POLICIES:
        raise ValueError(f"不支持的对象身份冲突处理策略：{policy}")
    return policy


def _allowed_publish_policies(issue: dict[str, Any]) -> frozenset[str]:
    raw = issue.get("allowed_publish_policies")
    if raw is None:
        return frozenset()
    if (
        not isinstance(raw, list)
        or not raw
        or any(not isinstance(item, str) or not item.strip() for item in raw)
    ):
        raise ValueError("阻断项 allowed_publish_policies 必须是非空字符串数组")
    policies = frozenset(item.strip() for item in raw)
    unsupported = sorted(policies - SUPPORTED_ISSUE_PUBLISH_POLICIES)
    if unsupported:
        raise ValueError(
            "阻断项 allowed_publish_policies 包含插件不支持的发布策略："
            + ", ".join(unsupported)
        )
    return policies


def validate_publish_policy_declarations(
    value: Any,
    *,
    path: str = "$.quality_policy",
) -> None:
    if isinstance(value, dict):
        if "allowed_publish_policies" in value:
            try:
                _allowed_publish_policies(value)
            except ValueError as exc:
                raise ValueError(f"{path}: {exc}") from exc
        for key, item in value.items():
            validate_publish_policy_declarations(item, path=f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            validate_publish_policy_declarations(item, path=f"{path}[{index}]")


def publication_plan_quality_blockers(plan: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    policy = plan.get("quality_policy") if isinstance(plan, dict) else {}
    policy = policy if isinstance(policy, dict) else {}
    validate_publish_policy_declarations(policy)
    completion = policy.get("ontology_completion")
    completion = completion if isinstance(completion, dict) else {}

    blockers = [
        item
        for item in completion.get("blocking_issues") or policy.get("blocking_issues") or []
        if isinstance(item, dict)
    ]
    if str(policy.get("release_readiness") or "").strip().lower() == "blocked" and not blockers:
        blockers = [
            {
                "code": "publication_plan_quality_blocked",
                "message": "发布计划质量门禁未通过。",
            }
        ]
    actions = [
        str(item).strip()
        for item in completion.get("next_required_actions") or policy.get("next_required_actions") or []
        if str(item or "").strip()
    ]
    return blockers, actions


def _positive_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _identity_example_value(value: Any) -> str:
    if isinstance(value, dict):
        candidate = value.get("identity") or value.get("object_id") or value.get("value")
    else:
        candidate = value
    return str(candidate or "").strip()


def _identity_conflict_filter_summary(issues: list[dict[str, Any]]) -> dict[str, Any]:
    projected: list[dict[str, Any]] = []
    total_identities = 0
    total_rows = 0
    for issue in issues:
        details = issue.get("details") if isinstance(issue.get("details"), dict) else {}
        identity_count = _positive_int(
            details.get("conflicting_identity_count")
            or issue.get("conflicting_identity_count")
        )
        row_count = _positive_int(
            details.get("conflicting_row_count")
            or details.get("affected_row_count")
            or issue.get("affected_row_count")
        )
        sample_values = [
            text
            for text in (
                _identity_example_value(item)
                for item in (
                    details.get("conflicting_identity_examples")
                    or issue.get("sample_values")
                    or []
                )
            )
            if text
        ][:10]
        total_identities += identity_count
        total_rows += row_count
        projected.append({
            "code": str(issue.get("code") or ""),
            "entity_name": str(issue.get("target") or "").strip() or None,
            "table_name": str(details.get("table_name") or "").strip() or None,
            "conflicting_identity_count": identity_count,
            "affected_source_row_count": row_count,
            "compared_fields": list(details.get("compared_fields") or []),
            "sample_values": sample_values,
            "message": str(issue.get("message") or "").strip(),
        })
    return {
        "mode": IDENTITY_CONFLICT_POLICY_EXCLUDE,
        "conflicting_identity_count": total_identities,
        "affected_source_row_count": total_rows,
        "excluded_object_count": total_identities,
        "excluded_relation_count": None,
        "issues": projected,
        "message": (
            f"发现 {total_identities} 个冲突对象身份，涉及 {total_rows} 行源数据。"
            "选择过滤后，这些对象及引用它们的关系不会发布，其他业务事实继续处理。"
        ),
    }


def _plan_user_selected(plan: dict[str, Any]) -> bool:
    """用户是否在数据同步时显式选择了本体版本（与 contracts.plan_user_selected_candidate 同口径）。"""
    release_scope = plan.get("release_scope")
    return bool(
        isinstance(release_scope, dict)
        and release_scope.get("user_selected_release_candidate")
    )


def _relationship_skip_reason(relation: dict[str, Any], *, waived: bool) -> tuple[str, str]:
    definition = relation.get('relationship_definition') or {}
    realization = _issue_text(definition.get('realization') or relation.get('materialization_mode')).lower()
    if realization == 'semantic_only':
        return 'relationship_semantic_only', '该关系仅用于语义建模。'
    if realization == 'deferred':
        return 'relationship_materialization_deferred', '本体版本暂缓生成该关系的数据。'
    if waived:
        return 'relationship_governance_waived', '该关系的治理问题已忽略。'
    compilation = relation.get('relationship_compilation') or {}
    reasons = list(dict.fromkeys(
        _issue_text(item.get('message') or item.get('reason'))
        for item in compilation.get('dependencies') or [] if isinstance(item, dict)
    ))
    reason = ' '.join(filter(None, reasons))
    if definition:
        return 'relationship_binding_not_ready', reason or '当前本体版本没有可执行的关系生成绑定。'
    return 'relationship_driver_missing', '当前本体版本没有配置关系实例的驱动来源表。'


def _relationship_title(relation: dict[str, Any], key: str) -> str:
    return _issue_text(relation.get('edge_alias') or relation.get('predicate_zh') or relation.get('edge_name')) or key


def publication_preflight_warnings(
    plan: dict[str, Any],
    resolution: dict[str, Any],
    *,
    data_scope: dict[str, Any] | None,
    include_related_classes: bool = True,
) -> list[dict[str, Any]]:
    """按本次选择呈现跳过原因，执行范围和任务回执仍保留原粒度。"""
    ontology = plan.get('ontology') or {}
    relations = {
        key: item for item in ontology.get('relationships') or ontology.get('relations') or []
        if isinstance(item, dict) and (key := _issue_text(item.get('relationship_key') or item.get('edge_name')))
    }
    class_titles = {
        key: _issue_text(item.get('class_alias') or item.get('label') or item.get('name_zh')) or key
        for item in ontology.get('classes') or []
        if isinstance(item, dict) and (key := _issue_text(item.get('class_name') or item.get('entity_key')))
    }

    def relation_title(key):
        return _relationship_title(relations.get(key) or {}, key)

    requested = set((data_scope or {}).get('selected_classes') or [])
    affected_classes = requested | set((data_scope or {}).get('auto_included_classes') or [])

    def in_scope(item):
        if not requested:
            return True
        key = _issue_relationship_key(item)
        if key in relations:
            relation = relations[key]
            endpoints = {_issue_text(relation.get(side)) for side in ('from_class', 'to_class')} - {''}
            if endpoints:
                return bool(endpoints & requested) if include_related_classes else endpoints <= requested
        name = _issue_class_name(item)
        return not name or name in affected_classes

    def source_key(item):
        source_id = _issue_text(item.get('datasource_id'))
        table = _issue_text(item.get('table_name'))
        return (item.get('code'), source_id, table) if source_id and table else None

    receipts = resolution.get('execution_skips') or []
    data_warnings = []
    by_source = {}
    relationship_receipts = set()
    if data_scope is not None:
        for item in receipts:
            level = item.get('level')
            if level == 'source' or not in_scope(item):
                continue
            warning = {**item, 'severity': 'warning'}
            if key := _issue_relationship_key(item):
                warning['relationship_title'] = relation_title(key)
                relationship_receipts.add(key)
                if item.get('code') == 'relationship_endpoint_skipped':
                    skipped = [class_titles.get(name, name) for name in item.get('skipped_classes') or []]
                    warning['message'] = (
                        f'关系「{warning["relationship_title"]}」的端点对象「{"、".join(skipped)}」已跳过，'
                        '本次跳过关系实例写入。'
                    )
            if coordinate := source_key(item):
                by_source.setdefault(coordinate, []).append(warning)
            else:
                data_warnings.append(warning)
        source_receipts = {source_key(item): item for item in receipts if item.get('level') == 'source'}
        source_keys = dict.fromkeys([*source_receipts, *by_source])
        for coordinate in source_keys:
            affected = by_source.get(coordinate, [])
            if requested and not affected:
                continue
            cause = source_receipts.get(coordinate) or affected[0]
            warning = {
                'code': cause['code'], 'level': 'source', 'severity': 'warning',
                'datasource_id': cause['datasource_id'], 'table_name': cause['table_name'], 'message': cause['message'],
            }
            objects = list(dict.fromkeys(item['class_name'] for item in affected if item.get('level') == 'class'))
            attributes = list(dict.fromkeys((item['class_name'], item['field_name'])
                                           for item in affected if item.get('level') == 'attribute'))
            related = list(dict.fromkeys(item['relationship_key'] for item in affected if item.get('level') == 'relationship'))
            warning['affected_classes'] = objects
            warning['affected_attributes'] = [{'class_name': name, 'field_name': field} for name, field in attributes]
            warning['affected_relationships'] = [
                {'relationship_key': key, 'relationship_title': relation_title(key)} for key in related
            ]
            scope_labels = [f'对象「{class_titles.get(name, name)}」' for name in objects]
            scope_labels.extend(f'属性「{class_titles.get(name, name)}.{field}」' for name, field in attributes if name and field)
            scope_labels.extend(f'关系「{relation_title(key)}」' for key in related)
            if scope_labels:
                warning['message'] += f' 本次跳过：{"、".join(scope_labels)}。'
            data_warnings.append(warning)
    warnings = []
    for item in resolution.get('warnings') or []:
        key = _issue_relationship_key(item)
        if item.get('code') == 'relationship_instances_skipped':
            if data_scope is None or key in relationship_receipts:
                continue
        if data_scope is not None and key in relations and not in_scope(item):
            continue
        warnings.append(item)
    return [*warnings, *data_warnings]


def resolve_publication_plan_quality(
    plan: dict[str, Any],
    *,
    identity_conflict_policy: str = IDENTITY_CONFLICT_POLICY_BLOCK,
    materializes_data: bool = True,
    sync_scope=None,
    issue_handling: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    policy = normalize_identity_conflict_policy(identity_conflict_policy)
    blockers, actions = publication_plan_quality_blockers(plan)
    blockers = dispatch_scope_skips(plan, blockers, sync_scope)
    quality_policy = plan.get("quality_policy") if isinstance(plan, dict) else {}
    quality_policy = quality_policy if isinstance(quality_policy, dict) else {}
    completion = quality_policy.get("ontology_completion")
    completion = completion if isinstance(completion, dict) else {}
    warnings = [
        item
        for item in [*(quality_policy.get('warnings') or []), *(completion.get('warnings') or [])]
        if isinstance(item, dict) and (materializes_data or item.get('code') not in {'excel_source_row_deletions', 'target_source_delete_evidence'})
    ]
    advisory_codes = {
        'relationship_materialization_not_validated', 'relationship_materialization_data_blocked',
        'mapping_rule_dry_run_required', 'mapping_rule_dry_run_failed',
        'mapping_rule_dry_run_provenance_unverified',
    }
    warnings.extend({**item, 'severity': 'warning'} for item in blockers if item.get('code') in advisory_codes)
    blockers = [item for item in blockers if item.get('code') not in advisory_codes]
    if materializes_data:
        from .context import is_materializable_relationship, waived_relationship_keys

        ontology = plan.get('ontology') or {}
        waived = waived_relationship_keys(plan)
        for relation in ontology.get('relationships') or ontology.get('relations') or []:
            if not isinstance(relation, dict):
                continue
            if not is_materializable_relationship(relation, waived_relationship_keys=waived):
                key = _issue_text(relation.get('relationship_key') or relation.get('edge_name'))
                title = _relationship_title(relation, key)
                reason_code, reason = _relationship_skip_reason(relation, waived=key in waived)
                warnings.append({
                    'code': 'relationship_instances_skipped', 'relationship_key': key, 'relationship_title': title,
                    'severity': 'warning', 'reason_code': reason_code, 'reason': reason,
                    'message': f'关系「{title}」本次不写入实例。{reason}',
                })
    identity_conflicts = [
        item
        for item in blockers
        if IDENTITY_CONFLICT_POLICY_EXCLUDE in _allowed_publish_policies(item)
    ]
    hard_blockers = [item for item in blockers if item not in identity_conflicts]
    # 用户自主权：对支持跳过的问题码，用户选择 skip 后不再阻断，
    # 转为 execution_skips 由执行管线跳过受影响的对象/关系/属性。
    execution_skips, remaining_hard_blockers = build_execution_skips(
        hard_blockers,
        issue_handling,
    )
    skipped_originals = [
        issue for issue in hard_blockers if issue not in remaining_hard_blockers
    ]
    if materializes_data:
        automatic_skips = data_sync_skip_receipts(plan, sync_scope=sync_scope)
        execution_skips.extend(automatic_skips)
        automatic_keys = {(item['code'], item['class_name']) for item in automatic_skips if item['level'] == 'class'}
        covered_blockers = [item for item in remaining_hard_blockers
                            if (item.get('code'), _issue_class_name(item)) in automatic_keys]
        skipped_originals.extend(covered_blockers)
        remaining_hard_blockers = [item for item in remaining_hard_blockers if item not in covered_blockers]
    release_quality_status = str(
        plan.get("release_quality_status") or ""
    ).strip().lower()
    release_quality_blockers: list[dict[str, Any]] = []
    if release_quality_status == "released_with_waiver":
        warnings = [
            *warnings,
            {
                "code": "release_quality_waived",
                "severity": "warning",
                "message": "当前正式本体版本已记录风险豁免，数据同步可继续执行，请留意已列出的风险项。",
                "release_quality_status": release_quality_status,
            },
        ]
    elif release_quality_status and release_quality_status != "passed":
        release_quality_issue = {
            "code": "release_quality_not_syncable",
            "message": (
                "当前正式版本带有已知缺陷或校验证据已过期，不能执行目标同步。"
            ),
            "release_quality_status": release_quality_status,
        }
        if _plan_user_selected(plan):
            # 用户显式选择了该版本：平台只提醒（缺陷与跳过范围由预检列出），不硬阻断。
            warnings = [
                *warnings,
                {
                    **release_quality_issue,
                    "severity": "warning",
                    "message": (
                        f"所选本体版本发布质量为「{release_quality_status}」，"
                        "同步将继续执行，请留意下方问题清单中需要处理的部分。"
                    ),
                    "user_selected_release": True,
                },
            ]
        else:
            release_quality_blockers.append(release_quality_issue)
    # 保持原声明顺序：block 策略下保留全部（含身份冲突），exclude 策略下只保留硬阻断；
    # 用户已选择跳过的问题项从阻断清单移除。
    blocking_issues = [
        item
        for item in (
            list(blockers)
            if policy == IDENTITY_CONFLICT_POLICY_BLOCK and materializes_data
            else list(hard_blockers)
        )
        if item not in skipped_originals
    ]
    blocking_issues.extend(release_quality_blockers)
    execution_skips = dispatch_scope_skips(plan, execution_skips, sync_scope)
    actionable_identity_conflicts = identity_conflicts if materializes_data else []
    return {
        "ready": not blocking_issues,
        "release_quality_status": release_quality_status or "not_evaluated",
        "target_eligibility": dict(plan.get("target_eligibility") or {})
        if isinstance(plan.get("target_eligibility"), dict)
        else {},
        "identity_conflict_policy": policy,
        "requires_identity_conflict_choice": bool(actionable_identity_conflicts)
        and policy == IDENTITY_CONFLICT_POLICY_BLOCK,
        "blocking_issues": blocking_issues,
        "hard_blocking_issues": remaining_hard_blockers,
        "filterable_identity_conflicts": actionable_identity_conflicts,
        "warnings": warnings,
        "identity_conflict_filter": _identity_conflict_filter_summary(actionable_identity_conflicts)
        if actionable_identity_conflicts
        else {},
        "next_required_actions": actions,
        # 用户选择跳过的问题项与折叠后的管线跳过范围（执行期消费）。
        "execution_skips": execution_skips,
        "skip_scope": build_execution_skip_scope(execution_skips),
    }


def raise_publication_plan_quality_blockers(
    plan: dict[str, Any],
    *,
    stage: str,
    identity_conflict_policy: str = IDENTITY_CONFLICT_POLICY_BLOCK,
    materializes_data: bool = True,
    sync_scope=None,
    issue_handling: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    resolution = resolve_publication_plan_quality(
        plan,
        identity_conflict_policy=identity_conflict_policy,
        materializes_data=materializes_data,
        issue_handling=issue_handling, sync_scope=sync_scope,
    )
    return require_resolved_plan_quality(resolution, stage)


def require_resolved_plan_quality(resolution, stage):
    blockers = resolution["blocking_issues"]
    if not blockers:
        return resolution
    first = blockers[0]
    raise HTTPException(
        status_code=409,
        detail={
            "code": "publication_plan_quality_blocked",
            "stage": stage,
            "message": str(first.get("message") or "发布计划质量门禁未通过。"),
            "blockers": blockers,
            "warnings": resolution["warnings"],
            "next_required_actions": resolution["next_required_actions"],
            "requires_identity_conflict_choice": resolution[
                "requires_identity_conflict_choice"
            ],
            "identity_conflict_filter": resolution["identity_conflict_filter"],
            "retryable": True,
        },
    )


__all__ = [
    "IDENTITY_CONFLICT_POLICY_BLOCK",
    "IDENTITY_CONFLICT_POLICY_EXCLUDE",
    "ISSUE_SKIP_LEVELS",
    "build_execution_skip_scope",
    "build_execution_skips",
    "issue_skip_level",
    "normalize_identity_conflict_policy",
    "publication_plan_quality_blockers",
    "require_target_ready",
    "resolve_publication_plan_quality",
    "raise_publication_plan_quality_blockers",
    "target_eligibility_status",
    "validate_publish_policy_declarations",
]
