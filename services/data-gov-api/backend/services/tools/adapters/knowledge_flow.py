"""manage_business_flow 工具适配器：业务流程的定向增删改查（面向 Harness）。

大流程策略：
- detail 模式按页返回节点/流转（node_page/node_limit、edge_page/edge_limit），避免一次读入全量内容撑爆上下文；
- update 只提交要修改的部分（未提交字段保持不变）；节点/流转支持整图替换（nodes/edges）与增量操作（node_ops/edge_ops 的 add/update/delete），大流程不必整图回读再重发；
- 节点删除自动剪除悬空流转；流转端点做确定性校验；
- 更新保存后自动按设计文档 §17 同步知识素材候选（幂等），返回沉淀统计。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeFlow
from app.models.knowledge_v2 import KnowledgeEvidence
from services.tools.adapters.knowledge import (
    _flow_node_id,
    _normalized_flow_edges,
    _safe_int,
    _valid_flow_nodes,
)

DEFAULT_NODE_LIMIT = 40
DEFAULT_EDGE_LIMIT = 60
MAX_PAGE_LIMIT = 200


async def _resolve_flow(
    db: AsyncSession,
    project_id: int,
    payload: Dict[str, Any],
) -> Optional[KnowledgeFlow]:
    flow_id = _safe_int(payload.get("flow_id") or payload.get("knowledge_id"))
    if flow_id is not None:
        result = await db.execute(
            select(KnowledgeFlow).where(
                KnowledgeFlow.id == int(flow_id),
                KnowledgeFlow.project_id == project_id,
            )
        )
        return result.scalar_one_or_none()
    name = str(payload.get("name") or "").strip()
    if not name:
        return None
    result = await db.execute(
        select(KnowledgeFlow)
        .where(
            KnowledgeFlow.project_id == project_id,
            func.lower(KnowledgeFlow.name) == name.lower(),
        )
        .order_by(KnowledgeFlow.id.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def _page_arg(payload: Dict[str, Any], key: str, default: int) -> int:
    try:
        value = int(payload.get(key) or default)
    except (TypeError, ValueError):
        return default
    return min(MAX_PAGE_LIMIT, max(1, value))


def _flow_payload(flow: KnowledgeFlow, payload: Dict[str, Any]) -> Dict[str, Any]:
    """summary 只回元信息；detail 按页回节点/流转（大流程不一次全量）。"""
    nodes = list(flow.nodes_json or [])
    edges = list(flow.edges_json or [])
    base: Dict[str, Any] = {
        "id": flow.id,
        "name": flow.name,
        "flow_type": flow.flow_type,
        "description": flow.description or "",
        "participants": list(flow.participants_json or []),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "updated_at": flow.updated_at.isoformat() if flow.updated_at else None,
    }
    if str(payload.get("mode") or "summary").strip().lower() != "detail":
        return base
    node_page = _page_arg(payload, "node_page", 1)
    node_limit = _page_arg(payload, "node_limit", DEFAULT_NODE_LIMIT)
    edge_page = _page_arg(payload, "edge_page", 1)
    edge_limit = _page_arg(payload, "edge_limit", DEFAULT_EDGE_LIMIT)
    node_start = (node_page - 1) * node_limit
    edge_start = (edge_page - 1) * edge_limit
    return {
        **base,
        "nodes": nodes[node_start:node_start + node_limit],
        "edges": edges[edge_start:edge_start + edge_limit],
        "nodes_truncated": node_start + node_limit < len(nodes),
        "edges_truncated": edge_start + edge_limit < len(edges),
        "pagination": {
            "node_page": node_page,
            "node_limit": node_limit,
            "edge_page": edge_page,
            "edge_limit": edge_limit,
        },
    }


def _node_key(node: Any) -> Optional[str]:
    """节点的稳定身份键：id > node_id > key。"""
    if isinstance(node, dict):
        for key in ("id", "node_id", "key"):
            value = node.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return None


def _edge_key(edge: Any) -> Optional[Tuple[str, str]]:
    """流转的稳定身份键：(source, target)。"""
    if not isinstance(edge, dict):
        return None
    source = str(edge.get("source") or "").strip()
    target = str(edge.get("target") or "").strip()
    if not source or not target:
        return None
    return (source, target)


def _apply_node_ops(
    nodes: List[Any], raw_ops: Any, issues: List[str]
) -> Tuple[List[Any], List[str]]:
    """按 node_ops 增量修改节点：add 追加（同 id 视为替换）/ update 按 id 替换 / delete 按 id 删除。

    返回 (新节点列表, 被删除的节点 id 列表)。
    """
    result = list(nodes)
    removed_ids: List[str] = []
    if raw_ops is None:
        return result, removed_ids
    if not isinstance(raw_ops, list):
        issues.append("node_ops 必须是数组")
        return result, removed_ids
    for raw_op in raw_ops:
        if not isinstance(raw_op, dict):
            issues.append("node_ops 每项必须是 {op, node} 对象")
            continue
        op = str(raw_op.get("op") or "").strip().lower()
        raw_node = raw_op.get("node")
        if not isinstance(raw_node, dict) or not str(
            raw_node.get("name") or ""
        ).strip():
            issues.append(f"node_ops 的 {op or '未知'} 操作缺少有效 node 对象（需含 name）")
            continue
        node = dict(raw_node)
        key = _node_key(node)
        if op == "add":
            if key is not None and any(_node_key(existing) == key for existing in result):
                result = [
                    node if _node_key(existing) == key else existing for existing in result
                ]
            else:
                result.append(node)
        elif op in {"update", "delete"}:
            if key is None:
                issues.append(f"node_ops 的 {op} 操作缺少节点 id")
                continue
            if not any(_node_key(existing) == key for existing in result):
                issues.append(f"node_ops 的 {op} 操作未找到节点 id={key}")
                continue
            if op == "delete":
                result = [existing for existing in result if _node_key(existing) != key]
                removed_ids.append(key)
            else:
                result = [
                    node if _node_key(existing) == key else existing for existing in result
                ]
        else:
            issues.append(f"node_ops 不支持 op={op}（只支持 add/update/delete）")
    return result, removed_ids


def _apply_edge_ops(edges: List[Any], raw_ops: Any, issues: List[str]) -> List[Any]:
    """按 edge_ops 增量修改流转：(source, target) 为身份键。"""
    result = list(edges)
    if raw_ops is None:
        return result
    if not isinstance(raw_ops, list):
        issues.append("edge_ops 必须是数组")
        return result
    for raw_op in raw_ops:
        if not isinstance(raw_op, dict):
            issues.append("edge_ops 每项必须是 {op, edge} 对象")
            continue
        op = str(raw_op.get("op") or "").strip().lower()
        raw_edge = raw_op.get("edge")
        if not isinstance(raw_edge, dict):
            issues.append(f"edge_ops 的 {op or '未知'} 操作缺少 edge 对象")
            continue
        edge = dict(raw_edge)
        key = _edge_key(edge)
        if op == "add":
            if key is not None and any(_edge_key(existing) == key for existing in result):
                issues.append(f"edge_ops 的 add：流转 {key} 已存在（请用 update）")
                continue
            result.append(edge)
        elif op in {"update", "delete"}:
            if key is None:
                issues.append(f"edge_ops 的 {op} 操作缺少 source/target")
                continue
            if not any(_edge_key(existing) == key for existing in result):
                issues.append(f"edge_ops 的 {op} 操作未找到流转 source={key[0]}, target={key[1]}")
                continue
            if op == "delete":
                result = [existing for existing in result if _edge_key(existing) != key]
            else:
                result = [
                    edge if _edge_key(existing) == key else existing for existing in result
                ]
        else:
            issues.append(f"edge_ops 不支持 op={op}（只支持 add/update/delete）")
    return result


def _validate_edge_endpoints(edges: List[Any], nodes: List[Any], issues: List[str]) -> None:
    """确定性校验：流转端点必须引用存在的节点。"""
    node_ids = set()
    for index, node in enumerate(nodes):
        node_ids.add(_flow_node_id(node, index))
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source") or "").strip()
        target = str(edge.get("target") or "").strip()
        if source and source not in node_ids:
            issues.append(f"流转 source={source} 引用了不存在的节点")
        if target and target not in node_ids:
            issues.append(f"流转 target={target} 引用了不存在的节点")


async def adapter_manage_business_flow(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    project_id = int(payload.get("project_id") or getattr(conversation, "project_id", 0) or 0)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    operation = str(payload.get("operation") or "").strip().lower()
    if operation not in {"get", "update", "delete"}:
        return {
            "success": False,
            "error": {"code": "invalid_operation", "message": "operation 必须是 get/update/delete"},
        }, "failed", False

    flow = await _resolve_flow(db, project_id, payload)

    if operation == "get":
        if flow is None:
            return {"success": False, "error": "流程不存在（请提供 flow_id 或项目内唯一的 name）"}, "failed", False
        return {"success": True, "data": _flow_payload(flow, payload)}, "ok", True

    if operation == "delete":
        if flow is None:
            return {"success": False, "error": "流程不存在，无法删除"}, "failed", False
        flow_id = int(flow.id)
        await db.execute(
            sa_delete(KnowledgeEvidence).where(
                KnowledgeEvidence.project_id == project_id,
                KnowledgeEvidence.knowledge_type == "flow",
                KnowledgeEvidence.knowledge_id == flow_id,
            )
        )
        await db.delete(flow)
        await db.flush()
        return {"success": True, "data": {"deleted_flow_id": flow_id}}, "ok", True

    # update：只提交要修改的部分；未提交字段保持不变
    if flow is None:
        return {"success": False, "error": "流程不存在（更新请提供正确的 flow_id 或 name）"}, "failed", False
    issues: list[str] = []
    applied: Dict[str, Any] = {}
    new_name: Optional[str] = None
    new_description: Optional[str] = None
    new_participants: Optional[List[str]] = None
    if payload.get("name"):
        new_name = str(payload["name"]).strip()[:255]
    if "description" in payload:
        new_description = str(payload.get("description") or "") or None
    if "participants" in payload:
        raw = payload.get("participants")
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            issues.append("participants 必须是字符串列表")
        else:
            new_participants = [item.strip() for item in raw if item.strip()]

    # 节点：支持整图替换（nodes）与增量操作（node_ops），两者同时提交时先替换再执行增量
    final_nodes: List[Any] = [dict(n) if isinstance(n, dict) else n for n in (flow.nodes_json or [])]
    nodes_touched = "nodes" in payload or "node_ops" in payload
    if "nodes" in payload:
        final_nodes = _valid_flow_nodes({"nodes": payload.get("nodes")})
        if len(final_nodes) < 1:
            issues.append("nodes 至少需要一个有效节点")
    removed_node_ids: List[str] = []
    if "node_ops" in payload:
        final_nodes, removed_node_ids = _apply_node_ops(final_nodes, payload.get("node_ops"), issues)
        final_nodes = _valid_flow_nodes({"nodes": final_nodes})
        if len(final_nodes) < 1:
            issues.append("node_ops 执行后 nodes 至少需要一个有效节点")

    # 流转：整图替换（edges）或增量操作（edge_ops）；节点删除后自动剪除悬空流转
    final_edges: List[Any] = [dict(e) if isinstance(e, dict) else e for e in (flow.edges_json or [])]
    edges_touched = "edges" in payload or "edge_ops" in payload
    if "edges" in payload:
        final_edges = _normalized_flow_edges({"edges": payload.get("edges")}, final_nodes)
    if "edge_ops" in payload:
        final_edges = _apply_edge_ops(final_edges, payload.get("edge_ops"), issues)
    if removed_node_ids and not edges_touched:
        removed_set = set(removed_node_ids)
        before_prune = len(final_edges)
        final_edges = [
            edge
            for edge in final_edges
            if str((edge.get("source") if isinstance(edge, dict) else "") or "").strip()
            not in removed_set
            and str((edge.get("target") if isinstance(edge, dict) else "") or "").strip()
            not in removed_set
        ]
        if len(final_edges) < before_prune:
            applied["pruned_edges"] = before_prune - len(final_edges)
    _validate_edge_endpoints(final_edges, final_nodes, issues)

    if issues:
        return {
            "success": False,
            "error": {"code": "invalid_flow_payload", "message": "；".join(issues)},
        }, "failed", False
    if new_name is not None:
        flow.name = new_name
        applied["name"] = new_name
    if new_description is not None:
        flow.description = new_description
        applied["description"] = True
    if new_participants is not None:
        flow.participants_json = new_participants
        applied["participants"] = len(new_participants)
    if nodes_touched:
        flow.nodes_json = final_nodes
        applied["nodes"] = len(final_nodes)
    # 节点删除产生的剪除结果也要写回（即使本轮没有显式提交 edges/edge_ops）
    if edges_touched or removed_node_ids:
        flow.edges_json = final_edges
        applied["edges"] = len(final_edges)
    await db.flush()

    # 画布保存即沉淀（设计文档 §17）：更新后同步知识素材候选（幂等，失败不阻断更新）
    candidate_stats: Dict[str, Any] = {}
    try:
        from services.flow_candidate_sync_service import sync_flow_candidates

        candidate_stats = await sync_flow_candidates(db, flow)
    except Exception:  # pragma: no cover - 沉淀失败降级
        candidate_stats = {}
    return {
        "success": True,
        "data": {
            **_flow_payload(flow, {"mode": "summary"}),
            "applied": applied,
            "candidates_synced": candidate_stats,
        },
    }, "ok", True
