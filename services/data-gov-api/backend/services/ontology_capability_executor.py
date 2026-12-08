"""Execute persisted ontology Action / Function bindings through ``http_api``.

The module is deliberately vendor-neutral.  A capability stores a provider
identity and a constrained HTTP operation; credentials stay in the project's
encrypted datasource secret and the Harness only supplies typed inputs.
"""
from __future__ import annotations

import copy
import hashlib
import logging
import re
import time
from typing import Any, Mapping
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from sqlalchemy import select

from app.models import (
    DataSource,
    OntologyAction,
    OntologyEntity,
    OntologyFunction,
    OntologyFunctionVersion,
    OntologyRevision,
    User,
)
from app.services.authz import AuthorizationService
from services.api_sources.http_runtime import HttpRequestDefinition, HttpRuntimeError
from services.api_sources.definitions import render_runtime_templates
from services.connectors.http_api import HttpApiConnector
from services.datasource_secret_service import hydrate_datasource_config
from services.tools.tool_result import build_tool_result
from services.ontology_function_runtime import execute_function_source, normalize_capability_policy
from services.ontology_function_version_service import (
    build_function_execution_context,
    function_version_matches_capability,
)
from services.ontology_manager_service import (
    ManagerServiceError,
    OntologyManagerService,
    build_capability_invocation_record,
    ensure_release_contains_capability,
    validate_explicit_version_id,
)


_PROVIDER_KEY = re.compile(r"^[a-z][a-z0-9_]{2,99}$")
_ALLOWED_FUNCTION_METHODS = {"GET"}
_ALLOWED_ACTION_METHODS = {"POST", "PUT", "PATCH"}
_FORBIDDEN_HEADER_NAMES = {
    "authorization",
    "cookie",
    "host",
    "proxy-authorization",
    "x-api-key",
}
_ACTIVE_STATUSES = {"active", "published", "ready"}
_PATH_TEMPLATE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")
_PATH_UNSAFE_ESCAPES = re.compile(r"%(?:2f|2F|5c|5C|2e|2E)")
logger = logging.getLogger(__name__)


class CapabilityExecutionError(RuntimeError):
    """A deterministic, user-readable capability execution failure."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.retryable = bool(retryable)


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _lookup(values: Mapping[str, Any], path: str) -> Any:
    current: Any = values
    for part in str(path or "").strip(".").split("."):
        if not part:
            continue
        if not isinstance(current, Mapping) or part not in current:
            raise KeyError(path)
        current = current[part]
    return current


def _validate_operation_path(path: Any, *, allow_templates: bool = True) -> str:
    """Validate a relative operation path before it reaches ``urljoin``.

    ``urljoin`` intentionally normalizes ``..`` segments.  That behavior is
    useful for browser URLs but unsafe for a persisted business binding: a
    user-provided record id must never be able to escape the declared API
    resource.  Query strings and fragments are separate declarative fields.
    """

    text = str(path or "").strip()
    if not text or not text.startswith("/") or text.startswith("//"):
        raise ValueError("本体能力绑定 path 必须是相对路径")
    if any(ord(char) < 0x20 for char in text) or "\\" in text:
        raise ValueError("本体能力绑定 path 包含不安全字符")
    if "?" in text or "#" in text:
        raise ValueError("本体能力绑定 path 不得包含 query 或 fragment")
    if _PATH_UNSAFE_ESCAPES.search(text):
        raise ValueError("本体能力绑定 path 不得包含编码后的路径分隔符或点段")
    if not allow_templates and "{{" in text:
        raise ValueError("本体能力绑定 path 模板变量未解析")
    for segment in text.split("/"):
        if segment in {".", ".."}:
            raise ValueError("本体能力绑定 path 不得包含点段")
    return text


def _validate_rendered_path(path: str, variables: Mapping[str, Any]) -> str:
    """Validate a rendered path and constrain values substituted in segments."""

    raw = str(path or "")
    for match in _PATH_TEMPLATE.finditer(raw):
        try:
            value = _lookup(variables, match.group(1))
        except KeyError as exc:
            raise ValueError(f"本体能力输入缺失: {match.group(1)}") from exc
        if isinstance(value, (Mapping, list, tuple, set)):
            raise ValueError(f"本体能力 path 参数必须是标量: {match.group(1)}")
        rendered_value = str(value if value is not None else "")
        if any(char in rendered_value for char in ("/", "\\", "?", "#")):
            raise ValueError(f"本体能力 path 参数包含不安全字符: {match.group(1)}")
    return _validate_operation_path(raw, allow_templates=False)


def _record_path(value: Any) -> str | tuple[str, ...] | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        paths = tuple(str(item).strip() for item in value if str(item).strip())
        if not paths:
            raise ValueError("响应 record_path 不能为空")
        return paths
    text = str(value).strip()
    if not text:
        return None
    return text


def _validate_json_schema(
    schema: Any,
    value: Any,
    *,
    label: str,
    schema_name: str = "input_schema",
) -> None:
    if not isinstance(schema, Mapping) or not schema:
        return
    try:
        validator = Draft202012Validator(dict(schema))
        errors = sorted(validator.iter_errors(value), key=lambda item: list(item.path))
    except Exception as exc:
        raise ValueError(f"{label} Schema 无效") from exc
    if errors:
        first = errors[0]
        location = ".".join(str(part) for part in first.path)
        suffix = f" ({location})" if location else ""
        raise ValueError(f"{label} 不符合 {schema_name}{suffix}: {first.message}")


def check_capability_preconditions(
    preconditions: Mapping[str, Any] | None,
    values: Mapping[str, Any],
) -> None:
    """Evaluate the small deterministic precondition vocabulary.

    Preconditions are intentionally data-only.  They cannot contain Python,
    SQL, arbitrary expressions or a request to call another capability.
    """

    rules = _mapping(preconditions)
    required_inputs = rules.get("required_inputs") or rules.get("required") or []
    if isinstance(required_inputs, str):
        required_inputs = [required_inputs]
    for field in required_inputs:
        path = str(field or "").strip()
        if not path:
            continue
        try:
            value = _lookup(values, path)
        except KeyError as exc:
            raise ValueError(f"本体能力前置条件未满足，缺少输入: {path}") from exc
        if value in (None, "", [], {}):
            raise ValueError(f"本体能力前置条件未满足，输入不能为空: {path}")

    equals = _mapping(rules.get("equals"))
    for path, expected in equals.items():
        try:
            actual = _lookup(values, str(path))
        except KeyError as exc:
            raise ValueError(f"本体能力前置条件未满足: {path}") from exc
        if actual != expected:
            raise ValueError(f"本体能力前置条件未满足: {path} 必须等于 {expected}")

    not_equals = _mapping(rules.get("not_equals") or rules.get("notEquals"))
    for path, forbidden in not_equals.items():
        try:
            actual = _lookup(values, str(path))
        except KeyError:
            continue
        if actual == forbidden:
            raise ValueError(f"本体能力前置条件未满足: {path} 不能等于 {forbidden}")

    all_rules = rules.get("all")
    if isinstance(all_rules, list):
        for item in all_rules:
            if not isinstance(item, Mapping):
                raise ValueError("本体能力前置条件 all 必须是 JSON 对象数组")
            check_capability_preconditions(item, values)

    any_rules = rules.get("any")
    if isinstance(any_rules, list) and any_rules:
        failures: list[str] = []
        for item in any_rules:
            if not isinstance(item, Mapping):
                continue
            try:
                check_capability_preconditions(item, values)
                break
            except ValueError as exc:
                failures.append(str(exc))
        else:
            raise ValueError("本体能力前置条件 any 未满足")


def normalize_capability_binding(
    binding: Mapping[str, Any] | None,
    *,
    capability_kind: str,
) -> dict[str, Any]:
    """Validate and normalize a persisted Action / Function HTTP binding."""

    values = copy.deepcopy(dict(binding or {}))
    kind = str(capability_kind or "").strip().lower()
    if kind not in {"action", "function"}:
        raise ValueError("本体能力类型只支持 action 或 function")

    try:
        datasource_id = int(values.get("datasource_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("本体能力绑定必须指定 datasource_id") from exc
    if datasource_id <= 0:
        raise ValueError("本体能力绑定 datasource_id 无效")

    provider_key = str(values.get("provider_key") or "").strip().lower()
    if not _PROVIDER_KEY.fullmatch(provider_key):
        raise ValueError("本体能力绑定必须指定有效的 provider_key")

    method = str(values.get("method") or "").strip().upper()
    allowed_methods = _ALLOWED_ACTION_METHODS if kind == "action" else _ALLOWED_FUNCTION_METHODS
    if method not in allowed_methods:
        raise ValueError(
            f"Function/Action HTTP method 不受支持: {method or '<empty>'}"
        )

    path = str(values.get("path") or values.get("resource_path") or "").strip()
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc:
        raise ValueError("本体能力绑定 path 必须是相对路径，query 请单独配置")
    _validate_operation_path(path)

    raw_headers = values.get("headers")
    if raw_headers in (None, ""):
        headers = {}
    elif not isinstance(raw_headers, Mapping):
        raise ValueError("本体能力绑定 headers 必须是 JSON 对象")
    else:
        headers = dict(raw_headers)
    for header_name in headers:
        if str(header_name).strip().lower() in _FORBIDDEN_HEADER_NAMES:
            raise ValueError(f"本体能力绑定禁止覆盖 {header_name} Header")

    raw_response = values.get("response")
    if raw_response in (None, ""):
        response = {}
    elif not isinstance(raw_response, Mapping):
        raise ValueError("本体能力绑定 response 必须是 JSON 对象")
    else:
        response = dict(raw_response)

    raw_input_mapping = values.get("input_mapping")
    if raw_input_mapping in (None, ""):
        input_mapping = {}
    elif not isinstance(raw_input_mapping, Mapping):
        raise ValueError("本体能力 input_mapping 必须是 JSON 对象")
    else:
        input_mapping = dict(raw_input_mapping)
    for target, source in input_mapping.items():
        if not str(target).strip() or not isinstance(source, str) or not source.strip():
            raise ValueError("本体能力 input_mapping 必须使用非空字符串路径")

    request_parts: dict[str, Any] = {}
    for part_name in ("query", "body"):
        raw_part = values.get(part_name)
        if raw_part in (None, ""):
            request_parts[part_name] = {}
        elif not isinstance(raw_part, Mapping):
            raise ValueError(f"本体能力绑定 {part_name} 必须是 JSON 对象")
        else:
            request_parts[part_name] = copy.deepcopy(dict(raw_part))

    normalized = {
        **values,
        "datasource_id": datasource_id,
        "provider_key": provider_key,
        "method": method,
        "path": path,
        "headers": headers,
        "query": request_parts["query"],
        "body": request_parts["body"],
        "response": {
            **response,
            "record_path": _record_path(response.get("record_path"))
            if "record_path" in response
            else None,
            "result_path": str(response.get("result_path") or "").strip(),
        },
        "input_mapping": input_mapping,
    }
    if values.get("provider_version") not in (None, ""):
        normalized["provider_version"] = str(values["provider_version"]).strip()
    if values.get("idempotency_header") not in (None, ""):
        normalized["idempotency_header"] = str(values["idempotency_header"]).strip()
    return normalized


def derive_idempotency_key(
    *,
    provided: Any,
    execution_id: str,
    ontology_id: int,
    capability_key: str,
    target_id: Any = None,
) -> str:
    explicit = str(provided or "").strip()
    if explicit:
        return explicit[:200]
    seed = "|".join(
        (
            str(execution_id or ""),
            str(int(ontology_id)),
            str(capability_key or ""),
            str(target_id or ""),
        )
    )
    return f"dg-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:32]}"


def _input_values(
    binding: Mapping[str, Any],
    inputs: Mapping[str, Any],
) -> dict[str, Any]:
    values = dict(inputs or {})
    for target, source in _mapping(binding.get("input_mapping")).items():
        source_path = str(source).strip()
        if source_path.startswith("input."):
            source_path = source_path[6:]
        try:
            values[str(target)] = copy.deepcopy(_lookup(inputs, source_path))
        except KeyError as exc:
            raise ValueError(f"本体能力输入缺失: {source}") from exc
    target = values.get("target")
    if isinstance(target, Mapping):
        if values.get("record_id") in (None, "") and target.get("id") not in (None, ""):
            values["record_id"] = target.get("id")
        if values.get("target_id") in (None, "") and target.get("id") not in (None, ""):
            values["target_id"] = target.get("id")
    return values


def compile_capability_request(
    binding: Mapping[str, Any],
    *,
    capability_kind: str,
    inputs: Mapping[str, Any] | None,
    execution_id: str,
    capability_key: str,
    ontology_id: int = 0,
    idempotency_key: Any = None,
) -> tuple[HttpRequestDefinition, dict[str, Any]]:
    """Render a validated binding into a provider request definition."""

    normalized = normalize_capability_binding(binding, capability_kind=capability_kind)
    values = _input_values(normalized, inputs or {})
    target_id = values.get("target_id") or values.get("record_id")
    if str(capability_kind).strip().lower() == "action":
        values["idempotency_key"] = derive_idempotency_key(
            provided=(
                idempotency_key
                if idempotency_key not in (None, "")
                else (inputs or {}).get("idempotency_key")
            ),
            execution_id=execution_id,
            ontology_id=int(ontology_id),
            capability_key=capability_key,
            target_id=target_id,
        )
    variables = {"input": dict(inputs or {}), **values}
    headers = render_runtime_templates(normalized.get("headers") or {}, variables)
    if not isinstance(headers, Mapping):
        raise ValueError("本体能力绑定 headers 必须是 JSON 对象")
    headers = dict(headers)
    if str(capability_kind).strip().lower() == "action":
        header_name = str(normalized.get("idempotency_header") or "Idempotency-Key").strip()
        if header_name:
            headers[header_name] = variables["idempotency_key"]
    rendered_path = render_runtime_templates(normalized["path"], variables)
    _validate_rendered_path(str(rendered_path), variables)
    request = HttpRequestDefinition(
        method=str(normalized["method"]),
        path=str(rendered_path),
        headers=headers,
        query=render_runtime_templates(normalized.get("query") or {}, variables),
        json_body=render_runtime_templates(normalized.get("body") or {}, variables),
        record_path=normalized.get("response", {}).get("record_path"),
    )
    return request, variables


async def _load_capability(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    capability_kind: str,
    capability_key: str,
    entity_key: str | None = None,
) -> Any:
    model = OntologyAction if capability_kind == "action" else OntologyFunction
    key_column = model.action_key if capability_kind == "action" else model.function_key
    row = await db.scalar(
        select(model).where(
            model.project_id == int(project_id),
            model.ontology_id == int(ontology_id),
            key_column == str(capability_key),
        )
    )
    if row is None:
        raise CapabilityExecutionError("capability_not_found", "本体能力不存在或不属于当前项目")
    if str(row.status or "").strip().lower() not in _ACTIVE_STATUSES:
        raise CapabilityExecutionError("capability_not_active", "本体能力尚未发布，不能执行")
    if entity_key:
        entity = await db.scalar(
            select(OntologyEntity).where(
                OntologyEntity.id == int(row.entity_id),
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.entity_key == str(entity_key),
            )
        )
        if entity is None:
            raise CapabilityExecutionError("capability_target_mismatch", "本体能力与目标对象不匹配")
    return row


async def _authorize(db: Any, *, row: Any, payload: Mapping[str, Any]) -> None:
    project_id = int(payload.get("project_id"))
    user_id = payload.get("user_id")
    policy = _mapping(getattr(row, "permission_policy", None))
    required = policy.get("required_permissions") or policy.get("permissions") or []
    if isinstance(required, str):
        required = [required]
    required = [str(item).strip() for item in required if str(item).strip()]
    if db is None or user_id in (None, ""):
        granted = payload.get("_granted_permission_codes") or []
        granted = {str(item).strip() for item in granted if str(item).strip()} if isinstance(granted, list) else set()
        if required and not set(required).issubset(granted):
            raise CapabilityExecutionError("capability_permission_denied", "当前执行上下文缺少本体能力所需权限")
        return
    user = await db.scalar(select(User).where(User.id == int(user_id)))
    if user is None:
        raise CapabilityExecutionError("capability_permission_denied", "当前用户不存在或无权执行本体能力")
    authz = AuthorizationService(db)
    scope_type = str(policy.get("scope_type") or "project").strip().lower()
    try:
        await authz.ensure_scope_membership(user, "project", project_id)
    except Exception as exc:
        raise CapabilityExecutionError("capability_permission_denied", "当前用户不是该项目成员") from exc
    if required:
        for permission_code in required:
            try:
                allowed = await authz.has_permission(
                    user=user,
                    permission_code=permission_code,
                    scope_type=scope_type,
                    scope_id=project_id if scope_type == "project" else None,
                )
            except Exception:
                allowed = False
            if not allowed:
                raise CapabilityExecutionError(
                    "capability_permission_denied",
                    f"缺少执行本体能力所需权限: {permission_code}",
                )
        return


def _failure(error: CapabilityExecutionError, *, tool_key: str = "execute_ontology_capability") -> dict[str, Any]:
    return build_tool_result(
        status="failed",
        success=False,
        summary=error.message,
        error={"code": error.code, "message": error.message},
        retryable=error.retryable,
    )


def _extract_capability_error_code(result: Mapping[str, Any] | None) -> str | None:
    """Read the canonical error code from a ToolGateway result envelope."""

    payload = result if isinstance(result, Mapping) else {}
    nested = payload.get("error")
    if isinstance(nested, Mapping) and nested.get("code"):
        return str(nested["code"])
    return str(payload.get("error_code")) if payload.get("error_code") else None


async def execute_ontology_capability(
    db: Any,
    *,
    payload: Mapping[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> dict[str, Any]:
    """ToolGateway adapter for one persisted Action or Function."""

    values = dict(payload or {})
    try:
        project_id = int(values.get("project_id"))
        ontology_id = int(values.get("ontology_id"))
    except (TypeError, ValueError) as exc:
        return _failure(CapabilityExecutionError("capability_context_invalid", "执行本体能力必须提供 project_id 和 ontology_id"))
    kind = str(values.get("capability_kind") or values.get("kind") or "").strip().lower()
    key = str(values.get("capability_key") or values.get("action_key") or values.get("function_key") or "").strip()
    if kind not in {"action", "function"} or not key:
        return _failure(CapabilityExecutionError("capability_context_invalid", "执行本体能力必须提供 capability_kind 和 capability_key"))

    try:
        row = await _load_capability(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            capability_kind=kind,
            capability_key=key,
            entity_key=str(values.get("entity_key") or "").strip() or None,
        )
        expected_contract_digest = str(
            values.get("_expected_capability_contract_digest") or ""
        ).strip()
        if expected_contract_digest:
            # External consumers execute the implementation certified by the
            # published service catalog. Refuse a live row that drifted after
            # release instead of silently executing different behavior.
            from services.ontology_manager_runtime import capability_contract_from_row
            from services.ontology_service_catalog import capability_runtime_contract_digest

            live_contract_digest = capability_runtime_contract_digest(
                capability_contract_from_row(row, kind=kind),
                kind=kind,
            )
            if live_contract_digest != expected_contract_digest:
                raise CapabilityExecutionError(
                    "capability_contract_drift",
                    "当前能力实现与已发布服务契约不一致，请重新验证并发布本体版本",
                )
        is_sandbox_function = (
            kind == "function"
            and str(getattr(row, "execution_mode", "http_api") or "http_api").strip().lower()
            == "sandbox_code"
        )
        binding = None
        if not is_sandbox_function:
            try:
                binding = normalize_capability_binding(row.execution_binding, capability_kind=kind)
            except ValueError as exc:
                raise CapabilityExecutionError("capability_binding_invalid", str(exc)) from exc
            if binding["provider_key"] != str(values.get("provider_key") or binding["provider_key"]).strip().lower():
                raise CapabilityExecutionError("provider_identity_mismatch", "本体能力 Provider 身份与调用上下文不一致")
        await _authorize(db, row=row, payload=values)

        inputs = values.get("inputs")
        if not isinstance(inputs, Mapping):
            inputs = {
                key_name: item
                for key_name, item in values.items()
                if key_name not in {
                    "project_id", "user_id", "ontology_id", "capability_kind", "capability_key",
                    "entity_key", "confirmed", "confirmation_token", "provider_key", "permission_codes",
                    "mutation_denied_by_user", "conversation_id", "execution_id", "source_message_id",
                    "idempotency_key", "confirm",
                    "module", "stage", "workspace_root", "knowledge_scope", "knowledge_scope_authorized",
                    "_explicit_tool_arg_keys", "_tool_attempts",
                }
            }
        if kind == "action" and bool(values.get("mutation_denied_by_user")):
            raise CapabilityExecutionError("turn_authorization_violation", "用户本轮没有授权修改外部业务系统")

        if is_sandbox_function:
            version_id = getattr(row, "published_version_id", None)
            if version_id in (None, ""):
                raise CapabilityExecutionError("function_version_not_published", "Function 没有已发布代码版本，不能执行")
            version = await db.scalar(
                select(OntologyFunctionVersion).where(
                    OntologyFunctionVersion.id == int(version_id),
                    OntologyFunctionVersion.function_id == int(row.id),
                    OntologyFunctionVersion.project_id == project_id,
                    OntologyFunctionVersion.ontology_id == ontology_id,
                    OntologyFunctionVersion.status == "published",
                )
            )
            if version is None:
                raise CapabilityExecutionError("function_version_not_published", "Function 已发布版本不存在或已失效")
            if not function_version_matches_capability(row, version):
                raise CapabilityExecutionError(
                    "function_version_incompatible",
                    "Function 已发布代码版本与当前输入输出或上下文契约不一致，请重新生成并发布代码版本",
                )
            revision = await db.scalar(
                select(OntologyRevision).where(
                    OntologyRevision.id == int(version.ontology_revision_id),
                    OntologyRevision.project_id == project_id,
                    OntologyRevision.ontology_id == ontology_id,
                )
            )
            if revision is None:
                raise CapabilityExecutionError("function_revision_not_found", "Function 绑定的本体语义修订不存在")
            entity = await db.scalar(
                select(OntologyEntity).where(
                    OntologyEntity.id == int(row.entity_id),
                    OntologyEntity.project_id == project_id,
                    OntologyEntity.ontology_id == ontology_id,
                )
            )
            if entity is None:
                raise CapabilityExecutionError("function_entity_not_found", "Function 绑定的本体对象不存在")
            try:
                _validate_json_schema(
                    getattr(version, "input_schema", None),
                    dict(inputs or {}),
                    label="本体 Function 输入",
                    schema_name="input_schema",
                )
                policy = normalize_capability_policy(version.capability_policy)
                context = build_function_execution_context(
                    version=version,
                    function=row,
                    entity=entity,
                    revision=revision,
                    policy=policy,
                    execution_id=str(values.get("execution_id") or session_id or "runtime"),
                )
            except ValueError as exc:
                raise CapabilityExecutionError("function_contract_invalid", str(exc)) from exc
            result = await execute_function_source(
                version.source_code,
                inputs=dict(inputs or {}),
                context=context,
                dependency_spec=version.dependency_spec,
                runtime_profile=version.runtime_profile,
                input_schema=version.input_schema,
                output_schema=version.output_schema,
            )
            if not result.get("success"):
                raise CapabilityExecutionError(
                    str(result.get("error_code") or "function_execution_failed"),
                    str(result.get("error") or "Function 执行失败"),
                )
            return build_tool_result(
                status="completed",
                success=True,
                summary=f"已执行本体 Function：{getattr(row, 'name_zh', key)}",
                data={
                    "capability_kind": "function",
                    "capability_key": key,
                    "ontology_id": ontology_id,
                    "entity_id": int(row.entity_id),
                    "function_version_id": int(version.id),
                    "function_version_no": int(version.version_no),
                    "code_hash": str(version.content_hash),
                    "ontology_revision_id": int(revision.id),
                    "response": result.get("data"),
                    "execution": {
                        "sandbox_layer": result.get("sandbox_layer"),
                        "execution_time_ms": result.get("execution_time_ms"),
                        "runtime_key": (version.runtime_profile or {}).get("runtime_key"),
                        "granted_context": sorted(context),
                        "output_validated": True,
                    },
                },
            )
        try:
            _validate_json_schema(
                getattr(row, "input_schema", None),
                dict(inputs or {}),
                label="本体能力输入",
                schema_name="input_schema",
            )
        except ValueError as exc:
            raise CapabilityExecutionError("capability_input_invalid", str(exc)) from exc
        try:
            mapped_inputs = _input_values(binding, inputs)
            check_capability_preconditions(
                getattr(row, "preconditions", None),
                mapped_inputs,
            )
        except ValueError as exc:
            raise CapabilityExecutionError("capability_precondition_failed", str(exc)) from exc

        execution_id = str(values.get("execution_id") or session_id or "runtime")
        try:
            request, variables = compile_capability_request(
                binding,
                capability_kind=kind,
                inputs=inputs,
                execution_id=execution_id,
                capability_key=key,
                ontology_id=ontology_id,
                idempotency_key=values.get("idempotency_key"),
            )
        except ValueError as exc:
            raise CapabilityExecutionError("capability_binding_invalid", str(exc)) from exc
        if kind == "action" and bool(getattr(row, "requires_confirmation", True)) and not (
            values.get("confirmed") is True
            or values.get("confirm") is True
        ):
            return build_tool_result(
                status="waiting_confirmation",
                success=True,
                summary=f"执行 {getattr(row, 'name_zh', key)} 前需要用户确认",
                data={
                    "capability_kind": kind,
                    "capability_key": key,
                    "ontology_id": ontology_id,
                    "confirmation_required": True,
                    "idempotency_key": variables.get("idempotency_key"),
                    "http_method": request.method,
                    "path_template": binding["path"],
                },
                confirmation_items=[{
                    "kind": "external_business_action",
                    "capability_key": key,
                    "message": f"即将调用外部业务系统执行“{getattr(row, 'name_zh', key)}”",
                }],
            )

        datasource = await db.scalar(
            select(DataSource).where(
                DataSource.id == int(binding["datasource_id"]),
                DataSource.project_id == project_id,
            )
        )
        if datasource is None:
            raise CapabilityExecutionError("capability_datasource_not_found", "本体能力绑定的数据源不存在或不属于当前项目")
        if str(datasource.type or "").strip().lower() != "http_api":
            raise CapabilityExecutionError("capability_datasource_invalid", "本体能力只能调用 http_api 数据源")
        hydrated = await hydrate_datasource_config(
            db,
            project_id=project_id,
            connector_key=str(datasource.type),
            config=dict(datasource.config or {}),
            datasource_id=int(datasource.id),
        )
        connector = HttpApiConnector(hydrated)
        try:
            if connector.provider_key != binding["provider_key"]:
                raise CapabilityExecutionError("provider_identity_mismatch", "数据源实际 Provider 与本体能力绑定不一致")
            expected_version = str(binding.get("provider_version") or "").strip()
            actual_version = str(getattr(connector, "provider_version", "") or "").strip()
            if expected_version and expected_version != actual_version:
                raise CapabilityExecutionError("provider_version_mismatch", "本体能力绑定的 Provider 版本已变化，请重新发布能力")
            result = await connector.provider.execute_operation(request, variables=variables)
        finally:
            close = getattr(connector, "close", None)
            if callable(close):
                close_result = close()
                if hasattr(close_result, "__await__"):
                    await close_result
        response_payload: Any = result.payload
        result_path = str(binding.get("response", {}).get("result_path") or "").strip()
        if result_path:
            try:
                response_payload = _lookup(response_payload, result_path)
            except KeyError as exc:
                raise CapabilityExecutionError(
                    "provider_response_invalid",
                    f"外部业务系统响应缺少 result_path: {result_path}",
                ) from exc
        try:
            _validate_json_schema(
                getattr(row, "output_schema", None),
                response_payload,
                label="本体能力响应",
                schema_name="output_schema",
            )
        except ValueError as exc:
            raise CapabilityExecutionError("capability_response_invalid", str(exc)) from exc
        return build_tool_result(
            status="completed",
            success=True,
            summary=f"已执行本体 {kind}：{getattr(row, 'name_zh', key)}",
            data={
                "capability_kind": kind,
                "capability_key": key,
                "ontology_id": ontology_id,
                "entity_id": int(row.entity_id),
                "provider_key": connector.provider_key,
                "provider_version": actual_version,
                "http": {
                    "method": request.method,
                    "path_template": binding["path"],
                    "status_code": result.status_code,
                },
                "response": response_payload,
                "records": list(result.records or []),
                "audit": {
                    "execution_id": execution_id,
                    "idempotency_key": variables.get("idempotency_key"),
                    "datasource_id": int(binding["datasource_id"]),
                },
            },
        )
    except CapabilityExecutionError as exc:
        return _failure(exc)
    except (ValueError, KeyError) as exc:
        return _failure(CapabilityExecutionError("capability_binding_invalid", str(exc)))
    except HttpRuntimeError as exc:
        return _failure(CapabilityExecutionError("provider_request_failed", "外部业务系统请求失败", retryable=True))


async def adapter_execute_ontology_capability(
    db,
    *,
    payload,
    audit_db=None,
    conversation=None,
    session_id: str = "",
):
    """Version-bound Harness adapter with a credential-safe control-plane audit.

    ``execute_ontology_capability`` remains the deterministic executor used by
    focused callers and tests.  The adapter is the consumer boundary: it
    proves the requested capability belongs to an immutable published release,
    then records the outcome without committing the caller's transaction.
    """

    values = dict(payload or {})
    started_at = time.perf_counter()
    try:
        project_id = int(values.get("project_id"))
        ontology_id = int(values.get("ontology_id"))
    except (TypeError, ValueError):
        return _failure(
            CapabilityExecutionError(
                "capability_context_invalid",
                "执行本体能力必须提供 project_id 和 ontology_id",
            )
        )

    kind = str(values.get("capability_kind") or values.get("kind") or "").strip().lower()
    key = str(
        values.get("capability_key")
        or values.get("action_key")
        or values.get("function_key")
        or ""
    ).strip()
    # Once project and ontology scope are known, version-gate failures are
    # still recorded as governed capability attempts.  This preserves the
    # control-plane evidence without ever invoking the underlying provider.
    audit_service = OntologyManagerService(audit_db or db)
    version_value = values.get("ontology_version_id")
    try:
        version_id = validate_explicit_version_id(version_value)
    except ManagerServiceError as exc:
        result = _failure(CapabilityExecutionError("ontology_version_required", str(exc)))
        await _record_capability_invocation_safely(
            audit_service,
            values=values,
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=None,
            capability_kind=kind,
            capability_key=key,
            result=result,
            session_id=session_id,
            started_at=started_at,
        )
        return result

    service = OntologyManagerService(db)
    # Audit rows use a gateway-owned independent transaction when Harness
    # supplies ``audit_db``.  The adapter never commits either session.
    try:
        version = await service.get_published_version(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=version_id,
        )
        ensure_release_contains_capability(
            version,
            capability_kind=kind,
            capability_key=key,
        )
    except ManagerServiceError as exc:
        result = _failure(CapabilityExecutionError("ontology_release_invalid", str(exc)))
        await _record_capability_invocation(
            audit_service,
            values=values,
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=version_id,
            capability_kind=kind,
            capability_key=key,
            result=result,
            session_id=session_id,
            started_at=started_at,
        )
        return result

    try:
        result = await execute_ontology_capability(
            db,
            payload=values,
            conversation=conversation,
            session_id=session_id,
        )
    except Exception as exc:  # pragma: no cover - executor normally normalizes failures
        result = _failure(CapabilityExecutionError("capability_execution_failed", str(exc)))

    await _record_capability_invocation(
        audit_service,
        values=values,
        project_id=project_id,
        ontology_id=ontology_id,
        ontology_version_id=version_id,
        capability_kind=kind,
        capability_key=key,
        result=result,
        session_id=session_id,
        started_at=started_at,
    )
    return result


async def _record_capability_invocation(
    service: OntologyManagerService,
    *,
    values: Mapping[str, Any],
    project_id: int,
    ontology_id: int,
    ontology_version_id: int | None,
    capability_kind: str,
    capability_key: str,
    result: Mapping[str, Any],
    session_id: str,
    started_at: float,
) -> None:
    """Add one safe audit row; transaction ownership stays with the caller."""

    data = result.get("data") if isinstance(result, Mapping) else {}
    data = data if isinstance(data, Mapping) else {}
    status = str(result.get("status") or "unknown") if isinstance(result, Mapping) else "unknown"
    success = bool(result.get("success")) if isinstance(result, Mapping) else False
    await service.record_invocation(
        project_id=project_id,
        ontology_id=ontology_id,
        ontology_version_id=ontology_version_id,
        entity_id=data.get("entity_id"),
        capability_kind=capability_kind,
        capability_key=capability_key,
        status=status,
        success=success,
        payload=values,
        result=result,
        execution_id=str(values.get("execution_id") or session_id or "") or None,
        idempotency_key=values.get("idempotency_key"),
        source_consumer_key=values.get("source_consumer_key"),
        user_id=values.get("user_id"),
        conversation_id=values.get("conversation_id"),
        duration_ms=round((time.perf_counter() - started_at) * 1000),
    )
    await service.update_capability_runtime_feedback(
        project_id=project_id,
        ontology_id=ontology_id,
        capability_kind=capability_kind,
        capability_key=capability_key,
        status=status,
        success=success,
        duration_ms=round((time.perf_counter() - started_at) * 1000),
        error_code=_extract_capability_error_code(result),
    )


async def _record_capability_invocation_safely(
    service: OntologyManagerService,
    **kwargs: Any,
) -> None:
    """Keep a malformed/unavailable audit session from masking a gate error.

    The normal execution path deliberately propagates audit persistence errors
    so ToolGateway can finalize the audit transaction.  Early context/version
    failures happen before a provider call and should still return their
    deterministic gate result when a lightweight caller has no DB session.
    """

    try:
        await _record_capability_invocation(service, **kwargs)
    except Exception:  # pragma: no cover - exercised by non-session callers
        logger.exception("ontology_capability_gate_audit_failed")


__all__ = [
    "CapabilityExecutionError",
    "adapter_execute_ontology_capability",
    "compile_capability_request",
    "check_capability_preconditions",
    "derive_idempotency_key",
    "execute_ontology_capability",
    "normalize_capability_binding",
]
