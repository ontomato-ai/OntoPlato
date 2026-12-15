"""Version-bound ontology service catalog and consumer gateway rules.

The catalog is a projection over the immutable published Registry, active
application bindings and credential-safe invocation observations. It never
creates another capability fact source.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from sqlalchemy import select

from app.models import (
    DataSource,
    OntologyAction,
    OntologyApplicationBinding,
    OntologyEntity,
    OntologyFunction,
    OntologyFunctionVersion,
)
from services.ontology_manager_runtime import (
    capability_contract_from_row,
    sanitize_invocation_payload,
)
from services.ontology_manager_service import ManagerServiceError, OntologyManagerService
from services.ontology_registry_service import build_registry_package
from services.ontology_function_version_service import (
    OntologyFunctionVersionError,
    validate_function_version_compatibility,
)


SERVICE_CATALOG_CONTRACT_VERSION = "ontology-service-catalog/v1"
_ACTIVE_CAPABILITY_STATUSES = {"active", "published", "ready", "released"}
_ACTION_RUNTIME_FIELDS = (
    "action_key",
    "input_schema",
    "preconditions",
    "effects",
    "permission_policy",
    "execution_binding",
    "status",
    "risk_level",
    "requires_confirmation",
)
_FUNCTION_RUNTIME_FIELDS = (
    "function_key",
    "input_schema",
    "output_schema",
    "purity",
    "data_scope",
    "permission_policy",
    "execution_binding",
    "execution_mode",
    "published_version_id",
    "status",
)
_RUNTIME_DEFAULTS = {
    "input_schema": {},
    "preconditions": {},
    "effects": [],
    "permission_policy": {},
    "execution_binding": {},
    "output_schema": {},
    "data_scope": {},
    "purity": "pure",
    "execution_mode": "http_api",
    "risk_level": "medium",
    "requires_confirmation": True,
    "status": "draft",
}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _items(value: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _value(item: Any, field: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(field, default)
    return getattr(item, field, default)


def _runtime_fields(kind: str) -> tuple[str, ...]:
    return _ACTION_RUNTIME_FIELDS if kind == "action" else _FUNCTION_RUNTIME_FIELDS


def capability_runtime_contract(value: Any, *, kind: str) -> dict[str, Any]:
    """Project only facts that can change one published capability's behavior."""

    normalized_kind = str(kind or "").strip().lower()
    if normalized_kind not in {"action", "function"}:
        raise ValueError("capability kind must be action or function")
    projected = {}
    for field in _runtime_fields(normalized_kind):
        item = _value(value, field)
        if item is None and field in _RUNTIME_DEFAULTS:
            item = _RUNTIME_DEFAULTS[field]
        projected[field] = item
    # Both Registry packages and audit views remove credential containers. The
    # digest therefore compares executable references without retaining secrets.
    return sanitize_invocation_payload(projected)


def capability_runtime_contract_digest(value: Any, *, kind: str) -> str:
    contract = capability_runtime_contract(value, kind=kind)
    return hashlib.sha256(_canonical_json(contract).encode("utf-8")).hexdigest()


def _capability_key(capability: Mapping[str, Any], kind: str) -> str:
    return str(capability.get(f"{kind}_key") or capability.get("key") or "").strip()


def _binding_projection(binding: Any, *, kind: str) -> tuple[dict[str, Any], str | None]:
    raw = _mapping(binding)
    try:
        # Local import avoids a module cycle: the executor itself depends on
        # OntologyManagerService for release and audit checks.
        from services.ontology_capability_executor import normalize_capability_binding

        normalized = normalize_capability_binding(raw, capability_kind=kind)
    except (TypeError, ValueError) as exc:
        return {}, str(exc)
    return {
        "mode": "http_api",
        "datasource_id": normalized.get("datasource_id"),
        "provider_key": normalized.get("provider_key"),
        "method": normalized.get("method"),
        "path": normalized.get("path"),
    }, None


def validate_http_implementation_binding(
    binding: Any,
    *,
    kind: str,
    datasource: Any | None,
) -> dict[str, Any]:
    """Validate the local implementation anchor without making a network call."""

    implementation, error = _binding_projection(binding, kind=kind)
    if error:
        return {"valid": False, "message": error}
    if datasource is None:
        return {"valid": False, "message": "执行绑定的数据源不存在或不属于当前项目"}
    if str(getattr(datasource, "type", "") or "").strip().lower() != "http_api":
        return {"valid": False, "message": "执行绑定的数据源不是 http_api 类型"}
    if str(getattr(datasource, "status", "") or "").strip().lower() not in {"connected", "active", "ready"}:
        return {"valid": False, "message": "执行绑定的数据源尚未通过连接验证"}
    config = _mapping(getattr(datasource, "config", None))
    snapshot = _mapping(config.get("provider_definition_snapshot"))
    configured_provider = str(config.get("provider_key") or snapshot.get("provider_key") or "").strip().lower()
    if configured_provider and configured_provider != str(implementation.get("provider_key") or "").strip().lower():
        return {"valid": False, "message": "执行绑定的 Provider 与数据源配置不一致"}
    configured_version = str(config.get("provider_version") or snapshot.get("provider_version") or "").strip()
    expected_version = str(_mapping(binding).get("provider_version") or "").strip()
    if expected_version and configured_version and expected_version != configured_version:
        return {"valid": False, "message": "执行绑定的 Provider 版本与数据源配置不一致"}
    return {
        "valid": True,
        "level": "static",
        "datasource_id": int(datasource.id),
        "provider_key": implementation.get("provider_key"),
    }


def _invocation_index(invocations: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for item in invocations:
        kind = str(item.get("capability_kind") or "").strip().lower()
        key = str(item.get("capability_key") or "").strip()
        if not kind or not key:
            continue
        identity = (kind, key)
        summary = grouped.setdefault(
            identity,
            {
                "recent_count": 0,
                "successful_count": 0,
                "failure_count": 0,
                "last_status": None,
                "last_success": None,
                "last_at": None,
            },
        )
        summary["recent_count"] += 1
        if bool(item.get("success")) and str(item.get("status") or "").strip().lower() == "completed":
            summary["successful_count"] += 1
        if not bool(item.get("success")):
            summary["failure_count"] += 1
        created_at = item.get("created_at")
        if summary["last_at"] is None or str(created_at or "") > str(summary["last_at"] or ""):
            summary["last_at"] = created_at
            summary["last_status"] = item.get("status")
            summary["last_success"] = bool(item.get("success"))
    return grouped


def _anchor_refs(capability: Mapping[str, Any]) -> list[Any]:
    refs: list[Any] = []
    for field in ("intent_refs", "question_refs", "evidence_refs", "source_refs"):
        value = capability.get(field)
        if isinstance(value, list):
            refs.extend(value)
        elif value not in (None, "", {}):
            refs.append(value)
    return refs


def _permission_count(policy: Any) -> int:
    required = _mapping(policy).get("required_permissions") or _mapping(policy).get("permissions") or []
    if isinstance(required, str):
        return 1 if required.strip() else 0
    return len([item for item in required if str(item).strip()]) if isinstance(required, list) else 0


def _endpoint_for(ontology: Mapping[str, Any], *, kind: str, key: str) -> str:
    noun = "actions" if kind == "action" else "functions"
    operation = "invoke" if kind == "action" else "run"
    return (
        f"/api/v1/ontology/{ontology.get('id')}/services/versions/"
        f"{ontology.get('version_id')}/{noun}/{quote(key, safe='')}:{operation}"
        f"?project_id={ontology.get('project_id')}"
    )


def _data_service_endpoint(ontology: Mapping[str, Any], *, suffix: str) -> str:
    return (
        f"/api/v1/ontology/{ontology.get('id')}/services/versions/"
        f"{ontology.get('version_id')}/{suffix}"
        f"?project_id={ontology.get('project_id')}"
    )


def _data_services_for(ontology: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One published release always offers its own semantic data contract.

    Even without any Action or Function, a published ontology can serve data:
    applications read the immutable semantic package (domains, objects,
    attributes, relationships and mappings) through REST or MCP.  These are
    first-class catalog entries so a published version never reports an empty
    "no capability" service surface.
    """

    version_id = ontology.get("version_id")
    project_id = ontology.get("project_id")
    semantic_complete = bool(version_id)
    return [
        {
            "service_id": "data:registry_package",
            "kind": "data",
            "key": "registry_package",
            "display_name": "本体语义版本包",
            "description": "读取该已发布版本的业务域、对象、属性、关系和字段映射契约（只读快照，不随工作稿变化）。",
            "entity_key": "",
            "service_state": "available",
            "callable": True,
            "blockers": [],
            "consumer_count": 0,
            "runtime_contract_digest": "",
            "endpoint": _data_service_endpoint(ontology, suffix="package"),
            "scope": "ontology.registry.read",
            "anchors": {
                "semantic": {
                    "complete": semantic_complete,
                    "ontology_version_id": version_id,
                    "entity_key": "",
                },
                "evidence": {"status": "recorded", "count": 1},
                "implementation": {"complete": True, "mode": "rest_read_only"},
                "governance": {
                    "permission_count": 1,
                    "requires_confirmation": False,
                    "risk_level": "low",
                },
                "verification": {"status": "passed", "last_at": None},
            },
            "implementation": {"mode": "rest_read_only"},
            "recent_invocation": {
                "recent_count": 0,
                "successful_count": 0,
                "failure_count": 0,
                "last_status": None,
                "last_success": None,
                "last_at": None,
            },
            "contract": {
                "read_scope": "ontology.registry.read",
                "content_hash": ontology.get("content_hash"),
                "version": ontology.get("version"),
            },
        },
        {
            "service_id": "data:mcp_gateway",
            "kind": "data",
            "key": "mcp_gateway",
            "display_name": "MCP 数据接入",
            "description": "供 AI 应用通过 MCP 协议读取该版本的本体资源（对象、属性、关系、映射）并调用已发布能力。",
            "entity_key": "",
            "service_state": "available",
            "callable": True,
            "blockers": [],
            "consumer_count": 0,
            "runtime_contract_digest": "",
            "endpoint": _data_service_endpoint(ontology, suffix="mcp") + "&environment_key=default",
            "scope": "ontology.services.read / ontology.services.invoke",
            "anchors": {
                "semantic": {
                    "complete": semantic_complete,
                    "ontology_version_id": version_id,
                    "entity_key": "",
                },
                "evidence": {"status": "recorded", "count": 1},
                "implementation": {"complete": True, "mode": "mcp_jsonrpc"},
                "governance": {
                    "permission_count": 2,
                    "requires_confirmation": False,
                    "risk_level": "low",
                },
                "verification": {"status": "passed", "last_at": None},
            },
            "implementation": {"mode": "mcp_jsonrpc"},
            "recent_invocation": {
                "recent_count": 0,
                "successful_count": 0,
                "failure_count": 0,
                "last_status": None,
                "last_success": None,
                "last_at": None,
            },
            "contract": {
                "read_scope": "ontology.services.read",
                "invoke_scope": "ontology.services.invoke",
                "version": ontology.get("version"),
            },
        },
    ]


def build_ontology_service_catalog(
    *,
    registry_package: Mapping[str, Any],
    live_capabilities: list[dict[str, Any]],
    bindings: list[dict[str, Any]],
    invocations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a credential-safe catalog for one explicit published release."""

    registry = dict(registry_package or {})
    ontology = _mapping(registry.get("ontology"))
    active_bindings = [
        item for item in bindings
        if str(item.get("status") or "").strip().lower() == "active"
        and int(item.get("ontology_version_id") or ontology.get("version_id") or 0)
        == int(ontology.get("version_id") or 0)
    ]
    live_index = {
        (str(item.get("kind") or "").strip().lower(), str(item.get("key") or "").strip()): item
        for item in live_capabilities
    }
    invocation_index = _invocation_index(invocations)
    services: list[dict[str, Any]] = []

    for kind, plural in (("action", "actions"), ("function", "functions")):
        for capability in _items(_mapping(registry.get("capabilities")).get(plural)):
            key = _capability_key(capability, kind)
            if not key:
                continue
            blockers: list[dict[str, str]] = []
            status = str(capability.get("status") or "").strip().lower()
            if status not in _ACTIVE_CAPABILITY_STATUSES:
                blockers.append({"code": "capability_not_active", "message": "发布契约中的能力未处于生效状态"})

            entity_key = str(capability.get("entity_key") or "").strip()
            if not entity_key:
                blockers.append({"code": "semantic_anchor_missing", "message": "能力未绑定明确的本体对象"})

            implementation: dict[str, Any] = {}
            if kind == "function" and str(capability.get("execution_mode") or "").lower() == "sandbox_code":
                version_id = capability.get("published_version_id")
                if version_id in (None, ""):
                    blockers.append({"code": "implementation_unbound", "message": "Function 没有绑定已发布代码版本"})
                else:
                    implementation = {"mode": "sandbox_code", "function_version_id": int(version_id)}
            else:
                implementation, binding_error = _binding_projection(capability.get("execution_binding"), kind=kind)
                if binding_error:
                    blockers.append({"code": "implementation_unbound", "message": binding_error})

            release_digest = capability_runtime_contract_digest(capability, kind=kind)
            live = live_index.get((kind, key))
            if live is None:
                blockers.append({"code": "live_implementation_missing", "message": "当前环境中找不到对应能力实现"})
            else:
                if str(live.get("entity_key") or "") != entity_key:
                    blockers.append({"code": "live_contract_drift", "message": "当前能力所属对象与已发布契约不一致"})
                if str(live.get("runtime_contract_digest") or "") != release_digest:
                    blockers.append({"code": "live_contract_drift", "message": "当前能力实现与已发布契约不一致"})

            validation = _mapping(live.get("implementation_validation") if live else None)
            if validation.get("valid") is False:
                blockers.append({
                    "code": "implementation_validation_failed",
                    "message": str(validation.get("message") or "当前实现未通过发布校验"),
                })
            invocation = invocation_index.get(
                (kind, key),
                {"recent_count": 0, "successful_count": 0, "failure_count": 0, "last_status": None, "last_success": None, "last_at": None},
            )
            if validation.get("valid") is True and validation.get("level") == "static" and not invocation.get("successful_count"):
                blockers.append({
                    "code": "implementation_not_verified",
                    "message": "执行绑定尚未在当前发布版本下成功试运行",
                })
            callable_service = not blockers
            blocker_codes = {item["code"] for item in blockers}
            if "live_contract_drift" in blocker_codes or "live_implementation_missing" in blocker_codes:
                state = "contract_drift"
            elif "capability_not_active" in blocker_codes:
                state = "inactive"
            elif "implementation_unbound" in blocker_codes:
                state = "unbound"
            elif blockers:
                state = "blocked"
            elif invocation.get("last_success") is False:
                state = "degraded"
            else:
                state = "available"

            evidence_refs = _anchor_refs(capability)
            services.append(
                {
                    "service_id": f"{kind}:{key}",
                    "kind": kind,
                    "key": key,
                    "display_name": capability.get("name_zh") or capability.get("name_en") or key,
                    "description": capability.get("description") or "",
                    "entity_key": entity_key,
                    "service_state": state,
                    "callable": callable_service,
                    "blockers": blockers,
                    "consumer_count": len(active_bindings),
                    "runtime_contract_digest": release_digest,
                    "endpoint": _endpoint_for(ontology, kind=kind, key=key),
                    "anchors": {
                        "semantic": {
                            "complete": bool(entity_key and ontology.get("version_id")),
                            "ontology_version_id": ontology.get("version_id"),
                            "entity_key": entity_key,
                        },
                        "evidence": {
                            "status": "recorded" if evidence_refs else "not_recorded",
                            "count": len(evidence_refs),
                        },
                        "implementation": {
                            "complete": bool(implementation),
                            **implementation,
                        },
                        "governance": {
                            "permission_count": _permission_count(capability.get("permission_policy")),
                            "requires_confirmation": bool(capability.get("requires_confirmation")) if kind == "action" else False,
                            "risk_level": capability.get("risk_level") if kind == "action" else None,
                        },
                        "verification": {
                            "status": (
                                "passed" if invocation.get("successful_count") or (
                                    validation.get("valid") is True and validation.get("level") == "publish"
                                )
                                else "failed" if validation.get("valid") is False
                                else "not_run"
                            ),
                            "last_at": invocation.get("last_at"),
                        },
                    },
                    "implementation": implementation,
                    "recent_invocation": invocation,
                    "contract": sanitize_invocation_payload(capability),
                }
            )

    capability_action_count = sum(1 for item in services if item["kind"] == "action")
    capability_function_count = sum(1 for item in services if item["kind"] == "function")
    data_services = _data_services_for(ontology)
    for item in data_services:
        item["consumer_count"] = len(active_bindings)
    services.extend(data_services)
    callable_count = sum(1 for item in services if item["callable"])
    degraded_count = sum(1 for item in services if item["service_state"] == "degraded")
    if not services:
        service_status = "empty"
    elif callable_count == len(services) and degraded_count == 0:
        service_status = "available"
    else:
        service_status = "degraded"
    latest_invocation_at = max(
        (str(item.get("created_at") or "") for item in invocations),
        default="",
    ) or None
    return {
        "contract_version": SERVICE_CATALOG_CONTRACT_VERSION,
        "service_status": service_status,
        "ontology": ontology,
        "release": {
            "ontology_version_id": ontology.get("version_id"),
            "version": ontology.get("version"),
            "content_hash": ontology.get("content_hash"),
            "semantic_revision_id": _mapping(registry.get("semantic_revision")).get("id"),
            "mapping_bundle_id": _mapping(registry.get("mapping_bundle")).get("id"),
        },
        "summary": {
            "total_count": len(services),
            "action_count": capability_action_count,
            "function_count": capability_function_count,
            "capability_count": capability_action_count + capability_function_count,
            "data_service_count": len(data_services),
            "callable_count": callable_count,
            "unavailable_count": len(services) - callable_count,
            "active_consumer_count": len(active_bindings),
            "recent_invocation_count": len(invocations),
            "latest_invocation_at": latest_invocation_at,
        },
        "authentication": {
            "mode": "api_key_and_active_consumer_binding",
            "description": "API Key + 服务 Scope + 激活的消费绑定",
            "read_scope": "ontology.services.read",
            "invoke_scope": "ontology.services.invoke",
            "action_confirm_scope": "ontology.services.action.confirm",
            "consumer_identity": "APIClient.tenant_id 必须等于 consumer_key",
            "idempotency": "Action 幂等键转发至业务 Provider，平台记录但不替 Provider 承诺去重",
        },
        "catalog_endpoint": (
            f"/api/v1/ontology/{ontology.get('id')}/services/versions/"
            f"{ontology.get('version_id')}/catalog?project_id={ontology.get('project_id')}"
        ),
        "bindings": [sanitize_invocation_payload(item) for item in active_bindings],
        "services": services,
    }


def project_external_service_catalog(
    catalog: Mapping[str, Any],
    *,
    consumer_key: str,
    environment_key: str,
) -> dict[str, Any]:
    """Remove control-plane usage and other consumer identities from a catalog."""

    payload = sanitize_invocation_payload(dict(catalog or {}))
    own_bindings = [
        {
            "consumer_key": item.get("consumer_key"),
            "environment_key": item.get("environment_key"),
            "ontology_version_id": item.get("ontology_version_id"),
            "status": item.get("status"),
        }
        for item in _items(payload.get("bindings"))
        if str(item.get("consumer_key") or "") == str(consumer_key)
        and str(item.get("environment_key") or "default") == str(environment_key or "default")
    ]
    summary = _mapping(payload.get("summary"))
    for field in ("active_consumer_count", "recent_invocation_count", "latest_invocation_at"):
        summary.pop(field, None)
    services = []
    for service in _items(payload.get("services")):
        service.pop("consumer_count", None)
        service.pop("recent_invocation", None)
        anchors = _mapping(service.get("anchors"))
        verification = _mapping(anchors.get("verification"))
        verification.pop("last_at", None)
        if verification:
            anchors["verification"] = verification
        service["anchors"] = anchors
        services.append(service)
    payload["summary"] = summary
    payload["bindings"] = own_bindings
    payload["services"] = services
    catalog_endpoint = str(payload.get("catalog_endpoint") or "")
    if catalog_endpoint:
        separator = "&" if "?" in catalog_endpoint else "?"
        payload["catalog_endpoint"] = (
            f"{catalog_endpoint}{separator}environment_key={quote(str(environment_key or 'default'), safe='')}"
        )
    return payload


class OntologyServiceCatalogService:
    """Load the service view and enforce its external-consumer gates."""

    def __init__(self, db: Any):
        self.db = db
        self.manager = OntologyManagerService(db)

    async def _live_capabilities(self, *, project_id: int, ontology_id: int) -> list[dict[str, Any]]:
        entities = (
            await self.db.execute(
                select(OntologyEntity.id, OntologyEntity.entity_key).where(
                    OntologyEntity.project_id == int(project_id),
                    OntologyEntity.ontology_id == int(ontology_id),
                )
            )
        ).all()
        entity_keys = {int(row.id): str(row.entity_key or "") for row in entities}
        actions = (
            await self.db.execute(
                select(OntologyAction).where(
                    OntologyAction.project_id == int(project_id),
                    OntologyAction.ontology_id == int(ontology_id),
                )
            )
        ).scalars().all()
        functions = (
            await self.db.execute(
                select(OntologyFunction).where(
                    OntologyFunction.project_id == int(project_id),
                    OntologyFunction.ontology_id == int(ontology_id),
                )
            )
        ).scalars().all()
        version_ids = [int(row.published_version_id) for row in functions if row.published_version_id]
        versions = (
            await self.db.execute(
                select(OntologyFunctionVersion).where(OntologyFunctionVersion.id.in_(version_ids))
            )
        ).scalars().all() if version_ids else []
        versions_by_id = {int(row.id): row for row in versions}
        http_bindings: dict[tuple[str, int], dict[str, Any]] = {}
        datasource_ids: set[int] = set()
        for kind, rows in (("action", actions), ("function", functions)):
            for row in rows:
                if kind == "function" and str(row.execution_mode or "").strip().lower() == "sandbox_code":
                    continue
                implementation, error = _binding_projection(row.execution_binding, kind=kind)
                if error:
                    http_bindings[(kind, int(row.id))] = {"error": error}
                    continue
                http_bindings[(kind, int(row.id))] = implementation
                datasource_ids.add(int(implementation["datasource_id"]))
        datasources = (
            await self.db.execute(
                select(DataSource).where(
                    DataSource.project_id == int(project_id),
                    DataSource.id.in_(datasource_ids),
                )
            )
        ).scalars().all() if datasource_ids else []
        datasources_by_id = {int(row.id): row for row in datasources}
        result: list[dict[str, Any]] = []
        for kind, rows, key_field in (
            ("action", actions, "action_key"),
            ("function", functions, "function_key"),
        ):
            for row in rows:
                validation: dict[str, Any] = {}
                if kind == "function" and str(row.execution_mode or "").strip().lower() == "sandbox_code":
                    version = versions_by_id.get(int(row.published_version_id)) if row.published_version_id else None
                    if version is not None:
                        report = _mapping(version.validation_report)
                        compatibility_error = ""
                        try:
                            validate_function_version_compatibility(function=row, version=version)
                        except OntologyFunctionVersionError as exc:
                            compatibility_error = str(exc)
                        validation = {
                            "valid": bool(
                                version.status == "published"
                                and report.get("valid", True)
                                and not compatibility_error
                            ),
                            "function_version_id": int(version.id),
                            "level": "publish",
                            **({"message": compatibility_error} if compatibility_error else {}),
                        }
                    else:
                        validation = {"valid": False, "message": "Function 已发布代码版本不存在"}
                else:
                    raw_binding = http_bindings.get((kind, int(row.id)), {})
                    datasource = datasources_by_id.get(int(raw_binding.get("datasource_id") or 0))
                    validation = validate_http_implementation_binding(
                        row.execution_binding,
                        kind=kind,
                        datasource=datasource,
                    )
                result.append(
                    {
                        "kind": kind,
                        "key": str(getattr(row, key_field) or ""),
                        "entity_key": entity_keys.get(int(row.entity_id), ""),
                        "runtime_contract_digest": capability_runtime_contract_digest(
                            capability_contract_from_row(row, kind=kind),
                            kind=kind,
                        ),
                        "implementation_validation": validation,
                    }
                )
        return result

    async def load_catalog(
        self,
        *,
        project_id: int,
        ontology: Any,
        ontology_version_id: Any,
    ) -> dict[str, Any]:
        version = await self.manager.get_published_version(
            project_id=project_id,
            ontology_id=int(ontology.id),
            ontology_version_id=ontology_version_id,
        )
        registry = build_registry_package(ontology=ontology, version_record=version)
        bindings = [
            item for item in await self.manager.list_bindings(project_id=project_id, ontology_id=int(ontology.id))
            if int(item.get("ontology_version_id") or 0) == int(version.id)
        ]
        invocations = await self.manager.list_invocations(
            project_id=project_id,
            ontology_id=int(ontology.id),
            ontology_version_id=int(version.id),
            limit=500,
        )
        live = await self._live_capabilities(project_id=project_id, ontology_id=int(ontology.id))
        return build_ontology_service_catalog(
            registry_package=registry,
            live_capabilities=live,
            bindings=bindings,
            invocations=invocations,
        )

    async def load_registry_package(
        self,
        *,
        project_id: int,
        ontology: Any,
        ontology_version_id: Any,
    ) -> dict[str, Any]:
        """Load the immutable public semantic package for one published release."""

        version = await self.manager.get_published_version(
            project_id=project_id,
            ontology_id=int(ontology.id),
            ontology_version_id=ontology_version_id,
        )
        return build_registry_package(ontology=ontology, version_record=version)

    async def require_callable_service(
        self,
        *,
        project_id: int,
        ontology: Any,
        ontology_version_id: Any,
        consumer_key: str,
        environment_key: str,
        capability_kind: str,
        capability_key: str,
    ) -> dict[str, Any]:
        key = str(consumer_key or "").strip()
        environment = str(environment_key or "default").strip() or "default"
        if not key:
            raise ManagerServiceError("对外服务调用必须提供 consumer_key")
        binding = await self.require_active_consumer_binding(
            project_id=project_id,
            ontology_id=int(ontology.id),
            ontology_version_id=ontology_version_id,
            consumer_key=key,
            environment_key=environment,
        )
        catalog = await self.load_catalog(
            project_id=project_id,
            ontology=ontology,
            ontology_version_id=ontology_version_id,
        )
        kind = str(capability_kind or "").strip().lower()
        capability = next(
            (
                item for item in catalog["services"]
                if item["kind"] == kind and item["key"] == str(capability_key)
            ),
            None,
        )
        if capability is None:
            raise ManagerServiceError("指定能力不在该本体发布版本的服务目录中")
        if not capability["callable"]:
            reasons = "；".join(item["message"] for item in capability["blockers"])
            raise ManagerServiceError(f"本体服务当前不可调用：{reasons or '服务门禁未通过'}")
        return {
            "version_id": int(ontology_version_id),
            "binding_id": int(binding.id),
            "service": capability,
        }

    async def require_active_consumer_binding(
        self,
        *,
        project_id: int,
        ontology_id: int,
        ontology_version_id: Any,
        consumer_key: str,
        environment_key: str,
    ) -> OntologyApplicationBinding:
        version = await self.manager.get_published_version(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=ontology_version_id,
        )
        binding = await self.db.scalar(
            select(OntologyApplicationBinding).where(
                OntologyApplicationBinding.project_id == int(project_id),
                OntologyApplicationBinding.ontology_id == int(ontology_id),
                OntologyApplicationBinding.ontology_version_id == int(version.id),
                OntologyApplicationBinding.consumer_key == str(consumer_key),
                OntologyApplicationBinding.environment_key == str(environment_key or "default"),
                OntologyApplicationBinding.status == "active",
            )
        )
        if binding is None:
            raise ManagerServiceError("消费方没有激活的版本绑定，不能调用本体服务")
        return binding


__all__ = [
    "SERVICE_CATALOG_CONTRACT_VERSION",
    "OntologyServiceCatalogService",
    "build_ontology_service_catalog",
    "capability_runtime_contract",
    "capability_runtime_contract_digest",
    "project_external_service_catalog",
    "validate_http_implementation_binding",
]
