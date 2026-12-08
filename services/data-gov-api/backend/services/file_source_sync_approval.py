"""文件源保存与下游审批使用同一判据。"""
from collections.abc import Mapping

from services.sync_execution_policy import normalize_sync_execution_policy

FILE_EDIT_ORIGINS = frozenset({'managed_edit', 'managed_rollback', 'reimport'})


def is_workbook_managed_source(source):
    kind = str(getattr(source, 'type', '') or '').lower()
    config = getattr(source, 'config', None) or {}
    # 整理表可由 Excel 或 CSV 产物导入，落库类型是 staging。
    return kind == 'excel' or (kind == 'staging' and isinstance(config.get('prepared_table_import'), Mapping)
                               and bool(config['prepared_table_import']))


def file_edit_needs_sync_approval(project_policy):
    policy, _ = normalize_sync_execution_policy(project_policy)
    return policy['enabled'] and policy['trigger'] == 'on_change_approved'


def uses_saved_file_revision(source, origin, project_policy):
    return (origin in FILE_EDIT_ORIGINS and is_workbook_managed_source(source)
            and not file_edit_needs_sync_approval(project_policy))
