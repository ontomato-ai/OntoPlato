"""Read-side classification for source change records and incremental decisions."""
import logging

import httpx

from sqlalchemy import select

from app.models import OntologyReleaseCandidate
from app.services.project_policy_service import get_project_policy
from services.data_sync_plugin_client import data_sync_plugin_client
from services.governance_change_set import candidate_source_revision_matches
from services.source_change_policy import resolve_source_change_policy
from services.sync_execution_policy import normalize_sync_execution_policy

logger = logging.getLogger(__name__)


def structure_review_required(row, published):
    impact = row.get('impact_payload') or {}
    if published or row.get('status') in {'blocked', 'failed'} or impact.get('impact_status') == 'blocking':
        return True
    if row.get('policy_decision') in {'block', 'blocked'}:
        return True
    if any(impact.get(key) for key in ('mappings', 'rule_versions', 'ontology_entities', 'ontology_attributes', 'ontology_relationships', 'modeling_scope')):
        return True
    return row.get('change_type') not in {'column_added', 'table_added', 'index_added'}


def batch_review_reason(batch, refs, enabled, targets, automatic, fingerprint=None):
    if refs is None:
        return 'before_first_publish'
    if not enabled:
        return 'incremental_disabled'
    if targets is None:
        return 'baseline_unavailable'
    if not targets:
        return 'before_first_sync'
    before = getattr(batch, 'revision_before_id', None)
    if not before or not candidate_source_revision_matches(
        refs, datasource_id=batch.datasource_id, data_revision_id=before, data_fingerprint=fingerprint,
    ):
        return 'source_revision_mismatch'
    return 'automatic_approval' if automatic else 'manual_incremental'


async def load_change_review_context(db, project_id, *, has_batches=True):
    candidate = await db.scalar(select(OntologyReleaseCandidate).where(
        OntologyReleaseCandidate.project_id == project_id,
        OntologyReleaseCandidate.status == 'published',
    ).order_by(OntologyReleaseCandidate.created_at.desc(), OntologyReleaseCandidate.id.desc()).limit(1))
    policy = await get_project_policy(db, project_id) if has_batches else {}
    sync, _ = normalize_sync_execution_policy(policy)
    if candidate is None or not has_batches:
        return candidate, policy, sync, []
    baselines = []
    if sync['enabled']:
        try:
            result = await data_sync_plugin_client.execution_request('GET', '/change-review-baselines', project_id=project_id, timeout=5)
            baselines = result['items']
            if not isinstance(baselines, list) or any(
                not isinstance(item, dict) or not isinstance(item.get('target_id'), int)
                or not isinstance(item.get('target_key'), str)
                or not isinstance(item.get('source_revisions'), dict)
                for item in baselines
            ):
                raise ValueError('同步基准响应无效')
        except (KeyError, ValueError, RuntimeError, OSError, httpx.HTTPError) as exc:
            logger.warning('无法读取项目 %s 的同步基准: %s', project_id, type(exc).__name__)
            baselines = None
    return candidate, policy, sync, baselines


def describe_batch_review(batch, datasource_config, context, *, fingerprint=None, datasource=None):
    from services.file_source_sync_approval import (
        FILE_EDIT_ORIGINS, file_edit_needs_sync_approval, is_workbook_managed_source,
    )

    candidate, policy, sync, baselines = context
    managed_file_edit = getattr(batch, 'origin', None) in FILE_EDIT_ORIGINS and is_workbook_managed_source(datasource)
    if managed_file_edit:
        if not file_edit_needs_sync_approval(policy):
            return 'saved_file_revision', []
        # 文件发布确认不以目标侧已有增量基线为前提。
        return 'manual_file_publish', []
    keys = set(sync.get('target_keys') or [])
    selected = None if baselines is None else [item for item in baselines if not keys or item['target_key'] in keys]
    before = getattr(batch, 'revision_before_id', None)
    tables = {row.get('table_name') if isinstance(row, dict) else row
              for row in (getattr(batch, 'summary', None) or {}).get('tables') or []}
    def matches(item):
        if before is None:
            return False
        if 'scans' in item and tables:
            rows = [scan for scan in item['scans'].values() if scan['datasource_id'] == batch.datasource_id
                    and scan['table_name'] in tables]
            return {r['table_name'] for r in rows} == tables and all(r['revision'] == before for r in rows)
        return item.get('source_revisions', {}).get(str(batch.datasource_id)) == before
    targets = [item['target_id'] for item in selected or [] if matches(item)]
    source_policy, _ = resolve_source_change_policy(policy, datasource_config)
    reason = batch_review_reason(batch, list(candidate.source_schema_refs or []) if candidate else None,
        sync.get('enabled'), selected, source_policy['data']['auto_approve'], fingerprint)
    if reason in {'manual_incremental', 'automatic_approval'}:
        if sync.get('require_release_validation', True) and (
            candidate.release_quality_status not in {'passed', 'released_with_waiver'}
            or candidate.validation_status not in {'completed', 'passed'}
        ):
            return 'release_validation_required', []
        if not targets:
            return 'target_revision_mismatch', []
    return reason, targets
