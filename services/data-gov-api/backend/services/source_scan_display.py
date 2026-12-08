"""在计划冻结前补齐来源展示信息，不改变扫描身份或范围。"""
from sqlalchemy import select
from app.models import DataSource, TableSchema


async def enrich_source_scan_display(db, project_id, scans):
    ids={int(s['datasource_id']) for s in scans or [] if isinstance(s,dict) and s.get('datasource_id')}
    if not ids:return scans
    sources=(await db.execute(select(DataSource).where(DataSource.project_id==project_id,DataSource.id.in_(ids)))).scalars().all()
    names={int(s.id):str(s.name or '') for s in sources}
    tables=(await db.execute(select(TableSchema).where(TableSchema.data_source_id.in_(set(names))))).scalars().all()
    labels={}
    for t in tables:
        for name in {str(t.table_name or ''),str(t.table_ref or '')}:
            if name:labels[(int(t.data_source_id),name)]=str(t.table_comment or '')
    return [{**s,'datasource_name':names.get(int(s.get('datasource_id') or 0),''),
             'table_label':labels.get((int(s.get('datasource_id') or 0),str(s.get('table_ref') or s.get('table_name') or '')),'')}
            if isinstance(s,dict) else s for s in scans or []]
