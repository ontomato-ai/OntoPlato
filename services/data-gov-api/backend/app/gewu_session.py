"""Session-scoped adapter for the original deterministic DataGov draft generator."""
from hashlib import sha256
from fastapi import HTTPException
from app.gewu_operations import Context, Generate


def session_key(actor, session_id):
    return "gewu-session-" + sha256(f"{actor}:{session_id}".encode()).hexdigest()


def validate_tables(op, scope, tables):
    names = set(op.table_names)
    if len(names) != len(op.table_names) or op.scope_hash != scope.scope_hash or scope.stale_rules:
        raise HTTPException(409, "Modeling scope changed or ambiguous")
    if len(tables) != len(names) or {row["table_name"] for row in tables} != names:
        raise HTTPException(409, "Unknown or ambiguous table")
    items = scope.to_record()["items"]
    for table in tables:
        if table["datasource_id"] != op.datasource_id:
            raise HTTPException(403, "Source mismatch")
        matches = [i for i in items if i["target_type"] == "table" and
                   i["datasource_id"] == op.datasource_id and i["table_name"] == table["table_name"]]
        if len(matches) != 1 or matches[0]["effective_state"] != "include":
            raise HTTPException(403, "Table outside modeling scope")
        fields = [i for i in items if i["parent_key"] == matches[0]["resource_key"]]
        if not fields or any(i["effective_state"] != "include" for i in fields) or (
            {i["field_name"] for i in fields} != {c["name"] for c in table["columns"]}
        ):
            raise HTTPException(403, "Partial field scope requires a decision")


async def execute_session(db, claims, policy, actor):
    from services import ontology_modeling_draft as drafts
    from services.modeling_operation_feedback import lock_modeling_write
    from services.modeling_prescan import load_scan_tables
    from services.ontology_modeling_scope import OntologyModelingScopeService

    op = claims.input
    key = session_key(actor, claims.execution.session_id)
    target = dict(project_id=policy.project_id, ontology_id=policy.ontology_id, draft_key=key)
    if isinstance(op, Generate):
        if op.datasource_id not in policy.datasource_ids:
            raise HTTPException(403, "Source not in isolated inventory")
        await lock_modeling_write(db, policy.project_id, policy.ontology_id)
    current = await drafts.read_draft(db, **target)
    row = current["draft"]
    if (row["project_id"], row["ontology_id"], row["draft_key"]) != (
        policy.project_id, policy.ontology_id, key
    ) or (current["draft_exists"] and row["created_by"] != actor):
        raise HTTPException(403, "Draft ownership mismatch")
    if op.operation == "read_session_draft":
        return current
    if row["status"] not in ("draft", "previewed"):
        raise HTTPException(409, "Closed modeling draft")
    if op.operation == "preview_session_draft":
        if not current["draft_exists"]:
            raise HTTPException(409, "Generate a draft before preview")
        return await drafts.compile_draft(db, **target, record_preview=False)

    scope = await OntologyModelingScopeService(db).resolve_project(policy.project_id)
    if isinstance(op, Context):
        return dict(project_id=policy.project_id, ontology_id=policy.ontology_id,
                    scope_hash=scope.scope_hash, revision=row["revision"],
                    resources=[{k: item.get(k) for k in ("target_type", "datasource_id", "table_name",
                                                         "field_name", "display_name")}
                               for item in scope.to_record()["items"]
                               if item["datasource_id"] in policy.datasource_ids and item["effective_state"] == "include"])
    if row["revision"] != op.expected_revision:
        raise HTTPException(409, "Stale modeling draft")
    source = dict(project_id=policy.project_id, datasource_ids=[op.datasource_id], table_names=op.table_names)
    tables, truncated = await load_scan_tables(db, **source)
    if truncated:
        raise HTTPException(409, "Incomplete table inventory")
    validate_tables(op, scope, tables)
    # The native merge replaces array-valued decisions. Preserve earlier batches
    # atomically and never collapse sources with coincident physical names.
    from sqlalchemy import select
    from app.models import OntologyEntity
    if await db.scalar(select(OntologyEntity.id).where(OntologyEntity.ontology_id == policy.ontology_id).limit(1)):
        raise HTTPException(409, "Isolated generation requires an empty workspace")
    built = drafts.build_draft_payload_from_tables(tables, decision=op.decision, decision_reason=op.reason)
    payload = built["payload"]
    prior = row["payload"]
    if prior.get("scope_hash") and prior["scope_hash"] != scope.scope_hash:
        raise HTTPException(409, "Draft inventory is stale")
    previous = prior.get("objects", [])
    incoming = payload["objects"]
    if len(incoming) != len(op.table_names) or not incoming:
        raise HTTPException(409, "Incomplete source batch")
    missing = [obj["table_name"] for obj in incoming if not (obj.get("identity_columns") or obj.get("identity_rule"))]
    if missing:
        return dict(success=False, error="缺少身份字段，需确认业务键", identity_missing_tables=missing)
    for field in ("class_name", "table_name"):
        keys = [item[field].casefold() for item in previous + incoming]
        if len(set(keys)) != len(keys):
            raise HTTPException(409, "Duplicate object or source; resolve the boundary first")
    payload["object_decisions"] = prior.get("object_decisions", []) + payload["object_decisions"]
    payload["scope_hash"] = scope.scope_hash
    # Native save computes diagnostics before merging. Supply the complete
    # revision so stored counts, diagnostics and object rows agree.
    payload = drafts._merge_draft_payload(prior, payload)
    result = await drafts.save_draft(db, **target, payload=payload, user_id=actor, replace=True, merge=False,
                                     conversation_id=str(claims.execution.session_id),
                                     agent_run_id=str(claims.execution.run_id), expected_revision=op.expected_revision)
    if not result.get("success"):
        raise HTTPException(409, "Draft revision changed")
    saved = result["draft"]
    return dict(success=True, event_type="ontology_progress", status="completed",
                tool_key="generate_session_draft", business_refresh_events=["ontology_modeling_draft_updated"],
                project_id=policy.project_id, ontology_id=policy.ontology_id, revision=saved["revision"],
                summary=saved["summary"], diagnosis=result["diagnosis"], excluded_columns=built["excluded_columns"])


def session_draft_key(key):
    return (key or "").strip().startswith("gewu-session-")


async def verify_session_ref(db, request, ontology_id, actor):
    """Resolve numeric references too: the draft service looks up IDs before keys."""
    is_session = session_draft_key(request.draft_key)
    if not request.draft_id and not is_session:
        return False
    from services.ontology_modeling_draft import read_draft

    found = await read_draft(db, project_id=request.project_id, ontology_id=ontology_id,
                             draft_id=request.draft_id, draft_key=request.draft_key)
    row = found.get("draft") or {}
    if not is_session and not session_draft_key(row.get("draft_key")):
        return False
    if (request.draft_id or request.ontology_id != ontology_id or request.draft_key != row.get("draft_key")
            or not ontology_id or row.get("ontology_id") != ontology_id or row.get("project_id") != request.project_id
            or (found.get("draft_exists") and row.get("created_by") != actor)):
        raise HTTPException(403, "请通过当前用户的建模会话访问草稿")
    return True
