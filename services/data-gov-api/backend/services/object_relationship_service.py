"""对象关系的项目隔离编译接线；不以数据依赖阻断语义定义保存。"""
from collections import defaultdict

from sqlalchemy import select

from app.models import DataSource, OntologyAttribute, OntologyEntity, OntologyRelationship, TableSchema
from app.models.relationship_bridge_declaration import RelationshipBridgeDeclaration
from services.generated_identity_attribute_contract import is_generated_identity_attribute
from services.object_relationship_definition import _key, _mapping_target, compile_relationship_definition


class RelationshipCompilationBatch:
    """一次顺序编译共用权威输入；不缓存编译结论，不跨事务或权威数据的写入阶段复用。"""

    def __init__(self, db, *, project_id, ontology_id, repository):
        self.db = db
        self.project_id = project_id
        self.ontology_id = ontology_id
        self.repository = repository
        self._loaded_endpoint_ids = set()
        self._entities = {}
        self._attrs = defaultdict(list)
        self._identities = {}
        self._mappings = None
        self._excluded_fields = None
        self._column_bindings = None
        self._schema_rows = {}
        self._datasource_types = {}
        self._missing_datasource_ids = set()
        self._reference_facts = {}
        self._declarations = {}

    async def prepare(self, relationships):
        """可选：批量预取端点与需要回读的桥声明。"""
        relationships = [relation for relation in relationships if relation.relationship_definition]
        await self._load_endpoints({entity_id for relation in relationships
                                    for entity_id in (relation.source_entity_id, relation.target_entity_id)})
        missing = {relation.id for relation in relationships
                   if getattr(relation, 'id', None) and not getattr(relation, 'relationship_mapping', None)
                   and isinstance(relation.relationship_definition, dict)
                   and relation.relationship_definition.get('realization') == 'materialize'} - self._declarations.keys()
        if missing:
            rows = (await self.db.execute(self._declaration_query().where(
                RelationshipBridgeDeclaration.relationship_id.in_(missing),
            ))).scalars().all()
            self._declarations.update(dict.fromkeys(missing))
            self._declarations.update((row.relationship_id, row) for row in rows)

    def _declaration_query(self):
        return select(RelationshipBridgeDeclaration).where(
            RelationshipBridgeDeclaration.project_id == self.project_id,
            RelationshipBridgeDeclaration.ontology_id == self.ontology_id,
        )

    async def _bridge_declaration(self, relationship_id):
        if relationship_id not in self._declarations:
            self._declarations[relationship_id] = await self.db.scalar(self._declaration_query().where(
                RelationshipBridgeDeclaration.relationship_id == relationship_id))
        return self._declarations[relationship_id]

    async def _load_endpoints(self, ids):
        missing = set(ids) - self._loaded_endpoint_ids
        if not missing:
            return
        entities = (await self.db.execute(select(OntologyEntity).where(
            OntologyEntity.project_id == self.project_id, OntologyEntity.ontology_id == self.ontology_id,
            OntologyEntity.id.in_(missing),
        ))).scalars().all()
        valid_ids = {entity.id for entity in entities}
        if valid_ids:
            attrs = (await self.db.execute(select(OntologyAttribute).where(
                OntologyAttribute.entity_id.in_(valid_ids),
            ))).scalars().all()
            for attr in attrs:
                self._attrs[attr.entity_id].append(attr)
        self._entities.update((entity.id, entity) for entity in entities)
        self._loaded_endpoint_ids.update(missing)

    def _payload(self, entity):
        return {'entity_key': entity.entity_key, 'project_id': self.project_id, 'ontology_id': self.ontology_id,
                'attributes': [{'attribute_key': a.attr_key, 'data_type': a.data_type, 'enabled': a.enabled,
                                'generation_spec': getattr(a, 'generation_spec', None)}
                               for a in self._attrs[entity.id]]}

    async def _mapping_definitions(self, entity_keys):
        if self._mappings is None:
            mappings = await self.repository.list_field_mappings(project_id=self.project_id, ontology_id=self.ontology_id,
                prepare_legacy=False, include_effective_ir=True)
            by_entity = defaultdict(list)
            for mapping in mappings.get('mapping_definitions') or []:
                if mapping.get('status') not in {'ignored', 'unresolved', 'superseded'} and not mapping.get('scope_suppressed'):
                    by_entity[_mapping_target(mapping)[0]].append(mapping)
            self._mappings = by_entity
        return [m for key in dict.fromkeys(entity_keys) for m in self._mappings.get(key, ())]

    async def _scope_index(self):
        if self._excluded_fields is None:
            from services.ontology_modeling_scope import OntologyModelingScopeService

            modeling_scope = await OntologyModelingScopeService(self.db).resolve_project(self.project_id)
            excluded = defaultdict(list)
            for item in modeling_scope.inventory:
                if item.target_type == 'field' and modeling_scope.is_excluded(item.resource_key):
                    for alias in {item.table_name, item.table_ref}:
                        excluded[(item.datasource_id, alias, item.field_name)].append(item)
            self._excluded_fields = excluded
        return self._excluded_fields

    async def _column_binding_index(self):
        if self._column_bindings is None:
            from services.field_value_binding_index import build_column_binding_index

            self._column_bindings = await build_column_binding_index(self.db, project_id=self.project_id)
        return self._column_bindings

    async def _table_schemas(self, scope):
        key = scope['datasource_id'], scope['table_name']
        if key not in self._schema_rows:
            self._schema_rows[key] = (await self.db.execute(select(TableSchema).join(
                DataSource, DataSource.id == TableSchema.data_source_id).where(
                DataSource.project_id == self.project_id, DataSource.id == key[0],
                TableSchema.table_name == key[1],
            ))).scalars().all()
        return [row for row in self._schema_rows[key]
                if all(not scope.get(k) or scope[k] == getattr(row, k) for k in ('schema_name', 'table_ref'))]

    async def _source_types(self, ids):
        missing = ids - self._datasource_types.keys() - self._missing_datasource_ids
        if missing:
            rows = (await self.db.execute(select(DataSource.id, DataSource.type).where(
                DataSource.project_id == self.project_id, DataSource.id.in_(missing),
            ))).all()
            self._datasource_types.update(rows)
            self._missing_datasource_ids.update(missing - self._datasource_types.keys())
        return {i: self._datasource_types[i] for i in ids if i in self._datasource_types}

    async def _identity_reference_facts(self, datasource_ids):
        from services.relationship_identity_evidence_loader import load_identity_reference_facts

        # 不用全项目事实替代查询：事实加载器对集合外已确认引用保留冲突证据。
        ids = frozenset(i for i in datasource_ids if type(i) is int and i > 0)
        if ids not in self._reference_facts:
            self._reference_facts[ids] = await load_identity_reference_facts(
                self.db, project_id=self.project_id, datasource_ids=ids)
        return self._reference_facts[ids]

    async def compile(self, relationship, *, strict_mapping=False):
        return await _compile_object_relationship(self, relationship, strict_mapping=strict_mapping)


async def compile_object_relationship(db, *, project_id, ontology_id, relationship, repository, strict_mapping=False):
    batch = RelationshipCompilationBatch(db, project_id=project_id, ontology_id=ontology_id, repository=repository)
    return await batch.compile(relationship, strict_mapping=strict_mapping)


async def _compile_object_relationship(batch, relationship, *, strict_mapping):
    ids = [relationship.source_entity_id, relationship.target_entity_id]
    await batch._load_endpoints(ids)
    if any(i not in batch._entities for i in ids):
        raise ValueError('关系两端必须是当前本体中的对象')
    entities = {i: batch._entities[i] for i in ids}
    source_entity, target_entity = (batch._payload(entities[i]) for i in ids)
    from services.object_relationship_binding import normalize_relationship_mapping

    binding = normalize_relationship_mapping(getattr(relationship, 'relationship_mapping', None) or {},
        source_entity=source_entity, target_entity=target_entity)
    definition = relationship.relationship_definition or {}
    match = definition.get('match') if isinstance(definition, dict) else None
    same_row = isinstance(match, dict) and match.get('kind') == 'same_row'
    if same_row and binding:
        raise ValueError('same_row 不接受独立桥表绑定')
    if not binding and isinstance(definition, dict) and definition.get('realization') != 'materialize':
        # 仍校验对象定义；无桥的语义/暂缓关系不依赖数据映射、来源或范围。
        return compile_relationship_definition(relationship.relationship_definition,
            source_entity=source_entity, target_entity=target_entity)
    mappings = await batch._mapping_definitions((_key(source_entity), _key(target_entity)))
    identities = {}
    for i, entity in entities.items():
        if i not in batch._identities:
            batch._identities[i] = batch.repository._bound_entity_identity_rule(entity)
        identities[entity.entity_key] = batch._identities[i]
    excluded_fields = await batch._scope_index()

    def excluded_dependencies(refs):
        dependencies = []
        for ref in refs:
            key = (ref.get('datasource_id'), str(ref.get('table_name') or ''), ref.get('field_name'))
            for item in excluded_fields.get(key, ()):
                if ref.get('schema_name') and ref['schema_name'] != item.schema_name:
                    continue
                dependencies.append({'code': 'scope_excluded', 'resource_key': item.resource_key,
                    'datasource_id': item.datasource_id, 'table_name': item.table_name, 'field_name': item.field_name})
        return dependencies

    def scope_pending(dependencies, binding):
        intent = (relationship.relationship_definition or {}).get('realization')
        return {'definition': relationship.relationship_definition or {}, 'relationship_mapping': binding,
            'status': {'deferred': 'deferred', 'semantic_only': 'not_required'}.get(intent, 'pending'),
            'relationship_rule': None, 'binding_digest': None, 'dependencies': dependencies}

    column_binding_index = await batch._column_binding_index()
    declaration_digest_input = None
    if not binding and not same_row and definition.get('realization') == 'materialize' and getattr(relationship, 'id', None):
        from services.object_relationship_binding import resolve_junction_relationship

        declaration = await batch._bridge_declaration(relationship.id)
        if declaration:
            data = declaration.declaration
            if ((definition.get('match') or {}).get('conditions') or
                    any(data.get(side + '_entity_id') != entity_id for side, entity_id in zip(('source', 'target'), ids))):
                return scope_pending([{'code': 'junction_declaration_stale'}], {})
            keys = {}
            for side, entity_id in zip(('source', 'target'), ids):
                keys[side] = []
                for part in data[side + '_keys']:
                    ref, attribute = part['endpoint'], part['object_attribute']
                    matches = [m for m in mappings
                               if _mapping_target(m) == (entities[entity_id].entity_key, attribute)
                               and all((m.get('source') or {}).get(k) == ref.get(k)
                                       for k in ('datasource_id', 'table_name', 'schema_name', 'table_ref', 'field_name'))]
                    if len(matches) != 1:
                        return scope_pending([{'code': 'mapping_required', 'side': side, 'attribute': attribute}], {})
                    keys[side].append((ref, attribute))
            facts = await batch._identity_reference_facts(
                [data['bridge']['datasource_id'], *(ref['datasource_id'] for side in keys for ref, _ in keys[side])])
            resolved, dependencies = resolve_junction_relationship(data['bridge'], source_keys=keys['source'],
                target_keys=keys['target'], identity_reference_facts=facts,
                source_conditions=data['source_conditions'], target_conditions=data['target_conditions'])
            if dependencies:
                return scope_pending(dependencies, {})
            declaration_digest_input = {'declaration': data, 'evidence': resolved['evidence']}
            try:
                binding = normalize_relationship_mapping(resolved['relationship_mapping'],
                    source_entity=source_entity, target_entity=target_entity)
            except ValueError:
                return scope_pending([{'code': 'junction_declaration_stale'}], {})
    junction_column_types = None
    if binding:
        dependencies = excluded_dependencies([
            {'datasource_id': binding['datasource_id'], 'table_name': binding.get('table_ref') or binding['table_name'],
             'schema_name': binding.get('schema_name'), 'field_name': condition['relationship_field']}
            for side in ('source', 'target') for condition in binding[side + '_conditions']
        ])
        if dependencies:
            if strict_mapping:
                raise ValueError('桥绑定引用了不参与建模的来源字段')
            return scope_pending(dependencies, binding)
        rows = await batch._table_schemas(binding)
        def unavailable(message):
            # 写入拒绝非法显式绑定；已保存绑定的来源删除/漂移不阻断语义读取与导出。
            if strict_mapping:
                raise ValueError(message)
            intent = (relationship.relationship_definition or {}).get('realization')
            return {'definition': relationship.relationship_definition or {}, 'relationship_mapping': binding,
                'status': {'deferred': 'deferred', 'semantic_only': 'not_required'}.get(intent, 'pending'),
                'relationship_rule': None, 'binding_digest': None,
                'dependencies': [{'code': 'source_schema_required', 'side': 'association_row', 'message': message}]}
        if len(rows) != 1:
            return unavailable('桥绑定数据源/表不在当前项目中或表引用不唯一')
        columns = rows[0].columns or []
        if isinstance(columns, dict):
            columns = columns.get('columns') or columns.get('fields') or []
        junction_column_types = {c.get('name') or c.get('field_name'): c.get('data_type') or c.get('type')
                                 for c in columns if isinstance(c, dict)}
        names = junction_column_types.keys()
        if any(c['relationship_field'] not in names for side in ('source', 'target') for c in binding[side + '_conditions']):
            return unavailable('桥绑定 relationship_field 不存在于来源表 Schema')
    identity_reference_facts = None
    identity_source_ids = {rule.get('datasource_id') or rule.get('data_source_id') for rule in identities.values()} - {None}
    if (not binding and definition.get('realization') == 'materialize'
            and any(is_generated_identity_attribute(attr) for i in entities for attr in batch._attrs[i])):
        identity_reference_facts = await batch._identity_reference_facts(identity_source_ids)
    from services.relation_context_capability import datasource_type_reads_relation_context

    identity_source_types = (await batch._source_types(identity_source_ids)
                             if identity_source_ids and not binding and definition.get('realization') == 'materialize'
                             else {})
    typed_direct = bool(identity_source_types) and identity_source_ids == identity_source_types.keys() and all(
        datasource_type_reads_relation_context(kind) for kind in identity_source_types.values()
    )
    result = compile_relationship_definition(relationship.relationship_definition, relationship_mapping=binding,
        source_entity=source_entity, target_entity=target_entity,
        mapping_definitions=mappings,
        identity_rules=identities, column_binding_index=column_binding_index,
        identity_reference_facts=identity_reference_facts, junction_column_types=junction_column_types,
         typed_direct=typed_direct)
    if declaration_digest_input and result.get('binding_digest'):
        import hashlib
        import json
        digest_input = {'binding_digest': result['binding_digest'], **declaration_digest_input}
        result['binding_digest'] = hashlib.sha256(json.dumps(
            digest_input, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    compiled_rule = result.get('relationship_rule') or {}
    if compiled_rule and (binding or compiled_rule.get('require_endpoint_presence')):
        import re

        rule = result['relationship_rule']
        schema_types = {}
        projections = rule.get('join_projections') or {}
        if projections:
            source_ids = {scope['datasource_id'] for scope in rule['table_sources'].values()}
            types_by_source = await batch._source_types(source_ids)
            for role, scope in rule['table_sources'].items():
                if not datasource_type_reads_relation_context(types_by_source.get(scope['datasource_id'])):
                    result['dependencies'].append({'code': 'join_projection_source_unsupported', 'side': role})
        for role, scope in rule['table_sources'].items():
            rows = await batch._table_schemas(scope)
            columns = rows[0].columns if len(rows) == 1 else []
            if isinstance(columns, dict):
                columns = columns.get('columns') or columns.get('fields') or []
            names = {c.get('name') or c.get('field_name') for c in columns if isinstance(c, dict)}
            for column in columns:
                if isinstance(column, dict):
                    schema_types[f"{role}.{column.get('name') or column.get('field_name')}"] = column.get('data_type') or column.get('type')
            text = ' '.join(str(rule.get(k) or '') for k in ('join_condition', 'from_id_expression', 'to_id_expression'))
            fields = re.findall(re.escape(role) + r'\.(\w+)', text)
            if len(rows) != 1 or any(field not in names for field in fields):
                result['dependencies'].append({'code': 'source_schema_required', 'side': role})
        from services.object_relationship_binding import comparable_scalar_type
        for left, right in re.findall(r'(\w+\.\w+)\s*=\s*(\w+\.\w+)', rule['join_condition']):
            if left in projections and right in projections:
                continue
            kinds = [comparable_scalar_type(schema_types.get(ref)) for ref in (left, right)]
            if any(not kind or any(token in kind for token in ('json', 'array', '[]', 'object')) for kind in kinds) or kinds[0] != kinds[1]:
                result['dependencies'].append({'code': 'join_type_unsupported', 'fields': [left, right], 'types': kinds})
        if result['dependencies']:
            result.update(status='unsupported' if any(d['code'].endswith('unsupported') for d in result['dependencies']) else 'pending', relationship_rule=None)
    if result.get('relationship_rule'):
        import re
        rule = result['relationship_rule']
        text = ' '.join(str(rule.get(key) or '') for key in ('join_condition', 'from_id_expression', 'to_id_expression'))
        refs = [{**scope, 'field_name': field} for role, scope in rule.get('table_sources', {}).items()
                for field in set(re.findall(re.escape(role) + r'\.(\w+)', text))]
        dependencies = excluded_dependencies(refs)
        if dependencies:
            return scope_pending(dependencies, binding)
        result['relationship_rule']['object_binding_digest'] = result['binding_digest']
    return result


def relationship_binding_next_actions(result):
    """Materialize 关系未就绪时，给 AI 可执行的意图/依据选择。

    数据源是否存在不是选择 materialize 的依据；用户说“先建本体/暂不接数据源”
    时应选择 semantic_only 或 deferred，而不是继续改业务映射或身份规则。
    """
    definition = result.get("definition") or {}
    if str(definition.get("realization") or "").strip().lower() != "materialize":
        return []
    codes = {str(item.get("code") or "") for item in result.get("dependencies") or []}
    actions = [
        {
            "code": "set_realization_semantic_only",
            "label": "只建本体语义",
            "description": "保留对象关系语义，不生成关系数据、不进入同步；不要求来源关系事实。",
            "realization": "semantic_only",
        },
        {
            "code": "set_realization_deferred",
            "label": "先保留关系，稍后绑定",
            "description": "保留对象关系语义，数据源/来源依据以后再补；暂不生成关系数据。",
            "realization": "deferred",
        },
    ]
    if codes & {
        "identity_reference_evidence_required",
        "identity_reference_evidence_conflict",
        "identity_reference_invalid_keys",
        "identity_reference_components_required",
        "identity_reference_source_unsupported",
        "mapping_required",
        "mapping_ambiguous",
        "mapping_source_required",
        "mapping_identity_source_unsupported",
        "mapping_transform_unsupported",
        "match_required",
    }:
        actions.append({
            "code": "confirm_source_relationship",
            "label": "确认来源关系依据",
            "description": "确认连接字段到目标对象标识的来源关系事实，再重新编译；不要通过修改业务映射或身份规则绕过。",
        })
    return actions


def relationship_binding_feedback(result):
    status = result.get("status")
    if status not in {"pending", "unsupported"}:
        return None
    definition = result.get("definition") or {}
    realization = str(definition.get("realization") or "").strip().lower()
    labels = {
        "identity_required": "请配置对象唯一标识及其来源表",
        "mapping_required": "请补齐连接属性的字段映射",
        "mapping_ambiguous": "请明确连接属性使用哪条字段映射",
        "mapping_identity_source_unsupported": "连接属性的取值来源与对象主表不一致",
        "mapping_transform_unsupported": "连接属性使用了当前关系无法执行的转换",
        "identity_reference_evidence_required": "缺少连接字段指向对象唯一标识的来源依据",
        "identity_reference_evidence_conflict": "连接字段存在相互冲突的来源引用",
        "identity_reference_invalid_keys": "连接字段与对象标识没有完整的一一对应",
        "identity_reference_components_required": "请核对连接字段是否覆盖对象标识的全部分量",
        "identity_reference_source_unsupported": "连接字段无法唯一追溯到对象主表上的来源列",
        "identity_reference_direction_required": "请核对这条关系中哪一端引用另一端对象的标识",
        "source_schema_required": "请核对来源表和连接字段",
        "join_type_unsupported": "连接字段的类型不兼容",
        "join_projection_source_unsupported": "当前来源无法按已配置的字段规则验证和生成关系数据",
        "join_projection_conflict": "同一连接字段存在不一致的比较规则",
        "junction_key_group_required": "缺少关联表与对象之间的完整键对应依据",
        "junction_key_group_conflict": "关联表存在相互冲突的键对应依据",
        "scope_excluded": "连接字段已被排除出建模范围",
        "match_required": "请补齐关系连接条件",
        "same_row_physical_source_unsupported": "同一行关系的两端对象必须使用同一张物理来源表的身份规则",
    }
    dependencies = result.get("dependencies") or []
    messages = []
    for dependency in dependencies:
        side = {"source": "起点", "target": "终点", "association_row": "关联表"}.get(dependency.get("side"), "")
        attribute = dependency.get("attribute")
        location = " ".join(part for part in (side, str(attribute or "")) if part)
        detail = dependency.get("message") or labels.get(dependency.get("code")) or "请核对连接属性的数据来源和取值方式"
        messages.append(f"{location}：{detail}" if location else detail)
    next_actions = relationship_binding_next_actions(result)
    prefix = (
        "关系声明为“按数据生成”（materialize），当前绑定未就绪。"
        if realization == "materialize"
        else "数据绑定待补。"
    )
    guidance = (
        " 可以保留当前定义并发布本体。补齐上述绑定后，平台将自动检查来源样本。"
        if realization == "materialize"
        else ""
    )
    return {
        "status": status,
        "realization": realization or None,
        "dependencies": dependencies,
        "message": prefix + "；".join(dict.fromkeys(messages)) + guidance,
        "requires_user_choice": False,
        "publish_impact": {
            "ontology_publish": "advisory",
            "data_sync": "blocked",
        } if realization == "materialize" else {},
        "next_actions": next_actions,
    }


async def refresh_project_identity_references(db, *, project_id):
    """来源事实改变后，在同一事务内刷新引用系统标识的关系。"""
    from services.ontology_repository import OntologyRepository

    rows = (await db.execute(select(OntologyRelationship).where(
        OntologyRelationship.project_id == project_id,
        OntologyRelationship.relationship_definition['realization'].as_string() == 'materialize',
    ))).scalars().all()
    if not rows:
        return
    ids = {row.source_entity_id for row in rows} | {row.target_entity_id for row in rows}
    attrs = (await db.execute(select(OntologyAttribute).where(
        OntologyAttribute.entity_id.in_(ids),
    ))).scalars().all()
    generated = {(attr.entity_id, attr.attr_key) for attr in attrs if is_generated_identity_attribute(attr)}
    declaration_ids = set((await db.execute(select(RelationshipBridgeDeclaration.relationship_id).where(
        RelationshipBridgeDeclaration.project_id == project_id))).scalars().all())
    repository = OntologyRepository(db)
    selected = defaultdict(list)
    for row in rows:
        conditions = (row.relationship_definition.get('match') or {}).get('conditions') or []
        if row.id in declaration_ids or any((row.source_entity_id, condition.get('source_attribute')) in generated
                   or (row.target_entity_id, condition.get('target_attribute')) in generated
                   for condition in conditions):
            selected[row.ontology_id].append(row)
    for ontology_id, relations in selected.items():
        batch = RelationshipCompilationBatch(db, project_id=project_id, ontology_id=ontology_id, repository=repository)
        await batch.prepare(relations)
        for relation in relations:
            result = await batch.compile(relation)
            await _refresh_and_schedule(db, relation, result)
    await db.flush()


def apply_relationship_compilation(relation, result, *, invalidate_evidence=False):
    rule = result.get('relationship_rule') or {}
    current_rule = relation.relationship_rule or {}
    if rule == current_rule and not invalidate_evidence:
        return
    relation.relationship_rule = rule
    relation.materialization_status = 'not_required' if result['status'] == 'not_required' else 'pending'
    relation.source_scope_hash = None
    relation.schema_fingerprint = None
    relation.evidence_refs = [
        item for item in (relation.evidence_refs or [])
        if not (isinstance(item, dict) and item.get('evidence_type') == 'relationship_source_validation')
    ]


async def _refresh_and_schedule(db, relation, result, *, invalidate_evidence=False):
    changed = invalidate_evidence or (relation.relationship_rule or {}) != (result.get('relationship_rule') or {})
    apply_relationship_compilation(relation, result, invalidate_evidence=invalidate_evidence)
    if changed and result['status'] == 'ready' and relation.materialization_mode == 'source_backed':
        from services.relationship_validation_jobs import enqueue_saved_relationship_validation

        await db.flush()
        await enqueue_saved_relationship_validation(db, relation)


async def refresh_object_relationship_bindings(db, *, project_id, ontology_id, repository,
                                               invalidate_evidence=False, feedback_entity_ids=(), affected_entity_ids=None):
    """映射变更后只刷新对象关系执行产物，保留业务定义和用户意图。"""
    query = select(OntologyRelationship).where(
        OntologyRelationship.project_id == project_id, OntologyRelationship.ontology_id == ontology_id,
    )
    if affected_entity_ids is not None:
        ids = set(affected_entity_ids)
        if not ids:
            return {}
        query = query.where(OntologyRelationship.source_entity_id.in_(ids)
                            | OntologyRelationship.target_entity_id.in_(ids))
    rows = (await db.execute(query.order_by(OntologyRelationship.id).with_for_update())).scalars().all()
    feedback = {}
    batch = RelationshipCompilationBatch(db, project_id=project_id, ontology_id=ontology_id, repository=repository)
    await batch.prepare(rows)
    for relation in rows:
        if not relation.relationship_definition:
            continue
        result = await batch.compile(relation)
        if relation.source_entity_id in feedback_entity_ids or relation.target_entity_id in feedback_entity_ids:
            binding = relationship_binding_feedback(result)
            if binding:
                feedback[relation.relationship_key] = binding
        await _refresh_and_schedule(db, relation, result, invalidate_evidence=invalidate_evidence)
    await db.flush()
    return feedback
