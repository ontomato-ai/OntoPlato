"""字段映射写入的定位回执与审计投影。"""
from collections.abc import Mapping


def mapping_write_issues(issues, definitions):
    by_key = {item.get('id'): item for item in definitions if item.get('id')}
    result = []
    for issue in issues:
        row = dict(issue)
        index = row.get('index')
        definition = by_key.get(row.get('mapping_definition_id'))
        if type(index) is int and 0 <= index < len(definitions):
            definition = definitions[index]
        definition = definition or {}
        source = definition.get('source') or {}
        target = definition.get('target') or {}
        for key, value in {
            'datasource_id': source.get('datasource_id'), 'table_name': source.get('table_name'),
            'field_name': source.get('field_name'), 'target_class': target.get('entity_key') or target.get('class_name'),
            'target_attribute': target.get('attribute_name'),
        }.items():
            if value and not row.get(key):
                row[key] = value
        action_by_code = {
            'invalid_target_class': '重新选择当前本体中已保存的目标对象，再选择其属性。',
            'invalid_target_attribute': '重新选择目标对象中已保存的属性后提交。',
            'mapping_source_scan_mismatch': '核对对象身份主表。跨表取值时配置按键查找或合成数据集。',
            'mapping_source_scan_ambiguous': '明确选择数据源及物理表后重新提交。',
            'source_type_evidence_missing': '对该数据源重新执行结构识别后提交。',
        }
        row['recommended_action'] = (
            row.get('recommended_action') or row.get('recommendation')
            or action_by_code.get(row.get('code')) or '按问题描述核对当前映射配置后重新提交。'
        )
        result.append(row)
    return result


def mapping_rejection_detail(exc):
    return {'code': 'invalid_field_mapping_contract', 'message': str(exc),
            'outcome': 'not_applied', 'issues': exc.issues}


async def audit_mapping_rejection(db, *, actor_id, project_id, ontology_id, issues):
    from app.models import AuditLog

    # 审计保留定位及错误码，避免保存请求数据或样本值。
    fields = ('code', 'path', 'index', 'mapping_definition_id', 'datasource_id',
              'table_name', 'field_name', 'target_class', 'target_attribute')
    locations = [{key: issue[key] for key in fields if key in issue}
                 for issue in issues[:50] if isinstance(issue, Mapping)]
    db.add(AuditLog(user_id=actor_id, action='field_mapping.write_rejected', module='ontology',
                    resource_type='ontology', resource_id=ontology_id,
                    new_value={'project_id': project_id, 'issue_count': len(issues), 'issues': locations}))
    await db.commit()
