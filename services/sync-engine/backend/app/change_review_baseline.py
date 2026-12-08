"""Successful target data baselines for batch review in the default namespace."""
import json


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def read_change_review_baselines(conn, project_id):
    namespace = conn.execute(
        'select id from namespaces where project_id=? and is_active=1 order by is_default desc, id asc limit 1',
        (project_id,),
    ).fetchone()
    if not namespace:
        return []
    from .target_scope_baselines import can_certify_source_absence, read_scope_positions
    from .targets.secrets import runtime_release_target_snapshot
    from .targets.destination import frozen_location_matches
    targets = conn.execute('''select distinct p.id,p.target_key,p.target_type,p.endpoint,p.config,p.auth_config
        from target_source_baselines s join publish_targets p on p.id=s.target_id and p.project_id=s.project_id
        where s.project_id=? and s.namespace_id=? and p.is_active=1''', (project_id, namespace['id'])).fetchall()
    certified = {}
    for row in targets:
        target = runtime_release_target_snapshot({**dict(row), 'config': _object(row['config']),
                                                  'auth_config': _object(row['auth_config'])})
        scans = read_scope_positions(conn, project_id, namespace['id'], target)
        revisions = {}
        for item in scans.values():
            revisions.setdefault(str(item['datasource_id']), set()).add(item['revision'])
        certified[target['id']] = {'target_id': target['id'], 'target_key': target['target_key'], 'scans': scans,
            'source_revisions': {key: next(iter(values)) for key, values in revisions.items()
                                 if len(values) == 1 and None not in values}}
    rows = conn.execute('''
        select b.scope_type, b.scope_config, b.namespace_name, b.target_summary, t.target_id,
               p.target_key,p.target_type,p.endpoint,p.config,p.auth_config,a.content,r.summary
        from release_batches b
        join release_tasks t on t.batch_id=b.id and t.status='completed'
        join release_results r on r.task_id=t.id and r.success=1
        join publish_targets p on p.id=t.target_id and p.project_id=b.project_id and p.is_active=1
        join release_artifacts a on a.batch_id=b.id and a.artifact_type='publication_plan_snapshot'
        where b.project_id=? and coalesce(b.namespace_id::text, b.scope_config::jsonb ->> 'namespace_id')=?::text
          and not exists (select 1 from target_source_baselines s where s.project_id=b.project_id
                          and s.target_id=t.target_id and s.namespace_id::text=coalesce(b.namespace_id::text,b.scope_config::jsonb ->> 'namespace_id'))
          and b.scope_type in ('full', 'incremental', 'full_incremental')
        order by r.created_at desc nulls last, r.id desc, a.id desc
        limit 500
    ''', (project_id, namespace['id'])).fetchall()
    items = {}
    for row in reversed(rows):
        target_id = row['target_id']
        scope = _object(row['scope_config'])
        live = runtime_release_target_snapshot({"id": target_id, "target_type": row["target_type"],
            "endpoint": row["endpoint"], "config": _object(row["config"]), "auth_config": _object(row["auth_config"])})
        if not frozen_location_matches(row["target_summary"], live, row["namespace_name"] or scope.get("namespace")):
            continue
        if scope.get('write_data') is False:
            continue
        result = _object(row['summary']).get('records') or {}
        plan = _object(row['content'])
        release_scope = plan.get('release_scope') or {}
        scoped = any(scope.get(key) for key in ('selected_classes', 'class_row_limits', 'api_source_sync', 'issue_handling'))
        incomplete = any(result.get(key) for key in (
            'skipped_row_count', 'failure_count', 'partial_commit', 'skipped_api_relations', 'execution_skips',
        ))
        # Legacy history certifies whole-source revisions; only per-output receipts
        # can distinguish an independent mapping from one fed by a selected group.
        incomplete |= any(not can_certify_source_absence(scan) for scan in plan.get('sources') or [])
        scans = []
        if not scoped and not incomplete:
            scans = release_scope.get('lineage_source_baseline') or []
            if row['scope_type'] == 'full' and not scope.get('source_tables'):
                scans = plan.get('sources') or []
        # A governed incremental run advances only the source whose previous revision it proves.
        previous = items.get(target_id, {}).get('source_revisions', {})
        delta = scope.get('change_review_source') or {}
        if not scoped and not incomplete and not scans and row['scope_type'] == 'incremental' and isinstance(delta, dict):
            key = str(delta.get('datasource_id') or '')
            after = delta.get('after')
            source_revision = scope.get('source_revision') or {}
            if (key in previous and previous[key] == delta.get('before')
                    and isinstance(after, int) and after > previous[key]
                    and isinstance(source_revision, dict) and source_revision.get('data_revision_id') == after
                    and any(isinstance(scan, dict) and str(scan.get('datasource_id')) == key
                            and scan.get('data_revision_id') == after for scan in plan.get('sources') or [])):
                items[target_id] = {**items[target_id], 'source_revisions': {**previous, key: after}}
                continue
        # A newer incomplete or unverifiable execution cannot certify the older baseline.
        revisions = {}
        for scan in scans:
            if not isinstance(scan, dict):
                continue
            datasource_id = scan.get('datasource_id')
            revision = scan.get('data_revision_id')
            if isinstance(datasource_id, int) and datasource_id > 0 and isinstance(revision, int) and revision > 0:
                revisions.setdefault(str(datasource_id), set()).add(revision)
        items[target_id] = {'target_id': target_id, 'target_key': row['target_key'],
                            'source_revisions': {key: next(iter(values)) for key, values in revisions.items() if len(values) == 1}}
    return list((items | certified).values())
