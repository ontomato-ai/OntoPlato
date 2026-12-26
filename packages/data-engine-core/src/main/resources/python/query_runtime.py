"""Ontology-owned HTTP helper. The runtime only supplies its private binding."""
import io
import json
import os
from pathlib import Path
from urllib.parse import quote
import requests

_target = os.environ["ONTOMATO_ONTOLOGY_URL"].rstrip("/")
_token = os.environ["ONTOMATO_TK"]
_status = Path("query-status.json")
_status.write_text("{}", encoding="utf-8")
parameters = json.loads(Path("parameters.json").read_text(encoding="utf-8")) if Path("parameters.json").exists() else {}
# Written by the runtime host, not by the caller: a business rule may read it, authorization may not.
identity = json.loads(Path("identity.json").read_text(encoding="utf-8")) if Path("identity.json").exists() else {}


def _request(path, body, **options):
    headers = {"Accept-Language": os.environ.get("ONTOMATO_LANGUAGE", "en")}
    if _token:
        headers["tk"] = _token
    for _name, _header in (("ONTOMATO_SESSION_ID", "X-Ontomato-Session-Id"), ("ONTOMATO_RUN_ID", "X-Ontomato-Run-Id"), ("ONTOMATO_CORRELATION_ID", "X-Correlation-Id")):
        if os.environ.get(_name):
            headers[_header] = os.environ[_name]
    response = requests.post(_target + path, json=body, headers=headers, timeout=120,
                             allow_redirects=False, **options)
    if not 200 <= response.status_code < 300:
        raise RuntimeError("Ontology request failed (%s): %s" % (response.status_code, response.text))
    return response


def _call(path, body):
    result = _request(path, body).json()
    if result.get("error") or result.get("success") is False:
        raise RuntimeError(str(result.get("error") or result.get("message")))
    return result


def _praxis_call(method, path, body=None, query=None):
    base = os.environ.get("ONTOMATO_PRAXIS_URL", "").rstrip("/")
    caller_token = os.environ.get("ONTOMATO_CALLER_TK", "").strip()
    if not base:
        raise RuntimeError("Praxis is unavailable: ONTOMATO_PRAXIS_URL is not configured")
    if not caller_token:
        raise RuntimeError("Praxis requires a caller credential")
    headers = {
        "Accept-Language": os.environ.get("ONTOMATO_LANGUAGE", "en"),
        "tk": caller_token,
    }
    domain_id = identity.get("domainId")
    if domain_id:
        headers["x-ontomato-domain-id"] = str(domain_id)
    response = requests.request(
        method,
        base + path,
        params=query,
        json=body,
        headers=headers,
        timeout=120,
        allow_redirects=False,
    )
    if not response.ok:
        raise RuntimeError("Praxis request failed (%s): %s" % (response.status_code, response.text))
    result = response.json()
    if result.get("error") or result.get("success") is False:
        raise RuntimeError(str(result.get("error") or result.get("message")))
    return result


def _knowledge_connection():
    base = os.environ.get("ONTOMATO_KNOWLEDGE_URL", "").rstrip("/")
    local_token = os.environ.get("ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN", "").strip()
    if not base or not local_token:
        raise RuntimeError("Knowledge callbacks are unavailable for this Action execution")
    return base, local_token


def _knowledge_json(path, body, idempotency_key=None, wait=None):
    base, local_token = _knowledge_connection()
    headers = {"Accept-Language": os.environ.get("ONTOMATO_LANGUAGE", "en"), "tk": local_token}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    params = None if wait is None else {"wait": "true" if wait else "false"}
    response = requests.post(base + path, params=params, json=body, headers=headers, timeout=120, allow_redirects=False)
    if not response.ok:
        raise RuntimeError("Knowledge request failed (%s): %s" % (response.status_code, response.text))
    result = response.json()
    if result.get("error") or result.get("success") is False:
        raise RuntimeError(str(result.get("error") or result.get("message")))
    return result


def _knowledge_identifier(value, name, limit=200):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("%s must be a nonempty string" % name)
    value = value.strip()
    if len(value) > limit:
        raise ValueError("%s must be at most %s characters" % (name, limit))
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError("%s must not contain control characters" % name)
    return value


def knowledge_upload(file_path, metadata, idempotency_key, wait=False):
    """Upload one Action file to the current caller's knowledge space.

    The host callback retains the original caller credential. Action code never
    reads or forwards that credential. ``file_path`` must name a staged Action
    upload under ``_uploads/`` and ``metadata`` follows the knowledge upload
    contract (at minimum ``space_id`` and ``title``).
    """
    base, local_token = _knowledge_connection()
    source = Path(file_path)
    if not source.is_file() or not source.parts or source.parts[0] != "_uploads":
        raise ValueError("Knowledge uploads must use a staged Action file under _uploads/")
    if not isinstance(metadata, dict):
        raise ValueError("Knowledge upload metadata must be an object")
    key = str(idempotency_key or "").strip()
    if not key or len(key) > 200:
        raise ValueError("Knowledge upload requires an idempotency key of at most 200 characters")
    with source.open("rb") as stream:
        response = requests.post(
            base + "/upload",
            params={"wait": "true" if wait else "false"},
            files={"files": (source.name, stream)},
            data={"metadata": json.dumps(metadata, ensure_ascii=False)},
            headers={"Accept-Language": os.environ.get("ONTOMATO_LANGUAGE", "en"),
                     "Idempotency-Key": key, "tk": local_token},
            timeout=120,
            allow_redirects=False,
        )
    if not response.ok:
        raise RuntimeError("Knowledge upload failed (%s): %s" % (response.status_code, response.text))
    result = response.json()
    if result.get("error") or result.get("success") is False:
        raise RuntimeError(str(result.get("error") or result.get("message")))
    return result


def knowledge_bind_attribute(class_name, object_id, attribute_name, document_id, space_id):
    """Link an existing knowledge document to one object-instance attribute.

    The host checks the caller's access to the object, attribute, document and
    knowledge space. The document must already exist in ``space_id``. Action
    trials return a simulated binding without writing to a live space.
    """
    return _knowledge_json("/attribute-documents/bind", {
        "class_name": _knowledge_identifier(class_name, "class_name"),
        "object_id": _knowledge_identifier(object_id, "object_id"),
        "attribute_name": _knowledge_identifier(attribute_name, "attribute_name"),
        "document_id": _knowledge_identifier(document_id, "document_id"),
        "space_id": _knowledge_identifier(space_id, "space_id"),
    })


def knowledge_append_attribute(class_name, object_id, attribute_name, section_title, content, idempotency_key, wait=False):
    """Append a Markdown section to the document linked to one object-instance attribute.

    The host resolves the existing binding, reads the active Markdown or text
    version, appends ``section_title`` and ``content`` as a new version, and
    enforces object, field, knowledge-space and revision checks. Keep
    ``idempotency_key`` stable across retries. The default returns the
    background ingestion receipt; pass ``wait=True`` to wait for publication.
    Action trials return a simulated receipt without writing to a live space.
    """
    if not isinstance(wait, bool):
        raise ValueError("wait must be a boolean")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("content must be a nonempty string")
    content = content.strip()
    if len(content) > 20000:
        raise ValueError("content must be at most 20000 characters")
    return _knowledge_json("/attribute-documents/append", {
        "class_name": _knowledge_identifier(class_name, "class_name"),
        "object_id": _knowledge_identifier(object_id, "object_id"),
        "attribute_name": _knowledge_identifier(attribute_name, "attribute_name"),
        "section_title": _knowledge_identifier(section_title, "section_title", 300),
        "content": content,
    }, idempotency_key=_knowledge_identifier(idempotency_key, "idempotency_key"), wait=wait)


def praxis_list_runs(status=None, limit=None, target_class=None, target_id=None):
    """List Run summaries visible through the product Praxis entry.

    Use target_class and target_id together to find Runs bound to one business
    object before retrying a create. This endpoint returns summaries, not full
    Runs, so call praxis_get_run() when steps or other RunRecord fields are needed.

    Returns:
        list: RunSummary objects with id, templateRef, status, requester,
            createdAt and updatedAt.
    """
    query = {}
    if status is not None:
        query["status"] = status
    if limit is not None:
        query["limit"] = limit
    if (target_class is None) != (target_id is None):
        raise ValueError("target_class and target_id must be supplied together")
    if target_class is not None:
        query["targetClass"] = target_class
        query["targetId"] = target_id
    return _praxis_call("GET", "/runs", query=query)


def praxis_get_run(run_id):
    """Read one complete RunRecord.

    Returns:
        dict: RunRecord with id, status, requester, actsOn, model, nodes,
            workItems, transitions, compatibility steps and events.
    """
    return _praxis_call("GET", "/runs/" + quote(str(run_id), safe=""))


def praxis_start_run(
    workflow_id,
    inputs=None,
    assignments=None,
    acts_on=None,
    goal_text=None,
    auto=True,
    variables=None,
    items=None,
    outcomes=None,
):
    """Start a workflow Run as the signed-in caller.

    Args:
        workflow_id: Workflow identifier accepted by Praxis.
        inputs: Optional mapping from canonical node id (or compatibility
            template step id) to that node's parameter object.
        assignments: Optional mapping from the same node key to a
            candidate.principal returned by praxis_step_candidates(). The value
            is normally loginCode; do not substitute an arbitrary member id.
        acts_on: Optional list of business targets, for example
            [{"targetClass": "school_task", "targetId": "task-1"}].
        goal_text: Optional human-readable Run goal.
        auto: When true, advance the new Run immediately. When false, keep it
            pending until praxis_tick_run() is called.
        variables: Optional Run variables used by guards and Action input bindings.
        items: Optional input rows for actor.expansion.kind="items".
        outcomes: Optional upstream outcomes for actor.expansion.kind="outcomes".

    Returns:
        dict: The complete RunRecord. When auto is true this is the Run after
            the first tick.
    """
    requester = identity.get("loginCode")
    if not requester:
        raise RuntimeError("The Action execution has no caller loginCode")
    body = {
        "workflowId": workflow_id,
        "requester": requester,
        "auto": auto,
    }
    if inputs is not None:
        body["inputs"] = inputs
    if assignments is not None:
        body["assignments"] = assignments
    if acts_on is not None:
        body["actsOn"] = acts_on
    if goal_text is not None:
        body["goalText"] = goal_text
    if variables is not None:
        body["variables"] = variables
    if items is not None:
        body["items"] = items
    if outcomes is not None:
        body["outcomes"] = outcomes
    return _praxis_call("POST", "/runs", body=body)


def praxis_tick_run(run_id):
    """Advance a Run once as the signed-in caller.

    Returns:
        dict: The complete RunRecord after the tick.
    """
    return _praxis_call("POST", "/runs/" + quote(str(run_id), safe="") + "/tick", body={})


def praxis_bind_run(run_id, target_class, target_id):
    """Bind a Run to its business object as the signed-in requester.

    Returns:
        dict: The complete RunRecord with the additional act-on target.
    """
    return _praxis_call(
        "POST",
        "/runs/" + quote(str(run_id), safe="") + "/acts-on",
        body={"targetClass": target_class, "targetId": target_id},
    )


def praxis_assign_step(step_id, principal=None, assigned_by=None):
    """Legacy compatibility: pin or clear a fixed human step.

    Pass a candidate.principal value from praxis_step_candidates() to pin the
    step, or None to return it to its eligible pool. assigned_by is normally
    omitted: the service records the signed-in caller as the assigner.

    Returns:
        dict: The complete RunRecord after the assignment change.
    """
    return _praxis_call(
        "POST",
        "/steps/" + quote(str(step_id), safe="") + "/assign",
        body={
            "principal": principal,
            "assignedBy": assigned_by or identity.get("loginCode"),
        },
    )


def praxis_decide_step(step_id, verdict, comment=None):
    """Legacy compatibility: approve or reject a waiting fixed step.

    Args:
        step_id: Run-time step id, not the template stepRef.
        verdict: "approve" or "reject".
        comment: Optional decision comment.

    Returns:
        dict: The complete RunRecord after the decision and subsequent tick.
    """
    if verdict not in ("approve", "reject"):
        raise ValueError("verdict must be 'approve' or 'reject'")
    return _praxis_call(
        "POST",
        "/steps/" + quote(str(step_id), safe="") + "/decide",
        body={
            "decider": identity.get("loginCode"),
            "verdict": verdict,
            "comment": comment,
        },
    )


def praxis_inbox(assignee=None):
    """Read the signed-in caller's Praxis inbox.

    Args:
        assignee: Optional principal matching the signed-in caller; defaults
            to the caller's loginCode. Querying another user is rejected.

    Returns:
        list: WorkItem, agentQuestion and legacy fixed-step items. Prefer items
            with runId + workItemId.
    """
    return _praxis_call(
        "GET",
        "/inbox",
        query={"assignee": assignee or identity.get("loginCode")},
    )


def praxis_list_work_items(run_id, status=None):
    """List canonical WorkItems from one Run.

    Args:
        run_id: Praxis Run ID.
        status: Optional WorkItem status such as available, assigned,
            waiting_input, completed or cancelled.

    Returns:
        list: WorkItem records filtered by status when supplied.
    """
    items = praxis_get_run(run_id).get("workItems") or []
    return [item for item in items if status is None or item.get("status") == status]


def praxis_get_work_item(run_id, work_item_id):
    """Read one canonical WorkItem from a Run."""
    for item in praxis_get_run(run_id).get("workItems") or []:
        if str(item.get("id")) == str(work_item_id):
            return item
    raise RuntimeError("Praxis WorkItem not found: " + str(work_item_id))


def praxis_assign_work_item(run_id, work_item_id, principal, assigned_by=None):
    """Assign a canonical WorkItem to an eligible principal."""
    return _praxis_call(
        "POST",
        "/runs/" + quote(str(run_id), safe="")
        + "/work-items/" + quote(str(work_item_id), safe="") + "/assign",
        body={
            "principal": principal,
            "assignedBy": assigned_by or identity.get("loginCode"),
        },
    )


def praxis_decide_work_item(run_id, work_item_id, verdict, comment=None):
    """Approve or reject one canonical WorkItem as the signed-in caller."""
    if verdict not in ("approve", "reject"):
        raise ValueError("verdict must be 'approve' or 'reject'")
    return _praxis_call(
        "POST",
        "/runs/" + quote(str(run_id), safe="")
        + "/work-items/" + quote(str(work_item_id), safe="") + "/decide",
        body={
            "decider": identity.get("loginCode"),
            "verdict": verdict,
            "comment": comment,
        },
    )


def praxis_answer_work_item(run_id, work_item_id, message, selected_option=None):
    """Answer an Agent question on a waiting_input WorkItem."""
    body = {"message": message}
    if selected_option is not None:
        body["selectedOption"] = selected_option
    return _praxis_call(
        "POST",
        "/runs/" + quote(str(run_id), safe="")
        + "/work-items/" + quote(str(work_item_id), safe="") + "/answer",
        body=body,
    )


def praxis_subjects(role=None):
    """Read workflow subjects in the current domain.

    Args:
        role: Optional role code. Without it, return every published subject.

    Returns:
        dict: CandidateReport with roleCode, candidates, degraded and fallback.
            Each candidate has principal, displayName and roleIds.
    """
    query = {"role": role} if role is not None else None
    return _praxis_call("GET", "/subjects", query=query)


def praxis_step_candidates(step_id):
    """Read the eligible candidates for one run-time step.

    Returns:
        dict: CandidateReport fields plus stepId, stepRef, assignee and
            assignedTo. Each candidate has principal and displayName.
    """
    return _praxis_call("GET", "/steps/" + quote(str(step_id), safe="") + "/candidates")


def praxis_case(run_id):
    """Read a Run's CaseRecord.

    Returns:
        dict: CaseRecord with id, runId, workflowId, formSchema, payload,
            status, currentStep, requester, assignee, actsOnRefs, createdAt and
            updatedAt.
    """
    return _praxis_call("GET", "/runs/" + quote(str(run_id), safe="") + "/case")


def praxis_case_submit(run_id, payload):
    """Submit Case payload as the signed-in requester.

    Returns:
        dict: The updated CaseRecord.
    """
    return _praxis_call(
        "POST",
        "/runs/" + quote(str(run_id), safe="") + "/case/submit",
        body={"payload": payload},
    )


def praxis_case_fill(run_id, payload):
    """Fill Case payload as the signed-in current assignee.

    Returns:
        dict: The updated CaseRecord.
    """
    return _praxis_call(
        "POST",
        "/runs/" + quote(str(run_id), safe="") + "/case/fill",
        body={"payload": payload},
    )


def praxis_case_close(run_id):
    """Close a Case as the signed-in caller.

    Returns:
        dict: The updated CaseRecord.
    """
    return _praxis_call("POST", "/runs/" + quote(str(run_id), safe="") + "/case/close", body={})


def query(dsl):
    """Execute one non-empty ontology DSL object against the current execution target.

    Returns one result table as a list of rows. A truncated response also
    records its row limit and hint in query-status.json.
    """
    if not isinstance(dsl, dict) or len(dsl) == 0:
        raise ValueError("Expected a single non-empty DSL object")
    return _query_rows(_call("/ontology/query/execute-dsl", {"dsl": dsl}))


def _query_rows(result):
    data = result.get("data")
    if (not isinstance(data, list) or len(data) != 1
            or not isinstance(data[0], dict) or not isinstance(data[0].get("answer"), list)
            or not all(isinstance(row, dict) for row in data[0]["answer"])):
        raise RuntimeError("Invalid ontology DSL result")
    datum = data[0]
    if datum.get("truncated") is True:
        marker = {key: datum[key] for key in ("truncated", "rowLimit", "truncationHint")}
        if not isinstance(marker["rowLimit"], int) or marker["rowLimit"] <= 0 or not marker["truncationHint"]:
            raise RuntimeError("Invalid partial-query marker")
        if _status.read_text(encoding="utf-8") == "{}":
            _status.write_text(json.dumps(marker, ensure_ascii=False), encoding="utf-8")
    return datum["answer"]


def write_operation(operation, **arguments):
    """Low-level writeFunctionOperation dispatcher; prefer the named helpers."""
    if operation not in ("insert", "update", "delete", "createEdge", "deleteEdge", "appendVector", "updateVector", "deleteVector", "callInterface"):
        raise ValueError("Unsupported write operation")
    return _call("/writeFunctionOperation/" + operation, arguments)


def callInterface(interface_key, action_key, class_name, object_key=None, arguments=None):
    """Invoke one concrete Action through an Interface action contract.

    The platform resolves interface_key + action_key + class_name to the Action
    mapped by the concrete class and runs it with the same caller, domain and
    sandbox/trial target. The nested Action keeps its own permissions,
    preconditions, publication state and frozen write scope.
    The runtime callback bridge preserves the host-bound caller credential
    without exposing it to the Action program.

    Args:
        interface_key: Interface name from the ontology model.
        action_key: actionDef name declared by the Interface.
        class_name: concrete implementation class name; required.
        object_key: concrete object key, or None when creating a new object.
            Acceptance of None is decided by the mapped Action's Python logic.
        arguments: dict of the remaining named parameters declared by the
            Interface action. It must match the mapped Action's parameter names
            and types exactly; missing parameters may be supplied as None.

    Returns:
        dict: The mapped Action execution data. It contains "result" (the
        original JSON string), "affects" and "spendTime"; when "result" carries
        an "answer", that value is also exposed as "answer" for convenience.
    """
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ValueError("arguments must be a dict")
    if "objectKey" in arguments:
        raise ValueError("objectKey must be passed as object_key, not inside arguments")
    response = write_operation(
        "callInterface",
        interfaceKey=interface_key,
        actionKey=action_key,
        className=class_name,
        objectKey=object_key,
        arguments=arguments,
    )
    data = response.get("data")
    if isinstance(data, dict) and isinstance(data.get("result"), str):
        try:
            parsed = json.loads(data["result"])
            if isinstance(parsed, dict) and "answer" in parsed:
                data["answer"] = parsed["answer"]
        except ValueError:
            pass
    return data


def insert(className, objs):
    """Insert objects into one class.

    Args:
        className: full class name from the object class list.
        objs: list of object dictionaries. Each must have a unique id or
            primary key. Vector attributes are rejected here; use
            appendVector for vector files.
    """
    return write_operation("insert", className=className, objs=objs)


def update(className, setValues, where):
    """Update objects in one class.

    where must be a condition object, never a list. Unconditional full-table
    updates and deletes are rejected.

    Args:
        className: full class name.
        setValues: attribute values to change. Must not include vector
            attributes; use updateVector for vector files.
        where: filter for the objects to update. A single condition is
            {"field": "...", "operator": "...", "value": ...}; operators are
            =, !=, >, >=, <, <=, between, like, in, is, is not. Multiple
            conditions use {"operator": "logic", "and": [...]} or
            {"operator": "logic", "or": [...]}; logic blocks can nest.
    """
    return write_operation("update", className=className, setValues=setValues, where=where)


def delete(className, where):
    """Delete objects from one class.

    where must be a condition object, never a list. Unconditional full-table
    deletes and updates are rejected.

    Args:
        className: full class name.
        where: filter for the objects to delete. Shape is the same as the
            `where` argument of `update`.
    """
    return write_operation("delete", className=className, where=where)


def createEdge(relationName, sourceClassName, sourceObjId, targetClassName, targetObjId):
    """Create a relation edge between two existing objects.

    Args:
        relationName: relation name from the relationship definition.
        sourceClassName: full class name of the source object.
        sourceObjId: id of the source object.
        targetClassName: full class name of the target object.
        targetObjId: id of the target object.
    """
    return write_operation("createEdge", relationName=relationName, sourceClassName=sourceClassName,
                           sourceObjId=sourceObjId, targetClassName=targetClassName, targetObjId=targetObjId)


def deleteEdge(relationName, sourceClassName, sourceObjId, targetClassName, targetObjId):
    """Delete a relation edge between two existing objects.

    Args:
        relationName: relation name from the relationship definition.
        sourceClassName: full class name of the source object.
        sourceObjId: id of the source object.
        targetClassName: full class name of the target object.
        targetObjId: id of the target object.
    """
    return write_operation("deleteEdge", relationName=relationName, sourceClassName=sourceClassName,
                           sourceObjId=sourceObjId, targetClassName=targetClassName, targetObjId=targetObjId)


class VectorFileTooLarge(RuntimeError):
    """The selected attachment cannot fit in the current execution."""


def _remaining_address_space():
    import sys

    # The Linux worker sets RLIMIT_AS. Its page count includes previously returned attachments.
    if sys.platform == "linux":
        import resource
        limit = resource.getrlimit(resource.RLIMIT_AS)[0]
        if limit != resource.RLIM_INFINITY:
            pages = int(Path("/proc/self/statm").read_text().split()[0])
            return limit - pages * os.sysconf("SC_PAGE_SIZE")
    return None


def readVectorFile(className, attrName, objectId, fileId) -> bytes:
    """Read one attached original as bytes under this execution's row and detail permissions.

    Args:
        className: Class owning the object.
        attrName: Enabled vector attribute on the object.
        objectId: Object primary key.
        fileId: Last segment of the selected attachment path, including its stored suffix.
            Do not pass a URL or directory. Select the attachment explicitly even for a single file.
    """
    body = dict(className=className, attrName=attrName, objectId=objectId, fileId=fileId)
    with _request("/internal/ontology/query/vector-attachment", body, stream=True) as response:
        size = int(response.headers["X-Ontomato-File-Bytes"])
        remaining = _remaining_address_space()
        if remaining is not None and size > remaining:
            raise VectorFileTooLarge("This attachment exceeds the memory available for this execution.")
        try:
            # CPython shares the backing bytes with getvalue(). Allocate once before reading
            # so a chunked response never needs a second file-sized buffer for a join.
            with io.BytesIO(bytes(size)) as data:
                for chunk in response.iter_content(io.DEFAULT_BUFFER_SIZE):
                    data.write(chunk)
                if data.tell() != size:
                    raise RuntimeError("Incomplete attachment response")
                return data.getvalue()
        except MemoryError as error:
            raise VectorFileTooLarge("This attachment exceeds the memory available for this execution.") from error


def appendVector(className, attrName, objectId, text, fileBase64=None, fileName="document.txt"):
    """Append one vector file to a vector attribute of an existing object.

    Args:
        className: class that owns the vector attribute.
        attrName: vector attribute name.
        objectId: id of the target object.
        text: content used to generate the embedding.
        fileBase64: optional base64 file bytes. With None, the nonempty text
            is explicitly stored as a UTF-8 text attachment. text is required
            even when fileBase64 is supplied. Invalid input fails before writes.
        fileName: optional file name.
    """
    return write_operation("appendVector", className=className, attrName=attrName, objectId=objectId,
                           text=text, fileBase64=fileBase64, fileName=fileName)


def updateVector(className, attrName, objectId, fileId, text, fileBase64=None):
    """Replace one vector file attached to an object's vector attribute.

    Args:
        className: class that owns the vector attribute.
        attrName: vector attribute name.
        objectId: id of the target object.
        fileId: existing vector file id (the last path segment).
        text: new content used to generate the embedding.
        fileBase64: optional base64 file bytes. With None, the nonempty text
            is explicitly stored as a UTF-8 text attachment. text is required
            even when fileBase64 is supplied. Invalid input fails before writes.
    """
    return write_operation("updateVector", className=className, attrName=attrName, objectId=objectId,
                           fileId=fileId, text=text, fileBase64=fileBase64)


def deleteVector(className, attrName, objectId, fileId):
    """Delete one vector file attached to an object's vector attribute.

    Args:
        className: class that owns the vector attribute.
        attrName: vector attribute name.
        objectId: id of the target object.
        fileId: existing vector file id (the last path segment).
    """
    return write_operation("deleteVector", className=className, attrName=attrName, objectId=objectId, fileId=fileId)
