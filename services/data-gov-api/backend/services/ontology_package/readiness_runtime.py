"""重建完成时刷新目标实例来源资格，不沿用导入时不可变提示。"""
from sqlalchemy import func, select
from app.models import DataSource, OntologyImportRun
from services.datasource_types import API_SOURCE_TYPES
from app.models.api_source_sync import ApiSourceResourceBinding


async def source_rows_omitted_from_import(db, *, project_id: int, datasource_id: int) -> bool:
    """Use the latest import that created the target source, scoped to its project."""
    result = OntologyImportRun.result
    refs = func.jsonb_each_text(result["datasource_refs"]).table_valued("key", "value")
    record = (await db.execute(
        select(refs.c.key, result["datasource_readiness"], result["package"]["options"]["include_rows"])
        .select_from(OntologyImportRun)
        .join(refs, refs.c.value == str(datasource_id))
        .where(OntologyImportRun.project_id == project_id)
        .order_by(OntologyImportRun.created_at.desc(), OntologyImportRun.id.desc())
        .limit(1)
    )).one_or_none()
    if record is None:
        return False
    ref, sources, include_rows = record
    for source in sources or []:
        if source.get("datasource_ref") == ref:
            return source.get("data_mode") == "schema_only"
    # Earlier import receipts predate per-source readiness.
    return include_rows is False


async def refresh_run_readiness(db, run):
    result=dict(run.result or {})
    sources=[dict(item) for item in result.get('datasource_readiness') or []]
    ids={str(key):int(value) for key,value in (result.get('datasource_refs') or {}).items()}
    for source in sources:
        dsid=ids.get(str(source.get('datasource_ref')))
        ds=await db.get(DataSource,dsid) if dsid else None
        if ds is None or int(ds.project_id)!=int(run.project_id):
            source['readiness']='needs_rebind';continue
        status=str(source.get('readiness') or '')
        if status in {'needs_resource_validation','needs_resource_binding','needs_credentials'} and str(source.get('type')) in API_SOURCE_TYPES:
            bindings=(await db.execute(select(ApiSourceResourceBinding).where(ApiSourceResourceBinding.project_id==run.project_id,ApiSourceResourceBinding.datasource_id==dsid))).scalars().all()
            ready=bool(bindings) and all(b.status=='ready' and b.schema_fingerprint for b in bindings)
            if ready:
                source['readiness']='ready';source['needs_refill']=False
        elif status in {'needs_connection_validation','needs_credentials'}:
            # 以正常连接验证入口记录的状态为准，不以凭据字段“有值”冒充连通。
            if str(ds.status or '').lower() in {'connected','active','ready'}:
                source['readiness']='ready';source['needs_refill']=False
        elif status=='pending_rebuild':
            source['readiness']='ready'
    result['datasource_readiness']=sources
    unresolved_refs={str(item.get('datasource_ref')) for item in sources if item.get('needs_refill')}
    result['needs_refill']=[item for item in result.get('needs_refill') or [] if str(item.get('datasource_ref')) in unresolved_refs]
    run.result=result
    return sources
