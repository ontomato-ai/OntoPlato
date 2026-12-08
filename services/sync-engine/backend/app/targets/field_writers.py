"""Resolve a frozen mapping to field writers implemented by a target adapter."""
import json
from uuid import NAMESPACE_URL, uuid5


_PORTABLE = {"stable_uuid", "write_origin"}
_TRANSACTIONAL = {"sync_revision", "logical_delete"}
CAPABILITIES = {
    "postgresql": _PORTABLE | _TRANSACTIONAL,
    "mysql": _PORTABLE, "dm": _PORTABLE, "dameng": _PORTABLE,
    "m3": _PORTABLE, "onn": _PORTABLE,
}


def field_writer(plan, entity, attr, target):
    fields = (plan.get("mapping") or {}).get("system_field_writers")
    if fields is None:
        # A previously frozen batch must retain the exact behavior of its original writer.
        if target == "postgresql":
            return ((attr.get("constraint_spec") or {}).get("physical") or {}).get("postgresql_write_role")
        return None
    if fields.get("contract") != "system-field-writers/v1":
        raise ValueError("无法识别同步计划中的字段取值契约")
    name = attr.get("field_name") or attr.get("attr_key")
    rule = fields.get("classes", {}).get(entity, {}).get(name)
    if rule and (not rule.get("targets") or target in rule["targets"]):
        operation = rule.get("operation")
        if not isinstance(operation, str) or operation not in _PORTABLE | _TRANSACTIONAL:
            raise ValueError(f"未知的系统取值规则：{entity}.{name}")
        return operation
    return None


def system_values(roles, project_id, release_scope, record):
    values = {}
    if "stable_uuid" in roles:
        seed = json.dumps([project_id, record["class_name"], record["object_id"]], ensure_ascii=False)
        values[roles["stable_uuid"]] = str(uuid5(NAMESPACE_URL, seed))
    if "write_origin" in roles:
        values[roles["write_origin"]] = "api" if release_scope.get("api_source_sync") else "import"
    if "sync_revision" in roles:
        values[roles["sync_revision"]] = 1
    if "logical_delete" in roles:
        values[roles["logical_delete"]] = False
    return values
