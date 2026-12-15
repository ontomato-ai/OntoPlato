"""Freeze an already-authorized platform release for the fusion sync engine.

The caller must obtain the receipt by server-side lookup from its owner after
checking platform identity. This function does not authenticate an unsigned
receipt supplied by a browser, dispatch a job, or construct release facts.
"""
from copy import deepcopy
from hmac import compare_digest
import re

from .contracts import validate_publication_plan
from .context import publication_plan_from_runtime_context
from ..snapshot_contract import checksum, freeze_context

_RELEASE_FIELDS = (
    'ontology_id', 'ontology_version', 'semantic_revision_id', 'mapping_bundle_id',
    'release_candidate_id', 'release_candidate_hash', 'release_content_hash',
    'release_validation_snapshot_id', 'validation_snapshot_hash',
    'release_quality_status', 'target_eligibility',
)


def freeze_platform_release(*, domain_id: str, project_id: int, receipt: dict, plan: dict, semantics: dict) -> dict:
    """Bind verified owner facts to an inert import bundle; never repair or re-seal a plan."""
    if not isinstance(domain_id, str) or not domain_id or type(project_id) is not int or project_id < 1:
        raise ValueError('Invalid authorized domain or project')
    if not isinstance(receipt, dict) or receipt.get('domain_id') != domain_id or type(receipt.get('project_id')) is not int or receipt['project_id'] != project_id:
        raise ValueError('Receipt domain or project mismatch')
    if receipt.get('release_candidate_status') != 'published':
        raise ValueError('Receipt is not published')
    validated = validate_publication_plan(plan, require_published_candidate=True)
    if type(validated.get('project_id')) is not int or validated['project_id'] != project_id:
        raise ValueError('Plan project mismatch')
    binding = validated['version_binding']
    if receipt.get('plan_checksum') != validated['plan_checksum']:
        raise ValueError('Receipt plan checksum mismatch')
    for field in _RELEASE_FIELDS:
        if field not in receipt or field not in binding or receipt[field] != binding[field]:
            raise ValueError(f'Receipt release binding mismatch: {field}')
    if not isinstance(semantics, dict):
        raise ValueError('A semantic snapshot is required')
    # Verify and freeze the same copied value so a caller cannot mutate the
    # browser-irrelevant snapshot between the two checks.
    snapshot = deepcopy(semantics)
    context = {'contract': 'PluginRuntimeContextV2', 'project_id': project_id,
               'resources': {'publication_plan': validated, 'semantic_snapshot': snapshot}}
    publication_plan_from_runtime_context(context, require_published_candidate=True)
    expected = receipt.get('semantic_snapshot_checksum')
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected) or not compare_digest(expected, checksum(snapshot)):
        raise ValueError('Receipt semantic snapshot checksum mismatch')
    return freeze_context(project_id, context)
