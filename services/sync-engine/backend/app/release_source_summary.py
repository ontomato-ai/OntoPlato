"""同步记录的冻结来源读模型：只从本批次scope/计划投影，不猜当前绑定。"""
from __future__ import annotations
from typing import Any

from .config import settings

try:
    import psycopg
    from psycopg.rows import dict_row
except Exception:  # pragma: no cover - psycopg 是运行时依赖
    psycopg = None
    dict_row = None


def release_source_tables(scope: dict[str, Any] | None, plan: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    scope = scope if isinstance(scope, dict) else {}
    plan = plan if isinstance(plan, dict) else {}
    sync = scope.get('api_source_sync') if isinstance(scope.get('api_source_sync'), dict) else {}
    resources = {str(r.get('resource_id') or ''):r for r in sync.get('resources') or [] if isinstance(r,dict)}
    scans = plan.get('sources') or []
    rows=[];seen=set()
    for scan in scans:
        if not isinstance(scan,dict):continue
        ref=scan.get('source_ref') if isinstance(scan.get('source_ref'),dict) else {}
        table=str(scan.get('table_name') or ref.get('resource_id') or '').strip()
        if not table:continue
        ds=scan.get('datasource_id') or ref.get('datasource_id')
        key=(str(ds or ''),str(scan.get('scan_id') or ''),table)
        if key in seen:continue
        seen.add(key)
        resource=resources.get(str(ref.get('resource_id') or table),{})
        rows.append({'datasource_id':ds,'datasource_name':str(scan.get('datasource_name') or ref.get('datasource_name') or resource.get('datasource_name') or ''),
                     'table_name':table,'table_label':str(scan.get('table_label') or scan.get('table_comment') or resource.get('table_label') or resource.get('resource_name') or ''),
                     'resource_binding_id':ref.get('resource_binding_id') or resource.get('binding_id'),
                     'scan_id':scan.get('scan_id'),'storage':scan.get('storage')})
    if not rows:
        fallback=list(resources.values()) or [{'resource_id':rid} for rid in sync.get('resource_ids') or ([sync.get('resource_id')] if sync.get('resource_id') else [])]
        for r in fallback:
            rows.append({'datasource_id':r.get('datasource_id'),'datasource_name':str(r.get('datasource_name') or ''),
                         'table_name':str(r.get('resource_id') or ''),'table_label':str(r.get('table_label') or r.get('resource_name') or ''),
                         'resource_binding_id':r.get('binding_id') or sync.get('resource_binding_id')})
    return rows


def enrich_historical_source_labels(connection, batches, project_id):
    """旧计划缺名称时只补同ID目录标签，并明确标签来源；读取范围始终是冻结ID。

    ``connection`` 是同步元数据库连接，不能用来查治理库的 ``data_sources``；
    名称目录必须走 ``DATA_SYNC_SOURCE_DATABASE_URL``（融合环境下即治理库）。
    """
    ids = sorted({int(row['datasource_id']) for batch in batches for row in batch.get('source_tables') or [] if row.get('datasource_id')})
    if not ids or psycopg is None:
        return
    source_url = str(settings.DATA_SYNC_SOURCE_DATABASE_URL or '').strip()
    if not source_url:
        return
    try:
        with psycopg.connect(source_url, row_factory=dict_row) as source:
            records = source.execute('''select d.id,d.name as datasource_name,t.table_name,t.table_ref,t.table_comment
                from public.data_sources d left join public.table_schemas t on t.data_source_id=d.id
                where d.project_id=%s and d.id=any(%s::int[])''', (int(project_id), ids)).fetchall()
    except Exception:
        # 目录不可达只影响显示名称，不能阻断同步详情读取。
        return
    labels = {}
    for record in records:
        for table in (record['table_name'], record['table_ref']):
            if table:
                labels[(int(record['id']), str(table))] = record
    for batch in batches:
        for row in batch.get('source_tables') or []:
            match = labels.get((int(row.get('datasource_id') or 0), str(row.get('table_name') or '')))
            if not match:
                continue
            if not row.get('datasource_name'):
                row['datasource_name'] = match['datasource_name']
                row['display_label_origin'] = 'current_catalog_same_source_id'
            if not row.get('table_label'):
                row['table_label'] = match['table_comment'] or ''
                row['display_label_origin'] = 'current_catalog_same_source_id'
