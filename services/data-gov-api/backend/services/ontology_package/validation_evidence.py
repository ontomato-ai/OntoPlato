"""源实例问题验证只作历史追溯，不授权目标实例当前发布。"""
import copy


def imported_question_evidence(row):
    return [{'type':'package_import_history','requires_revalidation':True,
             'source_validation_status':str(row.get('validation_status') or 'unknown'),
             'source_validated_at':str(row.get('validated_at') or ''),
             'source_evidence_path':copy.deepcopy(row.get('evidence_path') or [])}]
