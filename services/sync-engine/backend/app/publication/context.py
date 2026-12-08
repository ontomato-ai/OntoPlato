"""Validate and unwrap the single data-sync runtime-context resource."""

from __future__ import annotations
from .relationship_validation_evidence import published_release_is_legacy

import re
from typing import Any

from .contracts import validate_publication_plan
from app.relation_join_projection import has_join_projection, projections_from_hops, same_projection


RUNTIME_CONTEXT_CONTRACT = "PluginRuntimeContextV2"
PUBLICATION_RESOURCE = "publication_plan"


def publication_plan_from_runtime_context(
    value: dict[str, Any],
    *,
    verify_checksum: bool = True,
    require_published_candidate: bool = False,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("插件运行时上下文必须是对象")
    contract = str(value.get("contract") or "").strip()
    if contract != RUNTIME_CONTEXT_CONTRACT:
        raise ValueError(
            f"仅接受 {RUNTIME_CONTEXT_CONTRACT}，收到 {contract or '<empty>'}"
        )
    resources = value.get("resources")
    if not isinstance(resources, dict):
        raise ValueError("插件运行时上下文 resources 必须是对象")
    unexpected = sorted(set(resources) - {PUBLICATION_RESOURCE, "semantic_snapshot"})
    if unexpected:
        raise ValueError("插件运行时上下文包含非发布计划资源：" + ", ".join(unexpected))
    if PUBLICATION_RESOURCE not in resources:
        raise ValueError(f"插件运行时上下文缺少 {PUBLICATION_RESOURCE}")
    semantics = resources.get("semantic_snapshot")
    if semantics is not None:
        if not isinstance(semantics, dict) or semantics.get("contract") != "data-sync-semantics/v1" or not isinstance(semantics.get("assets"), list):
            raise ValueError("问数语义快照契约无效")
        for asset in semantics["assets"]:
            if not isinstance(asset, dict) or int(asset.get("project_id") or value.get("project_id") or 0) != int(value.get("project_id") or 0):
                raise ValueError("问数语义快照包含其他项目资产")
    return validate_publication_plan(
        resources[PUBLICATION_RESOURCE],
        verify_checksum=verify_checksum,
        require_published_candidate=require_published_candidate,
    )


def _ontology(plan: dict[str, Any]) -> dict[str, Any]:
    value = plan.get("ontology") if isinstance(plan, dict) else None
    if not isinstance(value, dict):
        raise ValueError("发布计划 ontology 必须是对象")
    return value


def waived_relationship_keys(plan: dict[str, Any] | None) -> frozenset[str]:
    """计划里被用户在治理待办中忽略的关系作用域（token `relationship:<key>`）。

    跨服务契约只传 token（`waived_blocker_tokens`），消费侧做字符串比对，不依赖平台代码。
    语义：关系物化未通过校验/端点身份不一致等问题被用户忽略后，**不再阻断发布**，
    该关系也不进入本次投影（与 `semantic_only` 一样"留在本体、不生成关系数据"），
    计划里的 token 就是留痕（2026-09-21 ③）。
    """

    if not isinstance(plan, dict):
        return frozenset()
    prefix = "relationship:"
    keys = {
        token[len(prefix):].strip()
        for token in (plan.get("waived_blocker_tokens") or [])
        if str(token or "").strip().startswith(prefix)
    }
    return frozenset(key for key in keys if key)


def publication_namespace(plan: dict[str, Any]) -> str:
    ontology = _ontology(plan)
    namespace = str(
        ontology.get("publish_namespace") or ontology.get("namespace") or ""
    ).strip()
    if not namespace:
        raise ValueError("发布计划缺少 ontology.publish_namespace")
    return namespace


def publication_classes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in (_ontology(plan).get("classes") or [])
        if isinstance(item, dict)
    ]


def is_publishable_relationship(
    relationship: dict[str, Any],
    *,
    waived_relationship_keys: frozenset[str] | set[str] | None = None,
    allow_legacy_published: bool = False,
) -> bool:
    """决定关系定义是否进入结构投影，实例执行条件由 is_materializable_relationship 判定。"""

    if not isinstance(relationship, dict):
        return False
    definition = relationship.get("relationship_definition")
    if isinstance(definition, dict) and definition:
        # 新定义的语义结构独立于实例就绪状态；旧冻结计划仍按原生命周期过滤。
        return True
    mode = str(relationship.get("materialization_mode") or "source_backed").strip().lower()
    if mode == "semantic_only":
        return False
    key = str(relationship.get("relationship_key") or relationship.get("edge_name") or "").strip()
    return key not in (waived_relationship_keys or ())


def is_materializable_relationship(
    relationship: dict[str, Any],
    *,
    waived_relationship_keys: frozenset[str] | set[str] | None = None,
    allow_legacy_published: bool = False,
) -> bool:
    """数据面只消费平台认证的实例计划，不能由对象定义回退推断来源规则。"""
    definition = relationship.get("relationship_definition")
    if not isinstance(definition, dict) or not definition:
        rule = relationship.get('relationship_rule') or {}
        return bool((rule.get('materialization_driver') or {}).get('table')) and is_publishable_relationship(
            relationship, waived_relationship_keys=waived_relationship_keys,
            allow_legacy_published=allow_legacy_published,
        )
    realization = str(definition.get("realization") or "").strip().lower()
    if realization in {"deferred", "semantic_only"}:
        return False
    key = str(relationship.get("relationship_key") or "<unknown>")
    compilation = relationship.get("relationship_compilation")
    compilation = compilation if isinstance(compilation, dict) else {}
    rule = relationship.get("relationship_rule")
    spec = relationship.get("relation_fetch_spec")
    dependencies = compilation.get("dependencies") or []
    if isinstance(rule, dict) and isinstance(spec, dict):
        hops = spec.get("hops")
        declared = rule.get("join_projections", {})
        projection_keys = compilation.get("join_projection_keys")
        if "join_projection_keys" in compilation or "join_projections" in rule or has_join_projection(hops):
            if (not isinstance(hops, list) or not isinstance(declared, dict)
                    or not same_projection(declared, projections_from_hops(hops))
                    or ("join_projection_keys" in compilation and projection_keys != sorted(declared))
                    or (declared and str(rule.get("edge_generation_strategy") or "").strip().lower() == "same_table_split")):
                raise ValueError(f"关系 {key} 的 join_projection 冻结规则与读取 hop 不一致")
    match = definition.get('match') or {}
    same_row = isinstance(match, dict) and match.get('kind') == 'same_row'
    valid = (
        realization == "materialize"
        and compilation.get("status") == "ready"
        and not dependencies
        and isinstance(rule, dict) and bool(rule)
        and isinstance(compilation.get("binding_digest"), str) and bool(compilation["binding_digest"].strip())
        and compilation["binding_digest"] == rule.get("object_binding_digest")
        and isinstance(spec, dict)
        and spec.get("contract") == "relation_fetch_spec/v1"
        and spec.get("object_binding_digest") == compilation["binding_digest"]
        and isinstance(spec.get("driver"), dict)
        and isinstance(spec.get("endpoint_ids"), dict)
        and isinstance(rule.get("materialization_driver"), dict)
        and spec.get("driver", {}).get("table") == (rule.get("materialization_driver") or {}).get("table")
        and spec.get("driver", {}).get("datasource_id") == (rule.get("materialization_driver") or {}).get("datasource_id")
        and spec.get("table_sources", {}) == rule.get("table_sources", {})
        and (spec.get('require_endpoint_presence') is True) == (rule.get('require_endpoint_presence') is True)
        and spec.get("endpoint_ids", {}).get("from") == rule.get("from_id_expression")
        and spec.get("endpoint_ids", {}).get("to") == rule.get("to_id_expression")
        and not spec.get("issues")
        and spec.get("valid") is not False
        and bool(spec["driver"].get("table"))
        and isinstance(spec["driver"].get("datasource_id"), int) and spec["driver"]["datasource_id"] > 0
        and all(spec["endpoint_ids"].get(side) for side in ("from", "to"))
        and isinstance(spec.get("hops"), list)
        and (not spec['hops'] if same_row else bool(spec['hops']))
        and (rule.get('edge_generation_strategy') == 'same_table_split') == same_row
        and all(isinstance(hop, dict)
                and (hop.get("operator") or "field_eq") == "field_eq"
                and all(hop.get(field) for field in ("left_table", "left_field", "right_table", "right_field"))
                for hop in spec["hops"])
    )
    if compilation.get('status') != 'ready' or dependencies or not rule or not spec:
        return False
    if valid and same_row:
        role = spec['driver']['table']
        sources = spec['table_sources']
        physical = sources.get(role) if isinstance(sources, dict) else None
        valid = (
            ('conditions' not in match or match['conditions'] == [])
            and spec.get('edge_generation_strategy') == 'same_table_split'
            and isinstance(physical, dict) and set(sources) == {role}
            and physical.get('datasource_id') == spec['driver']['datasource_id']
            and bool(physical.get('table_name'))
            and all(rule.get(side + '_table_alias') == role
                    and rule.get(side + '_table') == physical['table_name'] for side in ('source', 'target'))
            and all(set(re.findall(r'\{([^{}.]+)\.[^{}]+\}', expr)) == {role}
                    for expr in spec['endpoint_ids'].values())
            and not any(rule.get(key) for key in ('join_condition', 'join_rows', 'joinRows', 'joins', 'join_projections'))
            and not any(spec.get(key) for key in ('filters', 'not_null', 'requires_data_plane_context', 'require_endpoint_presence'))
            and (spec.get('identity_value_bindings') or {}) == (rule.get('value_bindings') or {})
        )
    if not valid:
        raise ValueError(f"关系 {key} 的已编译实例执行契约不一致")
    return key not in (waived_relationship_keys or ())


def publication_relationships(plan: dict[str, Any]) -> list[dict[str, Any]]:
    ontology = _ontology(plan)
    waived_keys = waived_relationship_keys(plan)
    legacy_published = published_release_is_legacy(ontology, plan.get("project_id"))
    return [
        dict(item)
        for item in (
            ontology.get("relationships") or ontology.get("relations") or []
        )
        if isinstance(item, dict)
        and is_publishable_relationship(
            item, waived_relationship_keys=waived_keys,
            allow_legacy_published=legacy_published and not bool(item.get("relationship_definition")),
        )
    ]


def require_publication_ontology(plan: dict[str, Any]) -> dict[str, Any]:
    ontology = _ontology(plan)
    if not publication_classes(plan):
        raise ValueError("发布计划没有可发布的本体对象")
    publication_namespace(plan)
    return ontology


__all__ = [
    "PUBLICATION_RESOURCE",
    "RUNTIME_CONTEXT_CONTRACT",
    "publication_classes",
    "publication_namespace",
    "publication_plan_from_runtime_context",
    "publication_relationships",
    "is_publishable_relationship",
    "is_materializable_relationship",
    "require_publication_ontology",
    "waived_relationship_keys",
]
