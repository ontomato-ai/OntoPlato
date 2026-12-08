"""行增量仅依赖同步基线、已提交来源变更及当前血缘，不读取发布候选。"""
from copy import deepcopy
import hashlib
import json


def execution_facts(plan):
    # 名称和描述可能进入目标 JSON/SQL，不能当成纯展示字段忽略。
    ignored = {"created_at", "updated_at", "row_count", "sample_count",
        "data_revision_id", "incremental_data_revision_id", "incremental_data_revision_ids", "data_fingerprint",
        "incremental_change_set_id", "change_set_id", "change_set_checksum", "target_delete_evidence", "target_delete_evidence_by_target", "scope_coverage"}
    def normalize(value):
        if isinstance(value, dict): return {k: normalize(v) for k, v in value.items() if k not in ignored}
        if isinstance(value, list): return [normalize(v) for v in value]
        return value
    return normalize({k: plan.get(k) for k in ("sources", "ontology", "mapping")})


def lineage_delta_scope(previous, current, batches, revisions, *, refresh_sources=(), saved_batches=()):
    """只在连续、完整且血缘未变化时返回增量；不能证明时显式返回全量原因。"""
    def full(reason):
        return {"available": False, "scope_type": "full", "scope_config": {},
                "reason": reason, "reason_code": "lineage_full_required"}
    if not previous: return full("此目标还没有成功的数据同步基线，本次执行全量。")
    previous = deepcopy(previous)
    full_sources = (previous.get("release_scope") or {}).get("lineage_source_baseline")
    if full_sources:
        previous["sources"] = full_sources
    if execution_facts(previous) != execution_facts(current):
        return full("来源结构、映射或身份规则已变化，本次按新血缘全量同步。")
    prior = {int(s["datasource_id"]): int(s["data_revision_id"]) for s in previous.get("sources", [])
             if s.get("datasource_id") and s.get("data_revision_id")}
    now = {int(s["datasource_id"]): int(s["data_revision_id"]) for s in current.get("sources", [])
           if s.get("datasource_id") and s.get("data_revision_id")}
    scans = current.get("sources") or []
    if not scans or any(s.get("storage") != "postgresql_view_v2" or not s.get("data_revision_id") for s in scans):
        return full("该来源尚未提供完整可重放的行变更版本，本次全量，不依赖本体发布。")
    changed = {ds for ds, revision in now.items() if prior.get(ds) != revision} | set(refresh_sources)
    if not changed: return full("来源版本未变化；手动同步按全量重查，也可补齐晚到关联。")
    ontology = current.get("ontology") or {}
    relations = ontology.get("relationships") or ontology.get("relations") or []
    # 只扩大受影响关联组件，不把无关来源一并退回全量。
    # 无法确定依赖时保持原全量保护，绝不凭关系名猜外键。
    def datasource_ids(refs):
        return {int(ref['datasource_id']) for ref in refs
                if isinstance(ref, dict) and ref.get('datasource_id')}

    from services.mapping_lookup import table_lookup_source

    def lookup_dependencies(ir):
        return {source.datasource_id for step in ir.get('execution_plan') or []
                if step.get('type') in {'lookup_map', 'dictionary_lookup', 'lookup'}
                if (source := table_lookup_source(step.get('params') or {})) is not None}

    by_scan = {scan.get('scan_id'): int(scan['datasource_id']) for scan in scans}
    groups = []
    for scan in scans:
        ids = (scan.get('scope_coverage') or {}).get('dependencies') or []
        if len(ids) > 1:
            groups.append({by_scan[key] for key in ids if key in by_scan})
    class_sources = {}
    for entity in ontology.get('classes') or []:
        key = entity.get('class_name') or entity.get('entity_key')
        class_sources[key] = datasource_ids(entity.get('source_refs') or [])
        identity = entity.get('identity_rule') or {}
        composition = identity.get('composition') or {}
        if composition.get('kind') == 'join':
            branches = composition.get('sources') or []
            dependencies = datasource_ids(branches)
            if len(branches) < 2 or any(not datasource_ids([branch]) for branch in branches):
                return full('逻辑连接缺少可验证的来源依赖，需要重查驱动行，本次全量。')
            for join in composition.get('joins') or []:
                for side in ('left', 'right'):
                    projection = join.get(side + '_projection') or {}
                    dependencies.update(lookup_dependencies(projection))
            groups.append(dependencies)
    for relation in relations:
        if relation.get('materialization_mode') in {'semantic_only', 'deferred'}:
            continue
        left = class_sources.get(relation.get('from_class'))
        right = class_sources.get(relation.get('to_class'))
        if not left or not right:
            return full('关联缺少可验证的来源依赖，需要重查驱动行，本次全量。')
        spec = relation.get('relation_fetch_spec') or {}
        rule = relation.get('relationship_rule') or {}
        relations_sources = set()
        for binding in (rule, spec):
            relations_sources.update(datasource_ids((binding.get('table_sources') or {}).values()))
            relations_sources.update(int(value) for value in (binding.get('table_datasources') or {}).values() if value)
            for projection in (binding.get('join_projections') or {}).values():
                relations_sources.update(lookup_dependencies(projection))
        groups.append(left | right | relations_sources)
    for rule in (current.get('mapping') or {}).get('rules') or []:
        ir = rule.get('mapping_ir') or {}
        dictionary_sources = lookup_dependencies(ir)
        if dictionary_sources:
            inputs = datasource_ids(ir.get('source_refs') or [])
            if not inputs:
                return full('查表映射缺少可验证的驱动来源，本次全量。')
            groups.append(inputs | dictionary_sources)

    affected = set(changed)
    while True:
        full_sources = set(refresh_sources).union(*(group for group in groups if group & affected))
        expanded = changed | full_sources
        if expanded == affected:
            break
        affected = expanded
    if full_sources - now.keys():
        return full('连接依赖缺少可重放的来源版本，本次全量。')
    selected = []
    for ds in sorted(changed - set(refresh_sources)):
        cursor = prior.get(ds)
        if not cursor or now[ds] < cursor: return full("来源版本链已回退或缺少基线，本次全量。")
        for batch in sorted((b for b in batches if int(b.datasource_id) == ds), key=lambda b: int(b.revision_after_id or 0)):
            if int(batch.revision_after_id or 0) <= cursor: continue
            accepted = ((batch.approval_status == "approved" and batch.status in {
                "committed", "completed", "failed", "cancelled", "release_running", "release_queued", "rolled_back"})
                or batch.batch_id in saved_batches)
            if batch.revision_before_id != cursor or not accepted:
                return full("来源版本链不连续或变更尚未确认，本次全量。")
            cursor = int(batch.revision_after_id)
            selected.append(batch)
            if cursor == now[ds]: break
        if cursor != now[ds]: return full("变更批次未完整覆盖至当前来源版本，本次全量。")
    per_source = {}
    for ds in sorted(changed - set(refresh_sources)):
        ids = sorted({int(b.revision_after_id) for b in selected if int(b.datasource_id) == ds})
        if any(revision not in revisions for revision in ids): return full("来源版本证据缺失，本次全量。")
        per_source[str(ds)] = {"before": prior[ds], "data_revision_ids": ids, "data_revision_id": now[ds],
            "data_fingerprint": revisions[now[ds]].content_fingerprint}
    for scan in scans:
        ds=int(scan['datasource_id'])
        if ds in full_sources:
            per_source[str(ds)]={'mode':'full','data_revision_id':int(scan['data_revision_id']),
                'data_fingerprint':scan.get('data_fingerprint','')}
    source_tables = sorted({str(s["table_name"]) for s in scans if str(s['datasource_id']) in per_source})
    content = {"source_revisions": per_source, "source_tables": source_tables,
               "lineage_source_baseline": deepcopy(scans),
               "source_data_batch_ids": [str(b.batch_id) for b in selected],
               'full_refresh_datasource_ids':sorted(full_sources)}
    digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    return {"available": True, "scope_type": "incremental", "reason_code": "lineage_incremental_available",
        "reason": ('仅重查受影响关联组件的驱动行，其余来源按连续变更增量同步。' if full_sources else
                   "按此目标上次成功基线与连续来源版本同步，不要求建模发布。"),
        "scope_config": {**deepcopy(content), "change_set_id": "lineage-" + digest[:32], "change_set_checksum": digest}}
