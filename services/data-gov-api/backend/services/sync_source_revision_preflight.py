"""Detect unreadable managed-table revisions before creating an execution plan."""
from collections.abc import Mapping

from sqlalchemy import JSON, func, literal_column, or_, select, tuple_
from sqlalchemy.orm import load_only

from app.models import DataSource, DatasourceRow, SourceDataChangeBatch
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.mapping_source_coherence import _SourceScans
from services.relationship_source_roles import relationship_table_sources


def _table_issues(scans, row_counts, batches):
    issues = []
    for scan in scans:
        source = int(scan['datasource_id'])
        table = scan['table_name']
        missing, newest = row_counts.get((source, table), (0, None))
        expected = scan.get('data_revision_id')
        code = None
        if missing:
            code = 'source_data_revision_missing'
            detail = f'{missing} 条活动行缺少来源修订号，请先核对并修复来源基线。'
        elif newest is not None and (expected is None or newest > int(expected)):
            code = 'source_data_revision_changed'
            detail = '有效行的修订晚于本次读取的来源版本，请重新检查同步范围。'
        else:
            for batch in batches.get(source, []):
                # The active-row view reflects deletes immediately, even when
                # every remaining row predates the scan's revision bound.
                tables = (batch.summary or {}).get('tables') or []
                affected = {item if isinstance(item, str) else item.get('table_name')
                            for item in tables if isinstance(item, (str, dict))}
                if not affected or table in affected:
                    code = 'source_data_approval_required'
                    detail = '该表的已保存变更尚未获准同步，请处理变更批次后重新检查。'
                    break
        if code:
            issues.append({'datasource_id': source, 'table_name': table, 'code': code,
                           'message': f'来源 {source}.{table}：{detail}'})
    return issues


def project_unavailable_dependencies(ontology, mapping, scans, issues):
    classes = [item for item in ontology.get('classes') or [] if isinstance(item, dict)]
    catalog = _SourceScans(scans, classes)
    by_table = {(item['datasource_id'], item['table_name']): item for item in issues}
    unavailable = {scan_id: by_table[(int(scan['datasource_id']), scan['table_name'])]
                   for scan_id, scan in catalog.scans.items()
                   if (int(scan['datasource_id']), scan['table_name']) in by_table}

    def issue_for(candidates):
        return next((unavailable[key] for key in sorted(candidates) if key in unavailable), None)

    def lookup_issue(steps):
        from services.mapping_lookup import table_lookup_source

        for step in steps or []:
            if not isinstance(step, Mapping) or step.get('type') != 'lookup_map':
                continue
            source = table_lookup_source(step.get('params') or {})
            if source:
                issue = issue_for(catalog.candidates(source.table, {'datasource_id': source.datasource_id}))
                if issue:
                    return issue
        return None

    skips = []
    for item in classes:
        identity = item.get('identity_rule') or {}
        table = identity.get('primary_source_table')
        candidates = set(catalog.identity_candidates(table, identity, item.get('source_refs'))) if table else set()
        for source in identity.get('source_key_mappings') or []:
            if isinstance(source, dict) and source.get('table_name'):
                candidates.update(catalog.candidates(source['table_name'], source))
        issue = issue_for(candidates)
        name = item.get('class_name') or item.get('entity_key')
        if issue and name:
            skips.append({**issue, 'level': 'class', 'class_name': name})

    for relation in ontology.get('relationships') or ontology.get('relations') or []:
        rule = relation.get('relationship_rule') or {}
        sources = relationship_table_sources(rule)
        driver = rule.get('materialization_driver') or {}
        if driver.get('table'):
            sources.setdefault(driver['table'], {**driver, 'table_name': driver['table']})
        issue = next((found for alias, ref in sources.items()
                      if (found := issue_for(catalog.candidates(ref.get('table_name') or alias, ref)))), None)
        if not issue:
            for projection in (rule.get('join_projections') or {}).values():
                if isinstance(projection, dict) and (issue := lookup_issue(projection.get('execution_plan'))):
                    break
        key = relation.get('relationship_key') or relation.get('edge_name')
        if issue and key:
            skips.append({**issue, 'level': 'relationship', 'relationship_key': key})

    for rule in mapping.get('rules') or []:
        ir = rule.get('mapping_ir') or {}
        issue = next((found for ref in ir.get('source_refs') or [] if isinstance(ref, dict)
                      and (found := issue_for(catalog.candidates(ref.get('table_name') or '', ref)))), None)
        issue = issue or lookup_issue(ir.get('execution_plan'))
        target = ir.get('target_ref') or {}
        name = target.get('entity_key') or target.get('class_name')
        field = target.get('field_name') or target.get('attribute_key')
        if issue and name and field and not any(skip.get('class_name') == name and skip['level'] == 'class' for skip in skips):
            skips.append({**issue, 'level': 'attribute', 'class_name': name, 'field_name': field,
                          'mapping_definition_id': rule.get('mapping_definition_id') or rule.get('id')})
    return skips


async def apply_managed_revision_preflight(db, *, project_id, ontology, mapping, scans, quality_policy,
                                          target_window=None, source_revisions=None):
    managed = [scan for scan in scans if isinstance(scan, dict) and scan.get('datasource_id')
               and scan.get('table_name') and scan.get('storage') in {'postgresql_view', 'postgresql_view_v1', 'postgresql_view_v2'}]
    if not managed:
        return
    coordinates = {(int(scan['datasource_id']), scan['table_name']) for scan in managed}
    rows = (await db.execute(
        select(DatasourceRow.datasource_id, DatasourceRow.table_name,
               func.count().filter(DatasourceRow.data_revision_id.is_(None),
                                   DatasourceRow.row_state.is_distinct_from('deleted')),
               func.max(DatasourceRow.data_revision_id))
        .join(DataSource, DataSource.id == DatasourceRow.datasource_id)
        .where(DataSource.project_id == project_id, DataSource.type.in_(LOCAL_STRUCTURED_SOURCE_TYPES),
               tuple_(DatasourceRow.datasource_id, DatasourceRow.table_name).in_(sorted(coordinates)))
        .group_by(DatasourceRow.datasource_id, DatasourceRow.table_name)
    )).all()
    row_counts = {(source, table): (missing, latest) for source, table, missing, latest in rows}
    from app.services.project_policy_service import get_project_policy
    from services.file_source_sync_approval import FILE_EDIT_ORIGINS, is_workbook_managed_source, uses_saved_file_revision
    from services.sync_excel_delete_preview import append_excel_delete_warnings, target_delete_evidence

    source_ids = {source for source, _ in coordinates}
    sources = {source.id: source for source in (await db.scalars(select(DataSource).where(
        DataSource.project_id == project_id, DataSource.id.in_(source_ids),
    ))).all()}
    workbook_ids = {source_id for source_id, source in sources.items() if is_workbook_managed_source(source)}
    project_policy = await get_project_policy(db, project_id) if workbook_ids else {}
    batch_model = SourceDataChangeBatch
    target_windows = ((target_window or {}).get('targets') or {}).values() if 'targets' in (target_window or {}) else [target_window or {}]
    relevant_query = select(batch_model).where(
        batch_model.project_id == project_id,
        batch_model.datasource_id.in_(source_ids),
        batch_model.revision_after_id.is_not(None),
        or_(batch_model.approval_status.is_(None), batch_model.approval_status != 'approved',
            batch_model.datasource_id.in_(workbook_ids) & batch_model.origin.in_(FILE_EDIT_ORIGINS) if not target_window else False),
    )
    if target_window:
        relevant_query = relevant_query.options(load_only(batch_model.datasource_id, batch_model.origin,
            batch_model.status, batch_model.approval_status, batch_model.summary))
    relevant_batches = (await db.scalars(relevant_query)).all()
    batches, delete_history = {}, {}
    for batch in relevant_batches:
        saved_file = uses_saved_file_revision(sources.get(batch.datasource_id), batch.origin, project_policy)
        if saved_file and batch.approval_status != 'rejected' and batch.status in {'committed', 'rolled_back'}:
            delete_history.setdefault(batch.datasource_id, []).append(batch)
            continue
        if batch.approval_status != 'approved' and batch.status != 'rolled_back':
            batches.setdefault(batch.datasource_id, []).append(batch)
    if target_window:
        from services.sync_scope_coverage import scoped_anchor
        history = {}
        bindings = {int(ds): binding for ds, binding in (source_revisions or {}).items()
                    if binding.get('before') and binding.get('data_revision_ids') and int(ds) in source_ids}
        windows = {ds: (binding['before'], binding['data_revision_id']) for ds, binding in bindings.items()}
        for window in target_windows:
            for scan in managed:
                anchor = scoped_anchor(scan, (window.get('scans') or {}).get(scan.get('scan_id')), ontology, window)
                starts = [v for v in (anchor.get('outputs') or {}).values() if v]
                start, end = anchor.get('revision') or min(starts, default=None), scan.get('data_revision_id')
                if start and end and start < end:
                    ds = scan['datasource_id']
                    low, high = windows.get(ds, (start, end))
                    windows[ds] = min(low, start), max(high, end)
        conditions = [(batch_model.datasource_id == ds) & batch_model.revision_after_id.between(lo+1, hi)
                      for ds, (lo, hi) in windows.items()]
        # A rollback payload can contain wide before/after images. Net deletion needs only keys and operations.
        window_batches = []
        if conditions:
            events = batch_model.rollback_payload
            if db.get_bind().dialect.name == 'postgresql':
                events = literal_column("""(select json_build_object('events', json_agg(json_build_object(
                    'row_key', e.value->'row_key', 'event_type', e.value->'event_type') order by e.ord))
                    from json_array_elements(case when json_typeof(rollback_payload::json->'events')='array'
                        then rollback_payload::json->'events' else '[]'::json end) with ordinality as e(value,ord))""",
                    type_=JSON).label('rollback_payload')
            window_batches = (await db.execute(select(batch_model.datasource_id, batch_model.origin,
                batch_model.approval_status, batch_model.status, batch_model.revision_before_id,
                batch_model.revision_after_id, batch_model.summary, events).where(
                    batch_model.project_id == project_id, or_(*conditions)))).all()
        for batch in window_batches:
            saved_file = uses_saved_file_revision(sources.get(batch.datasource_id), batch.origin, project_policy)
            if batch.approval_status == 'approved' or (saved_file and batch.approval_status != 'rejected'
                                                       and batch.status in {'committed', 'rolled_back'}):
                history.setdefault(batch.datasource_id, []).append(batch)
        for ds, binding in bindings.items():
            cursor = binding['before']
            ids = []
            for batch in sorted(history.get(ds, ()), key=lambda row: row.revision_after_id):
                if binding['before'] < batch.revision_after_id <= binding['data_revision_id']:
                    if batch.revision_before_id != cursor:
                        break
                    cursor = batch.revision_after_id
                    ids.append(cursor)
            if cursor != binding['data_revision_id'] or ids != binding['data_revision_ids']:
                raise ValueError('增量计划未完整覆盖来源修订区间，请重新预检')
        evidence_cache = {}
        def at_revision(scan, revision):
            key = scan['datasource_id'], scan['table_name'], scan.get('data_revision_id'), revision
            if key not in evidence_cache:
                evidence_cache[key] = target_delete_evidence(scan, {'revision': revision}, history.get(scan['datasource_id'], ()))
            return dict(evidence_cache[key])
        for window in target_windows:
            for scan in managed:
                baseline = scoped_anchor(scan, (window.get('scans') or {}).get(scan.get('scan_id')), ontology, window)
                evidence = at_revision(scan, baseline.get('revision'))
                if 'selected_outputs' in baseline:
                    selected = baseline['selected_outputs']
                    evidence['selected_outputs'] = selected
                    if selected and baseline.get('revision') is None:
                        evidence['state'] = 'mixed_scope_baselines'
                        evidence['output_windows'] = {name: {k:v for k,v in at_revision(scan, baseline['outputs'].get(name)).items()
                            if k in {'before', 'deleted_row_count', 'state'}} for name in selected}
                if evidence.get('deleted_row_count') and not (scan.get('scope_coverage') or {}).get('direct_row_delete'):
                    evidence['requires_identity_review'] = True
                if 'targets' in target_window:
                    scan.setdefault('target_delete_evidence_by_target', {})[str(window['target_id'])] = evidence
                else:
                    scan['target_delete_evidence'] = evidence
                count = evidence.get('deleted_row_count')
                mixed_deletes = any(v.get('deleted_row_count') or v['state'] == 'incomplete_history'
                                    for v in evidence.get('output_windows', {}).values())
                if count or mixed_deletes or evidence['state'] == 'incomplete_history':
                    table = scan['table_name']
                    message = (f'自所选目标上次确认后，来源表 {table} 净删除 {count} 行。目标处理取决于映射和删除策略。'
                               if count else f'来源表 {table} 缺少连续行事件，本次保留目标已有数据。')
                    if evidence.get('requires_identity_review'):
                        message += '该表参与合并或去重，需核对目标对象是否仍有其他来源。'
                    if mixed_deletes:
                        message = f'来源表 {table} 的对象和关系上次确认的版本不同，本次保留待核对的删除。'
                    quality_policy.setdefault('warnings', []).append({
                        'code': 'target_source_delete_evidence', 'severity': 'warning', 'blocking': False,
                        'datasource_id': scan['datasource_id'], 'table_name': table, 'target_id': window.get('target_id'),
                        'message': f"目标 {window['target_id']} · {message}" if 'targets' in target_window else message,
                    })
    else:
        append_excel_delete_warnings(quality_policy, delete_history, managed)
    issues = _table_issues(managed, row_counts, batches)
    if issues:
        quality_policy.setdefault('unavailable_source_tables', []).extend(issues)
        quality_policy.setdefault('data_sync_skips', []).extend(
            project_unavailable_dependencies(ontology, mapping, scans, issues),
        )
