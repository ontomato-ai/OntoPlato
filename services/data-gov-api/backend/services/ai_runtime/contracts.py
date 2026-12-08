"""AI runtime entry contracts."""

import re
from collections.abc import Mapping
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from services.ai_runtime.knowledge_scope import (
    PROJECT_CURATION,
    curation_reason_from_user_input,
    resolve_knowledge_scope,
    scope_authorized,
)


DATASOURCE_INGESTION_ACTIONS = frozenset(
    {
        "ingest_datasources",
        "ingest_uploaded_file_datasources",
    }
)
DATASOURCE_INGESTION_TASK_FAMILY = "datasource_ingestion"
# 非结构化文档上传走 staging 抽取（SSO 分支 2070bb12/7d933f65 设计）：
# 不预创建知识提取 job，不伪造 datasource_id，由 create_staging 返回真实 ID。
UNSTRUCTURED_DOCUMENT_EXTRACTION_TASK_FAMILY = "unstructured_document_extraction"
DATASOURCE_INGESTION_EXPECTED_OUTCOME = (
    "datasource_ready_knowledge_extraction_persisted_quality_optional"
)
LEGACY_DATASOURCE_INGESTION_EXPECTED_OUTCOMES = frozenset(
    {
        "datasource_ready_quality_assessed_knowledge_extraction_persisted",
        DATASOURCE_INGESTION_EXPECTED_OUTCOME,
    }
)
DATASOURCE_INGESTION_SKILL_KEYS = (
    "ai_schema_recognition",
    "knowledge_extraction",
)
DATASOURCE_QUALITY_DIMENSION_KEYS = frozenset(
    {
        "completeness",
        "accuracy",
        "consistency",
        "uniqueness",
        "validity",
        "identifiability",
    }
)


def is_datasource_ingestion_task(
    *,
    action: Any = None,
    structured_input: Mapping[str, Any] | None = None,
) -> bool:
    """Recognize the governed ingestion contract independently of connector type."""

    structured = dict(structured_input or {})
    params = structured.get("params")
    params = params if isinstance(params, Mapping) else {}
    resolved_action = str(
        action or structured.get("action") or params.get("action") or ""
    ).strip()
    task_family = str(
        structured.get("task_family") or params.get("task_family") or ""
    ).strip()
    expected_outcome = str(
        structured.get("expected_outcome") or params.get("expected_outcome") or ""
    ).strip()
    if resolved_action:
        return resolved_action in DATASOURCE_INGESTION_ACTIONS
    return bool(
        task_family
        in {
            DATASOURCE_INGESTION_TASK_FAMILY,
            UNSTRUCTURED_DOCUMENT_EXTRACTION_TASK_FAMILY,
        }
        or expected_outcome in LEGACY_DATASOURCE_INGESTION_EXPECTED_OUTCOMES
    )


class EntryEvent(BaseModel):
    entry_id: str
    conversation_id: str
    source_message_id: str | None = None
    project_id: int | None = None
    user_id: int | None = None
    source: Literal["workbench", "page_action", "system_trigger", "file_trigger", "scheduled_task"]
    module: str = "general_ai"
    stage: str | None = None
    action: str | None = None
    content: str = ""
    user_input: str = ""
    structured_input: dict[str, Any] = Field(default_factory=dict)
    page_context: dict[str, Any] = Field(default_factory=dict)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    runtime_options: dict[str, Any] = Field(default_factory=dict)
    knowledge_scope: str = "source_incremental"
    knowledge_scope_authorized: bool = False

    def model_post_init(self, __context: Any) -> None:
        if not self.source_message_id:
            self.source_message_id = self.entry_id
        if not self.content and self.user_input:
            self.content = self.user_input
        if not self.user_input and self.content:
            self.user_input = self.content


class EntryProjectScopeMismatchError(ValueError):
    """Raised when client evidence attempts to override conversation project scope."""


class EntryEventBuilder:
    @staticmethod
    def assert_project_scope(*, conversation, execution_context: Any) -> int | None:
        conversation_project_id = _coerce_int(_read_attr(conversation, "project_id"))
        context = _as_mapping(execution_context)
        page_context = _as_mapping(
            context.get("page_context") or context.get("pageContext")
        )
        requested_project_ids: set[int] = set()
        for container in (context, page_context):
            for key in ("project_id", "projectId"):
                candidate = _coerce_int(container.get(key))
                if candidate is not None:
                    requested_project_ids.add(candidate)
            route_path = str(container.get("route_path") or container.get("routePath") or "")
            route_match = re.search(r"/project/(\d+)(?:/|\?|$)", route_path)
            if route_match:
                requested_project_ids.add(int(route_match.group(1)))
        if requested_project_ids and (
            conversation_project_id is None
            or requested_project_ids != {conversation_project_id}
        ):
            requested = ", ".join(str(value) for value in sorted(requested_project_ids))
            raise EntryProjectScopeMismatchError(
                f"conversation project {conversation_project_id} does not match request project {requested}"
            )
        return conversation_project_id

    @staticmethod
    def from_stream_request(
        *,
        conversation,
        user,
        request,
        message_content: str,
    ) -> EntryEvent:
        execution_context = _as_mapping(_read_attr(request, "execution_context"))
        authoritative_project_id = EntryEventBuilder.assert_project_scope(
            conversation=conversation,
            execution_context=execution_context,
        )
        action = execution_context.get("action")
        source = _resolve_source(execution_context)
        structured_input = _build_structured_input(execution_context=execution_context)
        page_context = _as_mapping(
            execution_context.get("page_context")
            or execution_context.get("pageContext")
            or _page_context_from_execution_context(execution_context)
        )
        _enrich_structured_input_from_page_context(structured_input, page_context)
        attachments = _normalize_attachments(execution_context)
        module = _resolve_entry_module(
            structured_input=structured_input,
            conversation=conversation,
            source=source,
        )
        page_context = _normalize_page_context_for_entry(page_context, entry_module=module)
        for container in (structured_input, page_context):
            if "project_id" in container or "projectId" in container:
                container["project_id"] = authoritative_project_id
                container.pop("projectId", None)
        for key in ("page_context", "pageContext"):
            embedded_page_context = structured_input.get(key)
            if isinstance(embedded_page_context, dict):
                if "project_id" in embedded_page_context or "projectId" in embedded_page_context:
                    embedded_page_context["project_id"] = authoritative_project_id
                    embedded_page_context.pop("projectId", None)

        runtime_options = _as_mapping(execution_context.get("runtime_options") or {})
        knowledge_scope = resolve_knowledge_scope(
            runtime_options=runtime_options,
            structured_input=structured_input,
            user_input=message_content or "",
        )
        if knowledge_scope == PROJECT_CURATION:
            runtime_options = dict(runtime_options)
            runtime_options["curation_reason"] = curation_reason_from_user_input(
                message_content or ""
            )

        return EntryEvent(
            entry_id=f"evt_{uuid4().hex[:12]}",
            conversation_id=str(_read_attr(conversation, "conversation_id") or ""),
            source_message_id=str(_read_attr(request, "message_id") or "").strip() or None,
            project_id=authoritative_project_id,
            user_id=_coerce_int(_read_attr(user, "id")),
            source=source,
            module=module,
            stage=(
                structured_input.get("stage")
                or _read_attr(conversation, "stage")
            ),
            action=str(action) if action else None,
            content=message_content or "",
            user_input=message_content or "",
            structured_input=structured_input,
            page_context=page_context,
            attachments=attachments,
            runtime_options=runtime_options,
            knowledge_scope=knowledge_scope,
            knowledge_scope_authorized=scope_authorized(knowledge_scope),
        )


def _build_structured_input(
    *,
    execution_context: dict[str, Any],
) -> dict[str, Any]:
    return dict(execution_context)


def _page_context_from_execution_context(execution_context: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "module": "module",
        "route_name": "route_name",
        "routeName": "routeName",
        "route_path": "route_path",
        "routePath": "routePath",
        "project_id": "projectId",
        "projectId": "projectId",
        "entity_type": "entity_type",
        "entityType": "entityType",
        "entity_id": "entity_id",
        "entityId": "entityId",
        "selection": "selection",
        "runtime_summary": "runtimeSummary",
        "runtimeSummary": "runtimeSummary",
        "filters": "filters",
        "summary": "summary",
    }
    context: dict[str, Any] = {}
    for source_key, target_key in keys.items():
        if source_key in execution_context and execution_context.get(source_key) is not None:
            context[target_key] = execution_context.get(source_key)
    return context


_GENERIC_CONVERSATION_MODULES = {
    "",
    "general_ai",
    "global_ai_workbench",
    "ai_runtime",
    "project_workbench",
}


def _normalize_page_context_for_entry(page_context: dict[str, Any], *, entry_module: str) -> dict[str, Any]:
    """Treat the project workbench route as a container, not an ontology task."""
    if not page_context:
        return {}
    normalized = dict(page_context)
    route_path = str(
        normalized.get("route_path")
        or normalized.get("routePath")
        or ""
    )
    route_name = str(
        normalized.get("route_name")
        or normalized.get("routeName")
        or ""
    )
    module = str(normalized.get("module") or "").strip()
    is_project_workbench = route_name == "project-workbench" or "/workbench" in route_path
    if is_project_workbench:
        selection = normalized.get("selection") if isinstance(normalized.get("selection"), dict) else {}
        normalized.setdefault("page_module", module or "project_workbench")
        normalized["module"] = "project_workbench"
        normalized["surface"] = "data_governance_workbench"
        active_view = str(selection.get("active_view") or normalized.get("active_view") or "").strip()
        active_rail_tab = str(selection.get("active_rail_tab") or normalized.get("active_rail_tab") or "").strip()
        if active_rail_tab:
            normalized["active_rail_tab"] = active_rail_tab
        if active_view:
            normalized["active_view"] = active_view
        elif "view=ontology" in route_path:
            normalized["active_view"] = "ontology_canvas"
        summary = str(normalized.get("summary") or "")
        if "项目工作台" in summary or not summary:
            normalized["summary"] = "当前位于「数治工作台」页面"
    if entry_module and entry_module not in _GENERIC_CONVERSATION_MODULES:
        normalized["task_module"] = entry_module
    return normalized


def _resolve_entry_module(
    *,
    structured_input: dict[str, Any],
    conversation: Any,
    source: str,
) -> str:
    conversation_module = str(_read_attr(conversation, "module") or "").strip()
    requested_module = str(structured_input.get("module") or "").strip()
    if (
        source == "workbench"
        and conversation_module
        and conversation_module not in _GENERIC_CONVERSATION_MODULES
        and requested_module
        and requested_module != conversation_module
    ):
        structured_input.setdefault("page_module", requested_module)
        structured_input["module"] = conversation_module
        return conversation_module
    return requested_module or conversation_module or "general_ai"


def _enrich_structured_input_from_page_context(
    structured_input: dict[str, Any],
    page_context: dict[str, Any],
) -> None:
    if structured_input.get("datasource_id") or structured_input.get("data_source_id"):
        return
    candidates = [
        structured_input.get("entity_id") if str(structured_input.get("entity_type") or "").lower() in {"data_source", "datasource", "source"} else None,
        page_context.get("entity_id") if str(page_context.get("entity_type") or "").lower() in {"data_source", "datasource", "source"} else None,
        _read_nested(page_context, "selection", "datasource_id"),
        _read_nested(page_context, "selection", "data_source_id"),
        _read_nested(page_context, "runtime_summary", "datasource_id"),
        _read_nested(page_context, "runtime_summary", "data_source_id"),
        _read_nested(page_context, "filters", "datasource_id"),
        _read_nested(page_context, "filters", "data_source_id"),
        _datasource_id_from_route(page_context.get("route_path") or structured_input.get("route_path")),
    ]
    for candidate in candidates:
        value = _coerce_int(candidate)
        if value is not None:
            structured_input["datasource_id"] = value
            structured_input["data_source_id"] = value
            return


def _read_nested(payload: dict[str, Any], parent_key: str, child_key: str) -> Any:
    parent = payload.get(parent_key)
    if not isinstance(parent, dict):
        return None
    return parent.get(child_key)


def _datasource_id_from_route(route_path: Any) -> int | None:
    match = re.search(r"/data-access/(\d+)(?:[/?#]|$)", str(route_path or ""))
    if not match:
        return None
    return _coerce_int(match.group(1))


def _resolve_source(
    execution_context: dict[str, Any],
) -> Literal["workbench", "page_action", "system_trigger", "file_trigger", "scheduled_task"]:
    if execution_context.get("source") == "scheduled_task":
        return "scheduled_task"
    if _has_attachments(execution_context) or execution_context.get("source") == "file_trigger":
        return "file_trigger"
    if execution_context.get("source") == "page_action" or execution_context.get("action"):
        return "page_action"
    if execution_context.get("source") == "system_trigger":
        return "system_trigger"
    return "workbench"


def _normalize_attachments(execution_context: dict[str, Any]) -> list[dict[str, Any]]:
    raw_attachments = execution_context.get("attachments") or []
    if not isinstance(raw_attachments, list):
        return []

    normalized: list[dict[str, Any]] = []
    for item in raw_attachments:
        attachment = _as_mapping(item)
        normalized_item = {
            "attachment_id": attachment.get("attachment_id"),
            "file_id": attachment.get("file_id"),
            "object_key": attachment.get("object_key"),
            "file_path": attachment.get("file_path"),
            "workspace_path": attachment.get("workspace_path"),
            "file_name": attachment.get("file_name"),
        }
        normalized.append(
            {key: value for key, value in normalized_item.items() if value is not None}
        )
    return normalized


def _has_attachments(execution_context: dict[str, Any]) -> bool:
    return bool(
        execution_context.get("attachments")
        or execution_context.get("attachment_id")
        or execution_context.get("attachment_ids")
        or execution_context.get("object_key")
    )


def _as_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, BaseModel):
        return value.model_dump()
    if hasattr(value, "__dict__"):
        return {
            key: item
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return {}


def _read_attr(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _read_value(mapping: dict[str, Any], key: str, default: Any = None) -> Any:
    return mapping.get(key, default)


def _append_unique(keys: list[str], key: Any) -> None:
    if not key:
        return
    value = str(key)
    if value not in keys:
        keys.append(value)


def _coerce_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
