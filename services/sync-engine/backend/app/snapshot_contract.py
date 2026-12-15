"""同步运行的不可变事实。校验和不依赖 JSON 键顺序或宿主机换行。"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json
from typing import Any, Iterator

FROZEN_CONTEXT: ContextVar[dict | None] = ContextVar("sync_frozen_context", default=None)
CONTRACT = "data-sync-snapshot-bundle/v1"
REQUIRED_SEMANTICS = ("ontomap", "business_terms", "business_knowledge")


def checksum(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def freeze_context(project_id: int, context: dict) -> dict:
    """旧 publication_plan 同样可冻结；保留原内容，不伪造已发布状态。"""
    if int(context.get("project_id") or project_id) != project_id:
        raise ValueError("snapshot project mismatch")
    resources = context.get("resources") or {}
    plan = resources.get("publication_plan")
    if not isinstance(plan, dict):
        raise ValueError("snapshot requires publication_plan lineage facts")
    if plan and int(plan.get("project_id") or project_id) != project_id:
        raise ValueError("lineage project mismatch")
    body = {"contract": CONTRACT, "project_id": project_id, "context": {
        "project_id": project_id, "contract": context.get("contract", "PluginRuntimeContextV2"),
        "resources": deepcopy(resources)}}
    body["checksum"] = checksum(body)
    return body


def validate_bundle(project_id: int, bundle: dict) -> dict:
    body = {k: v for k, v in bundle.items() if k != "checksum"}
    if body.get("contract") != CONTRACT or int(body.get("project_id") or 0) != project_id:
        raise ValueError("unsupported snapshot contract or project")
    if checksum(body) != bundle.get("checksum"):
        raise ValueError("snapshot checksum mismatch")
    freeze_context(project_id, body["context"])
    return deepcopy(body["context"])


@contextmanager
def pinned_context(project_id: int, bundle: dict) -> Iterator[dict]:
    context = validate_bundle(project_id, bundle)
    token = FROZEN_CONTEXT.set(context)
    try:
        yield context
    finally:
        FROZEN_CONTEXT.reset(token)


def current_context(project_id: int) -> dict | None:
    context = FROZEN_CONTEXT.get()
    if context is not None and int(context.get("project_id") or project_id) == project_id:
        return deepcopy(context)
    return None


def compare_lineage(previous: dict, current: dict, refs: list[str] | None = None) -> dict:
    """保守比较执行事实；不能证明兼容的修改需复核，不自动覆盖人工脚本。"""
    old = ((previous.get("context") or {}).get("resources") or {}).get("publication_plan") or {}
    new = ((current.get("context") or {}).get("resources") or {}).get("publication_plan") or {}
    def executable(value):
        if isinstance(value, dict):
            return {k: executable(v) for k, v in value.items() if k not in {
                # 名称/描述可能成为同步产物的一部分，变化时仍需提示脚本复核。
                "created_at", "updated_at", "row_count", "sample_count",
                # 数据行更新不改变映射算法，不能使每次增量都要求重写脚本。
                "data_revision_id", "incremental_data_revision_id", "incremental_data_revision_ids", "data_fingerprint",
                "incremental_change_set_id", "change_set_id", "change_set_checksum", "target_delete_evidence", "target_delete_evidence_by_target", "scope_coverage"}}
        return [executable(v) for v in value] if isinstance(value, list) else value
    def section(plan, key):
        value = plan.get(key)
        if key == "ontology" and isinstance(value, dict):
            # 刷新上下文可能新建语义快照；版本号变化不等于转换事实变化。
            # 对象/属性/身份/关系仍比较完整内容，术语与知识由下方快照单独比较。
            value = {k: v for k, v in value.items() if k != "semantic_revision_id"}
        return executable(value)
    changed = [key for key in ("sources", "ontology", "mapping")
               if checksum(section(old, key)) != checksum(section(new, key))]
    old_semantics = ((previous.get("context") or {}).get("resources") or {}).get("semantic_snapshot")
    new_semantics = ((current.get("context") or {}).get("resources") or {}).get("semantic_snapshot")
    def entries(plan):
        items={}
        for section,values,identity in (
            ('source',plan.get('sources') or [],('scan_id',)),
            ('mapping',(plan.get('mapping') or {}).get('rules') or [],('mapping_definition_id','rule_id')),
            ('class',(plan.get('ontology') or {}).get('classes') or [],('class_name','entity_key')),
            ('relationship',(plan.get('ontology') or {}).get('relationships') or [],('relationship_key','edge_name'))):
            for item in values:
                key=next((str(item[k]) for k in identity if item.get(k)),None)
                if key: items[section+':'+key]=executable(item)
        return items
    a,b=entries(old),entries(new)
    changes=[{'ref':key,'change':'added' if key not in a else 'removed' if key not in b else 'modified'}
             for key in sorted(a.keys()|b.keys()) if a.get(key)!=b.get(key)]
    # 未声明依赖仍保守复核；已声明时逐稳定引用判断，不用整项目变化误伤无关脚本。
    requires_review=bool(changed)
    if refs:
        unknown=[ref for ref in refs if ref not in a and ref not in b]
        affected=[change for change in changes if change['ref'] in refs]
        # 命名空间、未可识别的执行配置仍必须复核，不能因声明字段依赖而漏掉。
        global_change=any(executable(old.get(k))!=executable(new.get(k)) for k in ('release_scope',))
        global_change=global_change or any((old.get('ontology') or {}).get(k)!=(new.get('ontology') or {}).get(k)
            for k in ('publish_namespace','namespace'))
        requires_review=bool(unknown or affected or global_change or (changed and not changes))
    else:
        affected,unknown=changes,[]
    return {"changed_sections": changed, "requires_review": requires_review,
            'changes':changes,'affected_refs':affected,'unknown_refs':unknown,
            "semantics_changed": checksum(old_semantics) != checksum(new_semantics),
            "previous_checksum": previous.get("checksum"), "current_checksum": current.get("checksum")}
