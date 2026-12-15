"""认证可用于自动身份绑定的项目来源事实。"""
from sqlalchemy import select

from app.models import DataSource, TableSchema
from app.models.relationship_candidate_review import RelationshipCandidateReview
from app.models.source_relationship_fact import SourceRelationshipFact


def _endpoint(row, field):
    return {'datasource_id': row.data_source_id, 'table_name': row.table_name,
            'schema_name': row.schema_name, 'table_ref': row.table_ref, 'field_name': field}


async def load_identity_reference_facts(db, *, project_id, datasource_ids):
    ids = {value for value in datasource_ids if type(value) is int and value > 0}
    if not ids:
        return []
    schema_rows = (await db.execute(select(TableSchema, DataSource.type).join(
        DataSource, DataSource.id == TableSchema.data_source_id).where(
        DataSource.project_id == project_id, DataSource.id.in_(ids)))).all()
    by_alias = {}
    for row, _ in schema_rows:
        for alias in {row.table_name, row.table_ref} - {None, ''}:
            by_alias.setdefault((row.data_source_id, alias), []).append(row)

    def resolve(ds, table, field):
        rows = by_alias.get((ds, table), [])
        if len(rows) != 1 or not field:
            return None
        row = rows[0]
        columns = row.columns or []
        if isinstance(columns, dict):
            columns = columns.get('columns') or columns.get('fields') or []
        if not any(isinstance(col, dict) and (col.get('name') or col.get('field_name')) == field for col in columns):
            return None
        return _endpoint(row, field)

    facts = []
    for row, source_type in schema_rows:
        # 只接收由连接器返回、带 PostgreSQL 实际列序和约束宽度的原生 FK。
        if source_type != 'postgresql':
            continue
        groups = {}
        for item in row.foreign_keys or []:
            if not isinstance(item, dict) or not item.get('constraint_name'):
                continue
            groups.setdefault(item['constraint_name'], []).append(item)
        for constraint, items in groups.items():
            if any(type(item.get('constraint_position')) is not int or
                   item.get('constraint_size') != len(items) for item in items):
                continue
            if {item['constraint_position'] for item in items} != set(range(1, len(items) + 1)):
                continue
            group = f'fk:{row.data_source_id}:{row.table_ref or row.table_name}:{constraint}'
            components = []
            for item in items:
                source = resolve(row.data_source_id, row.table_ref or row.table_name, item.get('column'))
                target = resolve(row.data_source_id, item.get('referenced_table_ref'), item.get('referenced_column'))
                if not source or not target:
                    break
                components.append({'source': source, 'target': target, 'group': group,
                                   'reference': f"{group}:{item['constraint_position']}", 'authority': 'native_foreign_key'})
            if len(components) == len(items):
                facts.extend(components)

    records = (await db.execute(select(SourceRelationshipFact).where(
        SourceRelationshipFact.project_id == project_id,
        SourceRelationshipFact.source_datasource_id.in_(ids),
        SourceRelationshipFact.status == 'verified'))).scalars().all()
    review_ids = {record.origin_metadata.get('review_id') for record in records
                  if isinstance(record.origin_metadata, dict) and type(record.origin_metadata.get('review_id')) is int}
    reviews = {}
    if review_ids:
        rows = (await db.execute(select(RelationshipCandidateReview).where(
            RelationshipCandidateReview.project_id == project_id,
            RelationshipCandidateReview.id.in_(review_ids), RelationshipCandidateReview.status == 'confirmed',
            RelationshipCandidateReview.superseded.is_(False), RelationshipCandidateReview.resolved_by.is_not(None),
        ))).scalars().all()
        reviews = {row.id: row for row in rows}
    fields = ('source_datasource_id', 'source_table_name', 'source_field_name',
              'target_datasource_id', 'target_table_name', 'target_field_name')
    for record in records:
        metadata = record.origin_metadata or {}
        if not isinstance(metadata, dict) or metadata.get('origin') != 'manual_confirmation':
            continue
        review_id = metadata.get('review_id')
        if type(review_id) is not int:
            continue
        review = reviews.get(review_id)
        if (review is None or (review.origin_metadata or {}).get('confirmed_in_review_ui') is not True
                or any(getattr(record, key) != getattr(review, key) for key in fields)):
            continue
        source = resolve(record.source_datasource_id, record.source_table_name, record.source_field_name)
        target = resolve(record.target_datasource_id, record.target_table_name, record.target_field_name)
        if source and target:
            facts.append({'source': source, 'target': target, 'authority': 'confirmed_source_relation',
                          'reference': f'fact:{record.id}:review:{review.id}'})
        elif source and record.target_datasource_id not in ids:
            # 保留项目内已确认的其它目标，冲突必须阻断当前绑定。
            facts.append({'source': source, 'target': {'datasource_id': record.target_datasource_id,
                          'table_name': record.target_table_name, 'field_name': record.target_field_name},
                          'authority': 'confirmed_source_relation', 'reference': f'fact:{record.id}:review:{review.id}'})
    return facts
