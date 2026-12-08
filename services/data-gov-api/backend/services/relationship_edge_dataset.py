"""样例数据的「关系数据集（edge rows）」（2026-09-17 用户拍板 A）。

背景：样例数据生成器过去只有「给对象的属性写值」这一条路径（`template_sequence` /
`reference` / `derived`），于是**桥表驱动的两跳关系**（连接表按业务建模不建对象）在样例
数据里没有落点，平台就把这件事报成待办、还劝用户"把连接表建成对象"——那是把产品短板
转嫁成建模负担（纯连接表本来就不是实体）。

正确做法：**关系实例由连接表的行直接产出**，和发布侧同口径——data-sync 的
`mapping_ir` 就是按驱动行沿连接子句把值传播到各端点表后渲染两端 ID。这里做同一件事的
平台侧实现，供样例数据输出「关系数据集」：

- 驱动表有可用行 → 渲染出真实的边（`status=available`，带 rows）；
- 驱动表没有可用行（在线库只有受控采样/空表）→ `status=no_rows`，**如实说明**而不是报错；
- 仅语义关系 → `status=semantic_only`（本来就没有实例）；
- 关系规则不自洽 → `status=rule_problem`（复述 `relationship_join_plan` 的问题）。

表达式渲染复用平台唯一实现 `app.services.ontology_mapping.support._render_identity_expression`，
不新写第二套渲染口径。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.ontology_mapping.support import _render_identity_expression
from services.ontology_generation_service import _entity_primary_table
from services.relation_fetch_spec import (
    build_relation_fetch_spec,
    read_relation_driver_rows,
    render_relation_edges,
)
from services.relationship_join_plan import build_join_plan
from services.source_data_reader import SourceDataReader
from services.source_identity import canonical_source_token

RELATIONSHIP_EDGE_DATASET_CONTRACT = "relationship_edge_dataset/v1"

EDGE_STATUS_AVAILABLE = "available"
EDGE_STATUS_NO_ROWS = "no_rows"
EDGE_STATUS_SEMANTIC_ONLY = "semantic_only"
EDGE_STATUS_RULE_PROBLEM = "rule_problem"
EDGE_STATUS_PENDING = "pending"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def build_relationship_edge_specs(
    snapshot: Mapping[str, Any] | None,
    entities: Mapping[str, Any],
    *,
    context_resolvable_keys: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """把快照里的来源关系转成「关系数据集」规格（纯函数，不读库）。

    `context_resolvable_keys`（2026-10-15 第二步）：链路表数据面可读的关系键——这类关系的
    「第二跳不含驱动表」由执行层按连接键补 JOIN 解析，不再是规则问题（否则样例/连接预期
    会显示 `rule_problem`，与同步结果矛盾）。
    """

    resolvable_keys = {
        _text(item) for item in (context_resolvable_keys or []) if _text(item)
    }
    specs: list[dict[str, Any]] = []
    for relation in (snapshot or {}).get("relationships") or []:
        if not isinstance(relation, Mapping):
            continue
        relationship_key = _text(
            relation.get("relationship_key") or relation.get("edge_name") or relation.get("predicate_en")
        )
        resolve_via_context = relationship_key in resolvable_keys
        source_key = _text(
            relation.get("source_entity_key") or relation.get("source_entity") or relation.get("from_class")
        )
        target_key = _text(
            relation.get("target_entity_key") or relation.get("target_entity") or relation.get("to_class")
        )
        rule = _as_dict(relation.get("relationship_rule"))
        mode = _text(relation.get("materialization_mode") or "source_backed").lower()
        spec: dict[str, Any] = {
            "contract": RELATIONSHIP_EDGE_DATASET_CONTRACT,
            "relationship_key": relationship_key,
            "edge_name": _text(relation.get("edge_name")) or relationship_key,
            "from_class": source_key,
            "to_class": target_key,
            "driver_table": "",
            "datasource_id": None,
            "from_id_expression": _text(rule.get("from_id_expression")),
            "to_id_expression": _text(rule.get("to_id_expression")),
            "clauses": [],
            "issues": [],
        }
        if mode == "semantic_only" or _text(rule.get("materialization_type")).lower() == "semantic_only":
            spec["status"] = EDGE_STATUS_SEMANTIC_ONLY
            spec["note"] = "该关系是「只写语义」关系，本身不生成关系数据。"
            specs.append(spec)
            continue
        if not rule:
            definition = _as_dict(relation.get('relationship_definition'))
            compilation = _as_dict(relation.get('relationship_compilation'))
            intent = definition.get('realization')
            if intent == 'materialize':
                from services.object_relationship_service import relationship_binding_feedback

                feedback = relationship_binding_feedback(compilation) or {}
                spec['status'] = EDGE_STATUS_RULE_PROBLEM
                spec['issues'] = feedback.get('dependencies') or []
                spec['note'] = feedback.get('message') or '关系尚未生成可执行的连接规则。'
            elif intent == 'deferred':
                spec['status'] = EDGE_STATUS_RULE_PROBLEM
                spec['note'] = '已保留关系定义，尚未安排生成关系数据。'
            else:
                spec['status'] = EDGE_STATUS_SEMANTIC_ONLY
                spec['note'] = '该关系没有数据生成规则。'
            specs.append(spec)
            continue
        driver = _as_dict(rule.get("materialization_driver"))
        driver_table = _text(driver.get("table"))
        spec["driver_table"] = driver_table
        try:
            spec["datasource_id"] = int(driver.get("datasource_id") or 0) or None
        except (TypeError, ValueError):
            spec["datasource_id"] = None
        source_table = _entity_primary_table(entities.get(source_key))
        target_table = _entity_primary_table(entities.get(target_key))
        if not source_table or not target_table:
            spec["status"] = EDGE_STATUS_RULE_PROBLEM
            spec["issues"] = [{"code": "endpoint_table_unknown", "message": "关系两端的对象缺少身份主表，无法定位关系数据。"}]
            specs.append(spec)
            continue
        plan = build_join_plan(
            rule=rule,
            source_table=_text(rule.get("source_table_alias")) or source_table,
            target_table=_text(rule.get("target_table_alias")) or target_table,
            driver_table=driver_table,
            resolve_via_context=resolve_via_context,
        )
        spec["clauses"] = [dict(clause) for clause in plan["clauses"]]
        spec["issues"] = [dict(item) for item in plan["issues"]]
        spec["requires_data_plane_context"] = bool(plan.get("requires_data_plane_context"))
        if not plan["ok"]:
            spec["status"] = EDGE_STATUS_RULE_PROBLEM
            spec["note"] = "；".join(_text(item.get("message")) for item in plan["issues"])
            specs.append(spec)
            continue
        if not driver_table:
            spec["status"] = EDGE_STATUS_RULE_PROBLEM
            spec["issues"] = [{"code": "driver_table_missing", "message": "关系没有确定由哪张来源表产生关系数据，产不出关系数据。"}]
            specs.append(spec)
            continue
        if not spec["datasource_id"]:
            # 与 relation_fetch_spec 同口径：表和数据源分开报，否则提示会指向一个并不缺的字段
            spec["status"] = EDGE_STATUS_RULE_PROBLEM
            spec["issues"] = [{
                "code": "driver_datasource_missing",
                "message": "关系没有确定由哪张来源表产生关系数据（materialization_driver.datasource_id 为空），读不到数据行。",
            }]
            specs.append(spec)
            continue
        if not spec["from_id_expression"] or not spec["to_id_expression"]:
            spec["status"] = EDGE_STATUS_RULE_PROBLEM
            spec["issues"] = [{"code": "endpoint_expression_missing", "message": "关系缺少两端的唯一标识表达式，无法渲染实例。"}]
            specs.append(spec)
            continue
        spec["status"] = EDGE_STATUS_PENDING
        # 读取/渲染走唯一执行器（relation_fetch_spec）：本层只负责状态与展示口径
        spec["fetch_spec"] = build_relation_fetch_spec(
            snapshot=snapshot,
            entities=entities,
            relationship=relation,
            resolve_via_context=resolve_via_context,
        )
        specs.append(spec)
    return specs


def render_edge_rows(
    *,
    spec: Mapping[str, Any],
    source_rows: list[Mapping[str, Any]],
    namespace: str,
) -> list[dict[str, Any]]:
    """按驱动行沿连接子句传播值，再渲染两端 ID。

    唯一实现已收口到 `services.relation_fetch_spec.render_relation_edges`（2026-09-17 第一步），
    这里只做兼容包装，避免出现第二套传播/渲染口径。
    """

    return render_relation_edges(spec=spec, rows=list(source_rows or []), namespace=namespace)["edges"]


async def build_relationship_edge_datasets(
    db: AsyncSession,
    *,
    project_id: int,
    namespace: str,
    snapshot: Mapping[str, Any] | None,
    entities: Mapping[str, Any],
    limit: int = 200,
) -> list[dict[str, Any]]:
    """产出样例数据的「关系数据集」：可用行 → 边；无行 → 如实标注（不是错误）。"""

    from services.relation_context_capability import resolvable_relationship_rule_keys

    relationships = [
        item for item in ((snapshot or {}).get("relationships") or []) if isinstance(item, Mapping)
    ]
    context_resolvable_keys = await resolvable_relationship_rule_keys(
        db,
        project_id=int(project_id),
        rules={
            _text(
                item.get("relationship_key") or item.get("edge_name") or item.get("predicate_en")
            ): _as_dict(item.get("relationship_rule"))
            for item in relationships
        },
    )
    specs = build_relationship_edge_specs(
        snapshot, entities, context_resolvable_keys=context_resolvable_keys
    )
    relationship_by_key = {
        _text(item.get("relationship_key") or item.get("edge_name") or item.get("predicate_en")): item
        for item in relationships
    }
    reader = SourceDataReader(db)
    datasets: list[dict[str, Any]] = []
    for spec in specs:
        dataset = {
            "contract": RELATIONSHIP_EDGE_DATASET_CONTRACT,
            "relationship_key": spec.get("relationship_key"),
            "edge_name": spec.get("edge_name"),
            "from_class": spec.get("from_class"),
            "to_class": spec.get("to_class"),
            "driver_table": spec.get("driver_table"),
            # 连接条件（`{left_table, left_field, right_table, right_field}`）：关系数据从哪些字段连出来。
            # 2026-10-15：造数导出的工作簿要按它写「关系说明」Sheet（导入端 `_parse_relationship_sheet`
            # 认的是「原表/原字段/目标表/目标字段/关系中文名」），所以这里必须把它带出来。
            "clauses": [dict(clause) for clause in (spec.get("clauses") or []) if isinstance(clause, Mapping)],
            "status": spec.get("status"),
            "row_count": 0,
            "source_row_count": 0,
            "rows": [],
            "note": _text(spec.get("note")),
            "issues": spec.get("issues") or [],
        }
        if spec.get("status") != EDGE_STATUS_PENDING:
            datasets.append(dataset)
            continue
        fetch_spec = spec.get("fetch_spec") if isinstance(spec.get("fetch_spec"), Mapping) else None
        if fetch_spec is None:
            dataset["status"] = EDGE_STATUS_RULE_PROBLEM
            dataset["note"] = "关系读取规则无法构建，无法产出实例。"
            datasets.append(dataset)
            continue
        read_result = await read_relation_driver_rows(
            db,
            project_id=project_id,
            spec=fetch_spec,
            limit=limit,
            max_pages=3,
        )
        source_rows = list(read_result.get("rows") or [])
        # 需要数据面按连接键补 JOIN 的关系：用同一份上下文能力渲染，证据与同步同源
        contexts: dict[int, list[dict[str, dict[str, Any]]]] = {}
        context_reason = ""
        context_error = None
        lookup_resolver = None
        verify_presence = bool(fetch_spec.get("hops"))
        if _text(spec.get("relationship_key")) in context_resolvable_keys and source_rows:
            from services.relation_context_resolution import resolve_contexts_for_driver_rows

            resolution = await resolve_contexts_for_driver_rows(
                db,
                project_id=int(project_id),
                relationship={
                    **relationship_by_key.get(_text(spec.get("relationship_key")), {}),
                    "relationship_key": _text(spec.get("relationship_key")),
                },
                driver_rows=source_rows,
            )
            contexts = dict(resolution.get("contexts") or {})
            context_reason = _text(resolution.get("reason"))
            context_error = resolution.get("context_resolution_error")
            lookup_resolver = resolution.get('lookup_resolver')
        render_result = render_relation_edges(
            spec=fetch_spec, rows=source_rows, namespace=namespace, contexts=contexts,
            verify_endpoint_presence=verify_presence, lookup_resolver=lookup_resolver,
        )
        edges = list(render_result.get("edges") or [])
        dataset["source_row_count"] = len(source_rows)
        dataset["row_count"] = len(edges)
        dataset["rows"] = edges
        dataset["stats"] = render_result.get("stats") or {}
        dataset["read_mode"] = read_result.get("read_mode")
        dataset["requires_data_plane_context"] = bool(
            fetch_spec.get("requires_data_plane_context")
        )
        if read_result.get('error'):
            dataset['status'] = EDGE_STATUS_RULE_PROBLEM
            dataset['issues'] = [{'code': 'relationship_source_read_failed', 'message': '未能读取关系驱动数据。'}]
            dataset['note'] = '读取关系驱动数据失败。'
            dataset['data_condition'] = {'status': 'not_verified', 'blocking': False}
            datasets.append(dataset)
            continue
        if verify_presence:
            dataset["contexts_supplied"] = bool(contexts)
            dataset["endpoint_presence_verified"] = not context_error and bool(source_rows) and all(index in contexts for index in range(len(source_rows)))
            if context_reason:
                dataset["context_resolution_note"] = context_reason
            if context_error:
                dataset["context_resolution_error"] = context_error
                dataset["stats"]["unmatched_row_count"] = None
        if read_result.get("truncated"):
            dataset["truncated"] = True
        if verify_presence and not dataset.get("endpoint_presence_verified"):
            dataset["status"] = EDGE_STATUS_PENDING
            dataset["data_condition"] = {"status": "not_verified", "blocking": False}
            dataset["stats"]["match_rate"] = None
            dataset["note"] = "未能读取完整实际端点上下文，关系覆盖尚未验证。"
        elif edges:
            dataset["status"] = EDGE_STATUS_AVAILABLE
            dataset["note"] = f"由连接表 {spec.get('driver_table')} 的 {len(source_rows)} 行真实数据生成。"
        else:
            dataset["status"] = EDGE_STATUS_NO_ROWS
            if read_result.get("error"):
                dataset["note"] = f"读取连接表数据失败：{read_result.get('error')}"
            elif dataset["requires_data_plane_context"] and not contexts:
                dataset["note"] = (
                    f"连接表 {spec.get('driver_table')} 的前 {len(source_rows)} 行需要按连接字段"
                    "补一次跨表关联才能算出实例，本次关联没有取到数据"
                    + (f"（{context_reason}）" if context_reason else "")
                    + "；这不影响正式发布，同步执行期会重新解析。"
                )
            else:
                dataset["note"] = (
                    f"连接表 {spec.get('driver_table')} 已扫描的前 {len(source_rows)} 行里没有可用的关联行"
                    "（该表可能混放多种关联），因此这套样例数据里没有该关系的实例（不影响正式发布）。"
                )
        datasets.append(dataset)
    return datasets
