"""Durable source positions certified by an individual target's write receipt."""
import httpx

from .config import settings
from .publication.quality import build_execution_skip_scope
from .targets.preflight_profiles import target_key


async def verify_source_window(project_id, revisions):
    if not revisions or settings.DATA_SYNC_CONTEXT_MODE == 'offline':
        return
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(settings.MAIN_BACKEND_API_BASE.rstrip('/') + '/data-access/internal/syncable-data-batches/verify-window',
            params={'project_id': project_id}, headers={'X-Data-Sync-Token': settings.DATA_SYNC_INTERNAL_TOKEN}, json=revisions)
        response.raise_for_status()
        changed = response.json()['data']['changed_datasource_ids']
    if changed:
        raise ValueError('来源版本在本次读取期间发生变化，请重新预检并读取受影响的数据源：' + ', '.join(map(str, changed)))


def destination_key(target):
    # The snapshot also carries the effective project policy. It is not a connection setting.
    config = {k: v for k, v in (target.get('config') or {}).items() if k != 'sync_execution_policy'}
    return target_key({**target, 'config': config})


def target_read_window(conn, project, namespace, targets, *, selected_classes=None, include_related_classes=True):
    windows = {}
    for target in targets:
        if not target.get('id'):
            continue
        positions = read_scope_positions(conn, project, namespace, target)
        windows[str(target['id'])] = {'target_id': target['id'], 'selected_classes': sorted(selected_classes or []),
            'include_related_classes': include_related_classes, 'scans': {
                scan: {'signature': row['signature'], 'revision': row['revision'],
                       **({'outputs': row['outputs']} if not row['revision'] else {})}
                for scan, row in positions.items() if any(row['outputs'].values())}}
    return next(iter(windows.values())) if len(windows) == 1 else {'targets': windows}


def window_for_target(release, target_id):
    window = release.get('target_source_window') or {}
    return window.get('targets', {}).get(str(target_id), {}) if 'targets' in window else window


def can_certify_source_absence(scan):
    """Derived rows can prove presence without supplying source-wide deletion evidence."""
    return (scan.get('materialization_scope') or {}).get('absence_is_delete_evidence') is not False


def incomplete_write(result):
    quality = result.get('quality_filter') or {}
    return bool(result.get('write_outcome') not in (None, '', 'completed') or any(result.get(key) for key in (
        'partial_commit', 'failure_count', 'skipped_row_count', 'target_failed_rows',
        'relationship_quality_skipped_row_count', 'execution_skips')) or quality.get('excluded_by_entity') or quality.get('excluded_object_count')
        or quality.get('excluded_relation_count') or (result.get('sink') or {}).get('schema_operation_error_count')
        or any(scan.get('unresolved_delete_outputs') for scan in result.get('scan_reports') or []))


def scope_positions(plan, result, *, success, skip_scope, class_limits):
    records = result.get('record_receipts') or {}
    complete = {kind + ':' + item['key'] for kind in ('object', 'relation')
                for item in records.get(kind + 's') or [] if item.get('status') == 'completed'
                and item.get('total') is not None and item.get('synced') == item['total']
                and not item.get('failed')}
    for skips in (skip_scope, build_execution_skip_scope(result.get('execution_skips') or [])):
        complete -= {'object:' + name for name in set(skips.get('classes') or []) | set(skips.get('class_attributes') or {})}
        complete -= {'relation:' + name for name in skips.get('relationships') or []}
    complete -= {'object:' + key for key, limit in class_limits.items() if limit}
    read = {item['scan_id'] for item in result.get('scan_reports') or []
            if not item.get('limited') and item.get('revision_verified', True)}
    read.difference_update(scan['scan_id'] for scan in plan.get('sources') or []
                           if scan.get('scan_id') and not can_certify_source_absence(scan))
    for item in result.get('scan_reports') or []:
        complete.difference_update(item.get('unresolved_delete_outputs') or [])
    attempted = {kind + ':' + item['key'] for kind in ('object', 'relation') for item in records.get(kind+'s') or []}
    quality = result.get('quality_filter') or {}
    complete -= {'object:' + key for key in quality.get('excluded_by_entity') or {}}
    relationship_issues = {item['relationship_key'] for item in result.get('relationship_quality') or []
                           if any(item.get(key) for key in ('unmatched_join_count','endpoint_id_failure_count',
                                  'blank_join_count','fanout_limit_exceeded_count','excluded_object_reference_count'))}
    complete -= {'relation:' + key for key in relationship_issues}
    clean = success and not (result.get('partial_commit') or (result.get('sink') or {}).get('schema_operation_error_count'))
    if (result.get('relationship_quality_skipped_row_count') and not relationship_issues
        or quality.get('excluded_object_count') and not quality.get('excluded_by_entity')):
        clean = False
    # Source failures can be localised only if every failed row has an attributable sample.
    failures = result.get('failures') or []
    if result.get('failure_count') or result.get('skipped_row_count'):
        if len(failures) < max(result.get('failure_count') or 0, result.get('skipped_row_count') or 0):
            clean = False
        for failure in failures:
            if failure.get('scan_id'):
                read.discard(failure['scan_id'])
            elif failure.get('relationship_key'):
                complete.discard('relation:' + failure['relationship_key'])
            elif failure.get('class_name'):
                complete.discard('object:' + failure['class_name'])
            else:
                clean = False
    for relation in (plan.get('ontology') or {}).get('relationships') or []:
        endpoints = ['object:' + str(relation.get(side)) for side in ('from_class', 'to_class')]
        if any(endpoint in attempted and endpoint not in complete for endpoint in endpoints):
            complete.discard('relation:' + str(relation.get('relationship_key') or relation.get('relation_key')))
    for scan in plan.get('sources') or []:
        if scan.get('storage') != 'postgresql_view_v2' or not scan.get('scan_id'):
            continue
        coverage = scan.get('scope_coverage') or {}
        for output in coverage.get('outputs') or ['']:
            dependencies = set((coverage.get('output_dependencies') or {}).get(output) or [])
            confirmed = clean and scan['scan_id'] in read and output in complete and dependencies and dependencies <= read
            yield scan, output, scan.get('data_revision_id') if confirmed else None, success and output not in attempted


def begin_scope_write(conn, project, batch_id, target, plan):
    """Under the target writer lock, reserve the original positions before the first target commit."""
    release = plan.get('release_scope') or {}
    if release.get('write_data') is False or not any(s.get('scope_coverage') for s in plan.get('sources') or []):
        return None
    task = conn.execute("""select t.id,coalesce(b.namespace_id,(b.scope_config::jsonb ->> 'namespace_id')::bigint) as namespace_id,b.scope_config::jsonb ->> 'write_data' as write_data
        from release_tasks t join release_batches b on t.batch_id=b.id
        where b.project_id=? and b.id=? and t.target_id=?""", (project, batch_id, target['id'])).fetchone()
    if not task or not task['namespace_id'] or task['write_data'] == 'false':
        return None
    scope = (project, task['namespace_id'], target['id'])
    window = window_for_target(release, target['id'])
    positions = read_scope_positions(conn, project, scope[1], target, resume_task=task['id'])
    destination = destination_key(target)
    reservations = []
    for scan in plan.get('sources') or []:
        coverage = scan.get('scope_coverage') or {}
        if scan.get('storage') != 'postgresql_view_v2' or not coverage:
            continue
        scan_id = scan['scan_id']
        anchor = (window.get('scans') or {}).get(scan_id) or {}
        position = positions.get(scan_id) or {}
        if window and not anchor and any((position.get('outputs') or {}).values()):
            raise ValueError('目标在计划冻结后已收到此来源，请重新预检')
        if (anchor and anchor.get('signature') != coverage.get('signature')
                and position.get('signature') == coverage.get('signature') and not any(position['outputs'].values())):
            # Resuming a full rebuild after this same task invalidated an older model signature.
            anchor = {}
        if anchor.get('revision') and (
            window.get('target_id') != target['id'] or anchor.get('revision') != position.get('revision')
            or anchor.get('signature') != position.get('signature')
        ):
            raise ValueError('目标已确认的来源范围发生变化，请重新预检')
        if anchor.get('outputs') and (anchor['outputs'] != position.get('outputs')
                or anchor.get('signature') != position.get('signature') or window.get('target_id') != target['id']):
            raise ValueError('目标已确认的对象或关系范围发生变化，请重新预检')
        for output in coverage.get('outputs') or ['']:
            reservations.append((*scope, scan_id, output, scan['datasource_id'], scan['table_name'],
                                 destination, coverage['signature'], task['id']))
    if reservations:
        conn.executemany("""
            insert into target_source_baselines as old
                (project_id,namespace_id,target_id,scan_id,output_key,datasource_id,table_name,destination,signature,task_id)
            values (?,?,?,?,?,?,?,?,?,?)
            on conflict (project_id,namespace_id,target_id,scan_id,output_key) do update set
                datasource_id=excluded.datasource_id,table_name=excluded.table_name,destination=excluded.destination,
                signature=excluded.signature,task_id=excluded.task_id,updated_at=now(),revision=null,
                pending_before=case when old.destination=excluded.destination and old.signature=excluded.signature
                    then case when old.task_id=excluded.task_id then old.pending_before else old.revision end end
        """, reservations)
    return (*scope, task['id'])


def finish_scope_write(conn, reservation, plan, result, *, skip_scope, class_limits):
    if not reservation:
        return
    project, namespace, target_id, task = reservation
    release = plan.get('release_scope') or {}
    window = window_for_target(release, target_id).get('scans') or {}
    governed = release.get('change_review_source') or {}
    rows = []
    for scan, output, revision, untouched in scope_positions(plan, result, success=True,
                                                             skip_scope=skip_scope, class_limits=class_limits):
        delta = bool(scan.get('incremental_data_revision_id'))
        anchor = window.get(scan['scan_id']) or {}
        before = anchor.get('revision') or (anchor.get('outputs') or {}).get(output)
        if delta:
            binding = (release.get('source_revisions') or {}).get(str(scan['datasource_id'])) or {}
            if (binding.get('before') and binding.get('data_revision_id') == scan.get('data_revision_id')
                    and binding.get('data_revision_ids') == scan.get('incremental_data_revision_ids')):
                proven_before = binding['before']
            elif (governed.get('datasource_id') == scan['datasource_id']
                  and governed.get('after') == scan.get('data_revision_id')):
                proven_before = governed.get('before')
            else:
                proven_before = None
            # An approved patch can cover fewer revisions than this target missed.
            before = proven_before if not before or before == proven_before else None
        rows.append((untouched, delta, before, revision, project, namespace, target_id, scan['scan_id'], output, task))
    if rows:
        conn.executemany("""
            update target_source_baselines set revision=case when ? then pending_before
                when not ?::boolean or pending_before=?::bigint then ?::bigint end,updated_at=now()
            where project_id=? and namespace_id=? and target_id=? and scan_id=? and output_key=? and task_id=?
        """, rows)


def read_scope_positions(conn, project, namespace, target, *, resume_task=None):
    rows = conn.execute("""
        select scan_id,output_key,datasource_id,table_name,signature,
            case when task_id=? then pending_before else revision end as revision,destination from target_source_baselines
        where project_id=? and namespace_id=? and target_id=?
        order by updated_at desc,scan_id,output_key
    """, (resume_task, project, namespace, target['id'])).fetchall()
    destination = destination_key(target)
    scans = {}
    for row in rows:
        scan = scans.setdefault(row['scan_id'], {'datasource_id': row['datasource_id'], 'table_name': row['table_name'],
                                'signature': row['signature'], 'outputs': {}})
        if row['signature'] == scan['signature']:
            scan['outputs'][row['output_key']] = row['revision'] if row['destination'] == destination else None
    for scan in scans.values():
        values = set(scan['outputs'].values())
        scan['revision'] = next(iter(values)) if len(values) == 1 else None
    return scans
