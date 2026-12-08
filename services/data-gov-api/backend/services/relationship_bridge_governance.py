"""关系专属关联表声明的管理员治理。"""
from collections.abc import Mapping

from sqlalchemy import select

from app.models import OntologyRelationship
from app.models.relationship_bridge_declaration import RelationshipBridgeDeclaration
from services.object_relationship_binding import normalize_relationship_mapping
from services.relationship_identity_evidence import _endpoint_key


async def bridge_attribute_dependents(db, *, project_id, ontology_id, entity_id, attribute_key):
    rows = (await db.execute(select(RelationshipBridgeDeclaration, OntologyRelationship).join(
        OntologyRelationship, OntologyRelationship.id == RelationshipBridgeDeclaration.relationship_id).where(
        RelationshipBridgeDeclaration.project_id == project_id,
        RelationshipBridgeDeclaration.ontology_id == ontology_id))).all()
    return [relation.relationship_key for declaration, relation in rows
            if any(getattr(relation, side + '_entity_id') == entity_id
                   and declaration.declaration.get(side + '_entity_id') == entity_id
                   and any(item.get('object_attribute') == attribute_key
                           for item in declaration.declaration.get(side + '_keys', []))
                   for side in ('source', 'target'))]


async def set_bridge_declaration(db, *, project_id, ontology_id, relationship_id, declaration, user_id):
    from services.object_relationship_service import apply_relationship_compilation, compile_object_relationship
    from services.ontology_repository import OntologyRepository

    relation = await db.scalar(select(OntologyRelationship).where(
        OntologyRelationship.id == relationship_id, OntologyRelationship.project_id == project_id,
        OntologyRelationship.ontology_id == ontology_id).with_for_update())
    if relation is None:
        raise LookupError('关系不存在')
    if not relation.relationship_definition or relation.relationship_definition.get('realization') != 'materialize':
        raise ValueError('关系必须声明按数据生成')
    if relation.relationship_mapping:
        raise ValueError('关系已有显式绑定，请先处理该绑定')
    if (relation.relationship_definition.get('match') or {}).get('conditions'):
        raise ValueError('关系已有对象属性匹配条件，不能同时声明关联表')
    if not isinstance(declaration, Mapping) or set(declaration) != {
        'bridge', 'source_keys', 'target_keys', 'source_conditions', 'target_conditions'}:
        raise ValueError('关联表声明字段无效')
    bridge = declaration['bridge']
    if not isinstance(bridge, Mapping) or set(bridge) - {'datasource_id', 'table_name', 'schema_name', 'table_ref'}:
        raise ValueError('关联表来源无效')
    mapping = normalize_relationship_mapping({'version': 'object-relationship-mapping/v1', 'kind': 'junction',
        **bridge, 'source_conditions': declaration['source_conditions'], 'target_conditions': declaration['target_conditions']})
    clean = {'bridge': {k: mapping[k] for k in ('datasource_id', 'table_name', 'schema_name', 'table_ref') if k in mapping},
             'source_entity_id': relation.source_entity_id, 'target_entity_id': relation.target_entity_id}
    for side in ('source', 'target'):
        parts = declaration[side + '_keys']
        if not isinstance(parts, list) or not parts:
            raise ValueError('每一侧必须声明完整键组')
        clean[side + '_keys'] = []
        for part in parts:
            if (not isinstance(part, Mapping) or set(part) != {'endpoint', 'object_attribute'}
                    or not isinstance(part['object_attribute'], str)):
                raise ValueError('键组格式无效')
            endpoint = part['endpoint']
            if not isinstance(endpoint, Mapping) or set(endpoint) - {'datasource_id', 'table_name', 'schema_name', 'table_ref', 'field_name'} or not _endpoint_key(endpoint):
                raise ValueError('键组来源无效')
            clean[side + '_keys'].append({'endpoint': dict(endpoint), 'object_attribute': part['object_attribute']})
        clean[side + '_conditions'] = mapping[side + '_conditions']
    row = await db.scalar(select(RelationshipBridgeDeclaration).where(RelationshipBridgeDeclaration.relationship_id == relation.id))
    if row is None:
        row = RelationshipBridgeDeclaration(project_id=project_id, ontology_id=ontology_id,
            relationship_id=relation.id, confirmed_by=user_id, declaration=clean)
        db.add(row)
    else:
        row.confirmed_by = user_id
        row.declaration = clean
    await db.flush()
    result = await compile_object_relationship(db, project_id=project_id, ontology_id=ontology_id,
        relationship=relation, repository=OntologyRepository(db))
    if result['status'] != 'ready':
        raise ValueError(f"声明未通过来源依据校验: {result.get('dependencies')}")
    apply_relationship_compilation(relation, result, invalidate_evidence=True)
    await db.flush()
    return result


async def revoke_bridge_declaration(db, *, project_id, ontology_id, relationship_id):
    from services.object_relationship_service import apply_relationship_compilation, compile_object_relationship
    from services.ontology_repository import OntologyRepository

    relation = await db.scalar(select(OntologyRelationship).where(
        OntologyRelationship.id == relationship_id, OntologyRelationship.project_id == project_id,
        OntologyRelationship.ontology_id == ontology_id).with_for_update())
    if relation is None:
        raise LookupError('关系不存在')
    row = await db.scalar(select(RelationshipBridgeDeclaration).where(
        RelationshipBridgeDeclaration.relationship_id == relation.id,
        RelationshipBridgeDeclaration.project_id == project_id,
        RelationshipBridgeDeclaration.ontology_id == ontology_id))
    if row:
        await db.delete(row)
        await db.flush()
        result = await compile_object_relationship(db, project_id=project_id, ontology_id=ontology_id,
            relationship=relation, repository=OntologyRepository(db))
        apply_relationship_compilation(relation, result, invalidate_evidence=True)
        await db.flush()
