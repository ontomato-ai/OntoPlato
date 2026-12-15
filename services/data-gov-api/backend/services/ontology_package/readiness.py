"""迁移产物资格只读投影；不返回连接配置或凭据。"""
from __future__ import annotations
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES, API_SOURCE_TYPES, DATABASE_SOURCE_TYPES

SECTION_DEPENDENCIES = {
    'datasources.schemas': ['datasources.definitions'],
    'datasources.assets': ['datasources.definitions'],
    'datasources.files': ['datasources.definitions'],
    'datasources.rows': ['datasources.definitions', 'datasources.schemas'],
    'datasources.api_resources': ['datasources.definitions'],
    'mappings.field': ['ontology.model'],
    'mappings.bundles': ['mappings.field'],
    'business.question_validations': ['business.questions'],
}


def validate_section_selection(selected, available):
    active=(set(available) if selected is None else set(selected))|{'ontology.meta','ontology.model'}
    for key in sorted(active & set(available)):
        missing=[dep for dep in SECTION_DEPENDENCIES.get(key,[]) if dep not in available or dep not in active]
        if missing:
            raise ValueError(f'导入分区 {key} 依赖：'+ '、'.join(missing))


def source_readiness(definitions, *, row_section=None, files_section=None, api_resources=None, needs_refill=None):
    rows=row_section if isinstance(row_section,dict) else {}
    completeness=(rows.get('completeness') or {}).get('sources') or []
    by_ref={str(x.get('datasource_ref')):x for x in completeness if isinstance(x,dict)}
    legacy_counts=rows.get('counts') or {}
    file_refs={str(x.get('datasource_ref')) for x in (files_section or {}).get('files',[]) if isinstance(x,dict)}
    api_refs={str(x.get('datasource_ref')) for x in api_resources or [] if isinstance(x,dict)}
    refill={str(x.get('datasource_ref')) for x in needs_refill or [] if isinstance(x,dict)}
    result=[]
    for definition in definitions or []:
        ref=str(definition.get('datasource_ref') or '')
        kind=str(definition.get('type') or '').lower()
        proof=by_ref.get(ref)
        warnings=[]
        if kind in LOCAL_STRUCTURED_SOURCE_TYPES:
            has_rows=(proof is not None and proof.get('complete') is True and int(proof.get('exported') or 0)>=0)
            if proof is None and int(legacy_counts.get(ref) or 0)>0:
                has_rows=True;warnings.append('旧包未提供逐表完整性证明，须核对预期行数')
            mode='full_snapshot' if has_rows else 'original_only' if ref in file_refs else 'schema_only'
            status='pending_rebuild' if has_rows else 'needs_parse' if ref in file_refs else 'needs_data'
        elif kind in API_SOURCE_TYPES:
            mode='online_reference';status='needs_credentials' if ref in refill else 'needs_resource_validation' if ref in api_refs else 'needs_resource_binding'
        elif kind in DATABASE_SOURCE_TYPES:
            mode='online_reference';status='needs_credentials' if ref in refill else 'needs_connection_validation'
        else:
            mode='schema_only';status='capability_unverified'
        result.append({'datasource_ref':ref,'name':str(definition.get('name') or ref),'type':kind,
                       'data_mode':mode,'completeness':proof or {'complete':None},
                       'readiness':status,'needs_refill':ref in refill,'warnings':warnings})
    return result
