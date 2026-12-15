"""业务流程 → 知识素材候选 的确定性沉淀服务。

画布保存（人工自动保存 / AI 补全）后按设计文档 §17 的系统映射表幂等 upsert 候选：
- 泳道（业务对象）→ 候选对象（object_type=business_object）
- 活动/事件节点 → 所属对象的动作/函数候选（knowledge_object_actions）
- 状态节点「对象.状态」→ 对象的状态属性
- 参与对象节点 → 候选对象（object_type=participant_object）
- 判断节点 → 决策规则（rule_kind=decision，出边 label 为条件；权限归授权系统，副作用由出边指向状态表达）
- 流转 → 候选关系（predicate=label；label 为空时缺省不生成，待补）
全部候选携带 source_summary={flow_id, flow_name} 依据；只增不删（增量收敛）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models import (
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeObjectAction,
    KnowledgeObjectAttribute,
    KnowledgeRelation,
    KnowledgeRule,
)

logger = get_logger(__name__)

FLOW_SOURCE_CONFIDENCE = 0.8


# ── 纯推导层（可单测）────────────────────────────────────────
def _state_object_and_attribute(name: str) -> tuple[str, str]:
    """「对象.状态」→ (对象名, 状态名)；无法解析时整体作为属性名。"""
    text = str(name or '').strip()
    if '.' in text:
        obj, _, attr = text.partition('.')
        obj = obj.strip()
        attr = attr.strip()
        if obj and attr:
            return obj, attr
    return '', (text or '状态')


def _node_owner(node: dict) -> str:
    """节点归属的对象名：所属泳道优先，其次节点自身。"""
    return str(node.get('actor') or '').strip() or str(node.get('name') or '').strip()


def derive_flow_candidate_plan(
    flow_name: str,
    participants: List[str],
    nodes: List[dict],
    edges: List[dict],
) -> Dict[str, List[dict]]:
    """从流程数据推导候选计划（不触库）。"""
    plan: Dict[str, List[dict]] = {
        'objects': [],
        'actions': [],
        'attributes': [],
        'rules': [],
        'relations': [],
    }
    object_names: set[str] = set()

    def ensure_object(name: str, object_type: str = 'business_object', definition: str = '') -> None:
        name = str(name or '').strip()
        if not name:
            return
        if name not in object_names:
            object_names.add(name)
            plan['objects'].append({
                'name': name,
                'object_type': object_type,
                'definition': definition,
            })

    # 1) 泳道 → 业务对象
    for participant in participants or []:
        ensure_object(participant, 'business_object')

    node_by_id = {str(node.get('id')): node for node in nodes if isinstance(node, dict)}
    node_names = {str(node.get('id')): str(node.get('name') or '') for node in nodes if isinstance(node, dict)}

    # 2) 节点 → 对象 / 动作 / 状态属性 / 决策规则
    for node in nodes:
        if not isinstance(node, dict):
            continue
        kind = str(node.get('kind') or 'activity').lower()
        name = str(node.get('name') or '').strip()
        actor = str(node.get('actor') or '').strip()
        description = str(node.get('description') or '').strip()
        if kind in ('start', 'end') or not name:
            continue
        if kind == 'activity':
            # 活动：名称=所属泳道时节点即对象本体（动作名=节点名）；
            # 名称≠所属泳道时动作挂在泳道对象下
            owner = actor or name
            ensure_object(owner, 'business_object')
            plan['actions'].append({
                'object': owner,
                'name': name,
                'kind': 'function',
                'definition': description,
            })
        elif kind == 'event':
            owner = actor or name
            ensure_object(owner, 'business_object')
            plan['actions'].append({
                'object': owner,
                'name': name,
                'kind': 'event',
                'definition': description,
            })
        elif kind == 'state':
            obj_name, attr_name = _state_object_and_attribute(name)
            owner = obj_name or actor or name
            ensure_object(owner, 'business_object')
            plan['attributes'].append({
                'object': owner,
                'name': attr_name,
                'definition': description or f'状态：{name}',
            })
        elif kind == 'participant':
            ensure_object(name, 'participant_object', description)
        elif kind == 'gateway':
            conditions = [
                str(edge.get('label') or '').strip()
                for edge in edges
                if str(edge.get('source')) == str(node.get('id'))
                and str(edge.get('type') or '').lower() == 'decision'
            ]
            conditions = [c for c in conditions if c]
            plan['rules'].append({
                'name': name,
                'object': actor or '',
                'conditions': conditions,
                'definition': description or f'判断：{name}',
            })

    # 3) 流转 → 候选关系（label 为谓词；label 为空缺省不生成）
    def resolve_object(node_id: str) -> str:
        node = node_by_id.get(str(node_id))
        if not node:
            return ''
        kind = str(node.get('kind') or '').lower()
        if kind == 'state':
            obj_name, _ = _state_object_and_attribute(str(node.get('name') or ''))
            return obj_name or _node_owner(node)
        return _node_owner(node)

    for edge in edges:
        if not isinstance(edge, dict):
            continue
        label = str(edge.get('label') or '').strip()
        if not label:
            continue
        subject = resolve_object(edge.get('source'))
        obj = resolve_object(edge.get('target'))
        if not subject or not obj or subject == obj:
            continue
        plan['relations'].append({
            'subject': subject,
            'predicate': label,
            'object': obj,
            'relation_type': str(edge.get('type') or 'sequence').lower(),
        })
    return plan


# ── 落库层（幂等 upsert）────────────────────────────────────
async def _find_object(session: AsyncSession, project_id: int, name: str) -> Optional[KnowledgeObject]:
    result = await session.execute(
        select(KnowledgeObject).where(
            KnowledgeObject.project_id == project_id,
            KnowledgeObject.canonical_name == name,
        )
    )
    return result.scalar_one_or_none()


async def _find_action(session: AsyncSession, object_id: int, name: str) -> Optional[KnowledgeObjectAction]:
    result = await session.execute(
        select(KnowledgeObjectAction).where(
            KnowledgeObjectAction.object_id == object_id,
            KnowledgeObjectAction.name == name,
        )
    )
    return result.scalar_one_or_none()


async def _find_attribute(session: AsyncSession, object_id: int, name: str) -> Optional[KnowledgeObjectAttribute]:
    result = await session.execute(
        select(KnowledgeObjectAttribute).where(
            KnowledgeObjectAttribute.object_id == object_id,
            KnowledgeObjectAttribute.name == name,
        )
    )
    return result.scalar_one_or_none()


async def _find_rule(session: AsyncSession, project_id: int, name: str) -> Optional[KnowledgeRule]:
    result = await session.execute(
        select(KnowledgeRule).where(
            KnowledgeRule.project_id == project_id,
            KnowledgeRule.name == name,
        )
    )
    return result.scalar_one_or_none()


async def _find_relation(
    session: AsyncSession,
    project_id: int,
    subject_id: int,
    predicate: str,
    object_id: int,
) -> Optional[KnowledgeRelation]:
    result = await session.execute(
        select(KnowledgeRelation).where(
            KnowledgeRelation.project_id == project_id,
            KnowledgeRelation.subject_object_id == subject_id,
            KnowledgeRelation.predicate == predicate,
            KnowledgeRelation.object_object_id == object_id,
        )
    )
    return result.scalar_one_or_none()


async def sync_flow_candidates(session: AsyncSession, flow: KnowledgeFlow) -> Dict[str, Any]:
    """把流程沉淀为知识素材候选（幂等）。返回各类候选数量统计。"""
    project_id = flow.project_id
    flow_name = flow.name or ''
    plan = derive_flow_candidate_plan(
        flow_name,
        list(flow.participants_json or []),
        list(flow.nodes_json or []),
        list(flow.edges_json or []),
    )
    evidence = {'flow_id': flow.id, 'flow_name': flow_name}
    stats = {'objects': 0, 'actions': 0, 'attributes': 0, 'rules': 0, 'relations': 0}

    # 1) 对象（含泳道）
    object_ids: Dict[str, int] = {}
    for item in plan['objects']:
        name = item['name']
        obj = await _find_object(session, project_id, name)
        if obj is None:
            obj = KnowledgeObject(
                project_id=project_id,
                canonical_name=name,
                display_name=name,
                object_type=item['object_type'],
                definition=item.get('definition') or None,
                confidence=FLOW_SOURCE_CONFIDENCE,
                source_summary=evidence,
            )
            session.add(obj)
            await session.flush()
            stats['objects'] += 1
        else:
            if not obj.object_type:
                obj.object_type = item['object_type']
            obj.source_summary = {**(obj.source_summary or {}), **evidence}
        object_ids[name] = obj.id

    # 2) 动作/函数
    for item in plan['actions']:
        object_id = object_ids.get(item['object'])
        if not object_id:
            continue
        action = await _find_action(session, object_id, item['name'])
        if action is None:
            session.add(KnowledgeObjectAction(
                object_id=object_id,
                name=item['name'],
                display_name=item['name'],
                kind=item['kind'],
                definition=item.get('definition') or None,
                source_summary=evidence,
                confidence=FLOW_SOURCE_CONFIDENCE,
            ))
            stats['actions'] += 1
        else:
            action.kind = item['kind']
            action.definition = action.definition or item.get('definition')
            action.source_summary = {**(action.source_summary or {}), **evidence}

    # 3) 状态属性
    for item in plan['attributes']:
        object_id = object_ids.get(item['object'])
        if not object_id:
            continue
        attr = await _find_attribute(session, object_id, item['name'])
        if attr is None:
            session.add(KnowledgeObjectAttribute(
                object_id=object_id,
                name=item['name'],
                display_name=item['name'],
                data_type='state',
                definition=item.get('definition') or None,
                source_field_hint=evidence,
                confidence=FLOW_SOURCE_CONFIDENCE,
            ))
            stats['attributes'] += 1
        else:
            attr.source_field_hint = {**(attr.source_field_hint or {}), **evidence}

    # 4) 判断 → 决策规则
    for item in plan['rules']:
        rule = await _find_rule(session, project_id, item['name'])
        applicable_object_id = object_ids.get(item['object']) if item['object'] else None
        condition = ' | '.join(item['conditions']) or None
        if rule is None:
            session.add(KnowledgeRule(
                project_id=project_id,
                name=item['name'],
                rule_kind='decision',
                description=item.get('definition') or None,
                condition_expression=condition,
                applicable_object_id=applicable_object_id,
                confidence=FLOW_SOURCE_CONFIDENCE,
            ))
            stats['rules'] += 1
        else:
            rule.rule_kind = rule.rule_kind or 'decision'
            rule.condition_expression = rule.condition_expression or condition
            if applicable_object_id and not rule.applicable_object_id:
                rule.applicable_object_id = applicable_object_id

    # 5) 流转 → 候选关系
    for item in plan['relations']:
        subject_id = object_ids.get(item['subject'])
        target_id = object_ids.get(item['object'])
        if not subject_id or not target_id:
            continue
        relation = await _find_relation(session, project_id, subject_id, item['predicate'], target_id)
        if relation is None:
            session.add(KnowledgeRelation(
                project_id=project_id,
                subject_object_id=subject_id,
                predicate=item['predicate'],
                object_object_id=target_id,
                relation_type=item['relation_type'],
                evidence_type='flow',
                confidence=FLOW_SOURCE_CONFIDENCE,
            ))
            stats['relations'] += 1
        else:
            relation.evidence_type = relation.evidence_type or 'flow'

    return stats
