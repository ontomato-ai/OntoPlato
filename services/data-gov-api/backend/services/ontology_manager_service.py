"""Persistent control-plane service for ontology consumers and blueprints.

The structured ontology repository remains the semantic fact source.  This
service owns only the records around consuming a published release: an
application/environment binding, an immutable blueprint version, and a
credential-safe invocation observation.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    OntologyAppBlueprint,
    OntologyAppBlueprintVersion,
    OntologyApplicationBinding,
    OntologyApplicationBindingAudit,
    OntologyCapabilityInvocation,
    OntologyAction,
    OntologyFunction,
    OntologyMappingBundle,
    OntologyModel,
    OntologyVersion,
)
from app.time_utils import utc_now
from services.ontology_manager_runtime import (
    OntologyBindingError,
    build_blueprint_version_contract,
    build_impact_summary,
    sanitize_invocation_payload,
    validate_blueprint_definition,
    validate_published_version_binding,
)
from services.ontology_registry_service import build_registry_package
from services.ontology_action_view import ACTION_VIEW, action_index, validate_view


class ManagerServiceError(ValueError):
    """A user-facing invariant violation in the ontology manager."""


def validate_explicit_version_id(value: Any) -> int:
    """Reject implicit ``latest`` selection at every consumer boundary."""

    if value is None or str(value).strip() == "":
        raise ManagerServiceError("必须绑定明确的已发布版本")
    if isinstance(value, str) and value.strip().lower() == "latest":
        raise ManagerServiceError("生产消费者不能绑定 latest，必须选择明确的已发布版本")
    try:
        version_id = int(value)
    except (TypeError, ValueError) as exc:
        raise ManagerServiceError("ontology_version_id 必须是明确的已发布版本 ID") from exc
    if version_id <= 0:
        raise ManagerServiceError("ontology_version_id 必须是明确的已发布版本 ID")
    return version_id


def _snapshot_capability_keys(snapshot: Any, *, capability_kind: str) -> set[str]:
    """Collect the stable keys declared by one immutable release snapshot."""

    payload = snapshot if isinstance(snapshot, Mapping) else {}
    plural = f"{capability_kind}s"
    key_name = f"{capability_kind}_key"
    keys: set[str] = set()

    def collect(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, Mapping):
                continue
            key = str(item.get(key_name) or item.get("key") or "").strip()
            if key:
                keys.add(key)

    collect(payload.get(plural))
    for collection_name in ("classes", "entities", "objects"):
        entities = payload.get(collection_name)
        if not isinstance(entities, list):
            continue
        for entity in entities:
            if isinstance(entity, Mapping):
                collect(entity.get(plural))
    return keys


def ensure_release_contains_capability(
    version: Any,
    *,
    capability_kind: str,
    capability_key: str,
) -> bool:
    """Make live execution prove its capability existed in the bound release."""

    kind = str(capability_kind or "").strip().lower()
    key = str(capability_key or "").strip()
    if kind not in {"action", "function"} or not key:
        raise ManagerServiceError("调用能力必须提供 action/function 类型和稳定技术标识")
    if str(getattr(version, "release_kind", "") or "").strip().lower() != "published":
        raise ManagerServiceError("调用能力必须绑定已发布本体版本")
    if key not in _snapshot_capability_keys(getattr(version, "model_snapshot", None), capability_kind=kind):
        raise ManagerServiceError(f"能力 {kind}:{key} 不在绑定的本体发布版本中")
    return True


def _timestamp(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def serialize_application_binding(row: Any, *, version: Any | None = None) -> dict[str, Any]:
    """Project an application release binding without leaking ORM state."""

    ontology_version = None
    if version is not None:
        ontology_version = {
            "id": int(getattr(version, "id", 0) or 0),
            "version": str(getattr(version, "version", "") or ""),
        }
    return {
        "id": int(getattr(row, "id", 0) or 0),
        "project_id": int(getattr(row, "project_id", 0) or 0),
        "ontology_id": int(getattr(row, "ontology_id", 0) or 0),
        "ontology_version_id": int(getattr(row, "ontology_version_id", 0) or 0),
        "ontology_version": ontology_version,
        "mapping_bundle_id": getattr(row, "mapping_bundle_id", None),
        "consumer_key": str(getattr(row, "consumer_key", "") or ""),
        "display_name": str(getattr(row, "display_name", "") or ""),
        "consumer_type": str(getattr(row, "consumer_type", "application") or "application"),
        "environment_key": str(getattr(row, "environment_key", "default") or "default"),
        "status": str(getattr(row, "status", "") or ""),
        "metadata_json": sanitize_invocation_payload(getattr(row, "metadata_json", None) or {}),
        "created_at": _timestamp(getattr(row, "created_at", None)),
        "updated_at": _timestamp(getattr(row, "updated_at", None)),
    }


def serialize_blueprint_version(row: Any) -> dict[str, Any]:
    """Serialize one immutable, version-bound AppBlueprint revision."""

    return {
        "id": int(getattr(row, "id", 0) or 0),
        "blueprint_id": int(getattr(row, "blueprint_id", 0) or 0),
        "project_id": int(getattr(row, "project_id", 0) or 0),
        "ontology_id": int(getattr(row, "ontology_id", 0) or 0),
        "ontology_version_id": int(getattr(row, "ontology_version_id", 0) or 0),
        "version_no": int(getattr(row, "version_no", 0) or 0),
        "definition": sanitize_invocation_payload(getattr(row, "definition", None) or {}),
        "content_hash": str(getattr(row, "content_hash", "") or ""),
        "change_summary": str(getattr(row, "change_summary", "") or ""),
        "status": str(getattr(row, "status", "") or ""),
        "created_at": _timestamp(getattr(row, "created_at", None)),
        "published_at": _timestamp(getattr(row, "published_at", None)),
    }


def serialize_blueprint(row: Any, *, versions: Iterable[Any] = ()) -> dict[str, Any]:
    return {
        "id": int(getattr(row, "id", 0) or 0),
        "project_id": int(getattr(row, "project_id", 0) or 0),
        "ontology_id": int(getattr(row, "ontology_id", 0) or 0),
        "blueprint_key": str(getattr(row, "blueprint_key", "") or ""),
        "display_name": str(getattr(row, "display_name", "") or ""),
        "description": str(getattr(row, "description", "") or ""),
        "status": str(getattr(row, "status", "draft") or "draft"),
        "draft_version_id": getattr(row, "draft_version_id", None),
        "published_version_id": getattr(row, "published_version_id", None),
        "created_at": _timestamp(getattr(row, "created_at", None)),
        "updated_at": _timestamp(getattr(row, "updated_at", None)),
        "versions": [serialize_blueprint_version(item) for item in versions],
    }


def build_capability_invocation_record(
    *,
    project_id: int,
    ontology_id: int,
    ontology_version_id: int | None,
    capability_kind: str,
    capability_key: str,
    status: str,
    success: bool,
    payload: Mapping[str, Any] | None,
    result: Mapping[str, Any] | None,
    execution_id: str | None = None,
    idempotency_key: str | None = None,
    source_consumer_key: str | None = None,
    entity_id: int | None = None,
    user_id: int | None = None,
    conversation_id: str | None = None,
    duration_ms: int | None = None,
) -> dict[str, Any]:
    """Build a safe audit payload that can be committed by ToolGateway."""

    result_payload = dict(result or {})
    error = result_payload.get("error") if isinstance(result_payload.get("error"), Mapping) else {}
    return {
        "project_id": int(project_id),
        "ontology_id": int(ontology_id),
        "ontology_version_id": int(ontology_version_id) if ontology_version_id else None,
        "entity_id": int(entity_id) if entity_id else None,
        "capability_kind": str(capability_kind),
        "capability_key": str(capability_key),
        "source_consumer_key": str(source_consumer_key or "").strip() or None,
        "execution_id": str(execution_id or "").strip() or None,
        "idempotency_key": str(idempotency_key or "").strip() or None,
        "status": str(status or "unknown"),
        "success": bool(success),
        "request_summary": sanitize_invocation_payload(dict(payload or {})),
        "result_summary": sanitize_invocation_payload(result_payload),
        "error_code": str(error.get("code") or "").strip() or None,
        "duration_ms": int(duration_ms) if duration_ms is not None else None,
        "conversation_id": str(conversation_id or "").strip() or None,
        "user_id": int(user_id) if user_id else None,
    }


class OntologyManagerService:
    """Write/read control-plane records with published-version invariants."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_published_version(
        self,
        *,
        project_id: int,
        ontology_id: int,
        ontology_version_id: Any,
    ) -> OntologyVersion:
        version_id = validate_explicit_version_id(ontology_version_id)
        record = await self.db.scalar(
            select(OntologyVersion)
            .join(OntologyModel, OntologyModel.id == OntologyVersion.ontology_id)
            .where(
                OntologyVersion.id == version_id,
                OntologyVersion.ontology_id == int(ontology_id),
                OntologyVersion.release_kind == "published",
                OntologyModel.project_id == int(project_id),
            )
        )
        if record is None:
            raise ManagerServiceError("指定的本体版本不存在、不属于当前项目，或尚未发布")
        scoped = SimpleNamespace(
            id=record.id,
            ontology_id=record.ontology_id,
            project_id=project_id,
            version=record.version,
            release_kind=record.release_kind,
            change_details=record.change_details,
        )
        try:
            validate_published_version_binding(scoped, project_id=int(project_id), ontology_id=int(ontology_id))
        except OntologyBindingError as exc:
            raise ManagerServiceError(str(exc)) from exc
        return record

    async def _validate_mapping_bundle(
        self,
        *,
        project_id: int,
        ontology_id: int,
        mapping_bundle_id: Any,
    ) -> int | None:
        if mapping_bundle_id in (None, ""):
            return None
        try:
            bundle_id = int(mapping_bundle_id)
        except (TypeError, ValueError) as exc:
            raise ManagerServiceError("mapping_bundle_id 必须是有效映射包 ID") from exc
        row = await self.db.scalar(
            select(OntologyMappingBundle).where(
                OntologyMappingBundle.id == bundle_id,
                OntologyMappingBundle.project_id == int(project_id),
                OntologyMappingBundle.ontology_id == int(ontology_id),
            )
        )
        if row is None:
            raise ManagerServiceError("映射包不存在或不属于当前项目本体")
        return bundle_id

    async def list_bindings(self, *, project_id: int, ontology_id: int) -> list[dict[str, Any]]:
        rows = (
            await self.db.execute(
                select(OntologyApplicationBinding, OntologyVersion)
                .join(OntologyVersion, OntologyVersion.id == OntologyApplicationBinding.ontology_version_id)
                .where(
                    OntologyApplicationBinding.project_id == int(project_id),
                    OntologyApplicationBinding.ontology_id == int(ontology_id),
                )
                .order_by(OntologyApplicationBinding.consumer_key.asc(), OntologyApplicationBinding.environment_key.asc())
            )
        ).all()
        return [serialize_application_binding(binding, version=version) for binding, version in rows]

    async def save_binding(
        self,
        *,
        project_id: int,
        ontology_id: int,
        data: Mapping[str, Any],
        user_id: int | None,
    ) -> dict[str, Any]:
        values = dict(data or {})
        consumer_key = str(values.get("consumer_key") or "").strip()
        environment_key = str(values.get("environment_key") or "default").strip() or "default"
        display_name = str(values.get("display_name") or "").strip()
        if not consumer_key or not display_name:
            raise ManagerServiceError("应用绑定必须提供 consumer_key 和 display_name")
        version = await self.get_published_version(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=values.get("ontology_version_id"),
        )
        mapping_bundle_id = await self._validate_mapping_bundle(
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_bundle_id=values.get("mapping_bundle_id"),
        )
        row = await self.db.scalar(
            select(OntologyApplicationBinding).where(
                OntologyApplicationBinding.project_id == int(project_id),
                OntologyApplicationBinding.consumer_key == consumer_key,
                OntologyApplicationBinding.environment_key == environment_key,
            )
        )
        created = row is None
        if row is None:
            row = OntologyApplicationBinding(
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                ontology_version_id=int(version.id),
                consumer_key=consumer_key,
                display_name=display_name,
                consumer_type=str(values.get("consumer_type") or "application"),
                environment_key=environment_key,
                status=str(values.get("status") or "active"),
                mapping_bundle_id=mapping_bundle_id,
                metadata_json=sanitize_invocation_payload(values.get("metadata_json") or {}),
                created_by=user_id,
                updated_by=user_id,
            )
            self.db.add(row)
            await self.db.flush()
        else:
            row.ontology_id = int(ontology_id)
            row.ontology_version_id = int(version.id)
            row.display_name = display_name
            row.consumer_type = str(values.get("consumer_type") or row.consumer_type or "application")
            row.status = str(values.get("status") or row.status or "active")
            row.mapping_bundle_id = mapping_bundle_id
            row.metadata_json = sanitize_invocation_payload(values.get("metadata_json") or {})
            row.updated_by = user_id
            await self.db.flush()
        self.db.add(
            OntologyApplicationBindingAudit(
                binding_id=int(row.id),
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                ontology_version_id=int(version.id),
                event_type="created" if created else "updated",
                details={
                    "consumer_key": consumer_key,
                    "environment_key": environment_key,
                    "mapping_bundle_id": mapping_bundle_id,
                    "status": row.status,
                },
                created_by=user_id,
            )
        )
        await self.db.flush()
        return serialize_application_binding(row, version=version)

    async def set_binding_status(
        self,
        *,
        project_id: int,
        ontology_id: int,
        binding_id: int,
        status: str,
        user_id: int | None,
    ) -> dict[str, Any]:
        row = await self.db.scalar(
            select(OntologyApplicationBinding).where(
                OntologyApplicationBinding.id == int(binding_id),
                OntologyApplicationBinding.project_id == int(project_id),
                OntologyApplicationBinding.ontology_id == int(ontology_id),
            )
        )
        if row is None:
            raise ManagerServiceError("应用绑定不存在")
        value = str(status or "").strip().lower()
        if value not in {"active", "paused", "retired"}:
            raise ManagerServiceError("应用绑定状态仅支持 active、paused 或 retired")
        row.status = value
        row.updated_by = user_id
        self.db.add(
            OntologyApplicationBindingAudit(
                binding_id=int(row.id),
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                ontology_version_id=int(row.ontology_version_id),
                event_type="status_changed",
                details={"status": value},
                created_by=user_id,
            )
        )
        await self.db.flush()
        version = await self.get_published_version(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=row.ontology_version_id,
        )
        return serialize_application_binding(row, version=version)

    async def impact_summary(
        self,
        *,
        project_id: int,
        ontology_id: int,
        ontology_version_id: Any,
    ) -> dict[str, Any]:
        version = await self.get_published_version(
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_version_id=ontology_version_id,
        )
        bindings = (
            await self.db.execute(
                select(
                    OntologyApplicationBinding.consumer_key,
                    OntologyApplicationBinding.environment_key,
                    OntologyApplicationBinding.status,
                ).where(
                    OntologyApplicationBinding.project_id == int(project_id),
                    OntologyApplicationBinding.ontology_id == int(ontology_id),
                    OntologyApplicationBinding.ontology_version_id == int(version.id),
                )
            )
        ).mappings().all()
        blueprints = (
            await self.db.execute(
                select(OntologyAppBlueprint.blueprint_key, OntologyAppBlueprintVersion.version_no, OntologyAppBlueprintVersion.status)
                .join(OntologyAppBlueprint, OntologyAppBlueprint.id == OntologyAppBlueprintVersion.blueprint_id)
                .where(
                    OntologyAppBlueprintVersion.project_id == int(project_id),
                    OntologyAppBlueprint.ontology_id == int(ontology_id),
                    OntologyAppBlueprintVersion.ontology_version_id == int(version.id),
                )
            )
        ).mappings().all()
        invocations = (
            await self.db.execute(
                select(
                    OntologyCapabilityInvocation.capability_kind,
                    OntologyCapabilityInvocation.capability_key,
                    OntologyCapabilityInvocation.status,
                ).where(
                    OntologyCapabilityInvocation.project_id == int(project_id),
                    OntologyCapabilityInvocation.ontology_id == int(ontology_id),
                    OntologyCapabilityInvocation.ontology_version_id == int(version.id),
                )
            )
        ).mappings().all()
        return build_impact_summary(
            ontology_id=int(ontology_id),
            version_id=int(version.id),
            bindings=bindings,
            blueprints=[
                {"blueprint_key": item["blueprint_key"], "version": item["version_no"], "status": item["status"]}
                for item in blueprints
            ],
            invocations=invocations,
        )

    async def _release_actions(self, project_id, ontology, release_id):
        release = await self.get_published_version(project_id=project_id, ontology_id=ontology.id, ontology_version_id=release_id)
        return action_index(build_registry_package(ontology=ontology, version_record=release))

    async def action_views(self, *, project_id, ontology, release_id, entity_key, compare_id=None):
        actions = await self._release_actions(project_id, ontology, release_id)
        candidate = None if compare_id is None else await self._release_actions(project_id, ontology, compare_id)
        versions = (await self.db.execute(select(OntologyAppBlueprintVersion).where(
            OntologyAppBlueprintVersion.project_id == project_id, OntologyAppBlueprintVersion.ontology_id == ontology.id,
            OntologyAppBlueprintVersion.ontology_version_id == release_id,
            OntologyAppBlueprintVersion.definition["schema_version"].as_string() == ACTION_VIEW,
        ).order_by(OntologyAppBlueprintVersion.id))).scalars().all()
        paths = []
        for row in versions:
            try:
                page = validate_view(row.definition)["pages"][0]
            except OntologyBindingError:
                continue
            key = page["capabilities"][0]["key"]
            action = actions.get(key)
            if not action or action["entity_key"] != entity_key:
                continue
            other = candidate.get(key) if candidate is not None else None
            comparison = (None if candidate is None else "unavailable" if not other else
                          "changed" if (other["entity_key"], other["digest"]) != (entity_key, action["digest"]) else "unchanged")
            paths.append({"blueprint_id": row.blueprint_id, "version_id": row.id, "version_no": row.version_no,
                          "entity_key": entity_key, "action_key": key, "page_key": page["key"], "title": page["title"],
                          "status": row.status, "comparison": comparison})
        return {"ontology_version_id": release_id, "compare_version_id": compare_id, "paths": paths,
                "actions": [{"key": key, "label": item["label"]} for key, item in actions.items() if item["entity_key"] == entity_key]}

    async def resolve_product_action(self, *, project_id, ontology, view_version_id):
        row = await self.db.scalar(select(OntologyAppBlueprintVersion).where(
            OntologyAppBlueprintVersion.id == view_version_id, OntologyAppBlueprintVersion.project_id == project_id,
            OntologyAppBlueprintVersion.ontology_id == ontology.id, OntologyAppBlueprintVersion.status == "published",
        ))
        if row is None or (row.definition or {}).get("schema_version") != ACTION_VIEW:
            raise ManagerServiceError("操作页版本不存在或尚未发布")
        actions = await self._release_actions(project_id, ontology, row.ontology_version_id)
        try:
            page = validate_view(row.definition)["pages"][0]
        except OntologyBindingError as exc:
            raise ManagerServiceError(str(exc)) from exc
        action = actions.get(page["capabilities"][0]["key"])
        if not action:
            raise ManagerServiceError("绑定的发布版本未提供此 Action")
        return {"ontology_version_id": row.ontology_version_id, "entity_key": action["entity_key"],
                "capability_kind": "action", "capability_key": action["action_key"],
                "_expected_capability_contract_digest": action["digest"]}

    async def list_blueprints(self, *, project_id: int, ontology_id: int) -> list[dict[str, Any]]:
        rows = (
            await self.db.execute(
                select(OntologyAppBlueprint)
                .where(
                    OntologyAppBlueprint.project_id == int(project_id),
                    OntologyAppBlueprint.ontology_id == int(ontology_id),
                )
                .order_by(OntologyAppBlueprint.blueprint_key.asc())
            )
        ).scalars().all()
        if not rows:
            return []
        ids = [int(item.id) for item in rows]
        versions = (
            await self.db.execute(
                select(OntologyAppBlueprintVersion)
                .where(OntologyAppBlueprintVersion.blueprint_id.in_(ids))
                .order_by(OntologyAppBlueprintVersion.version_no.desc())
            )
        ).scalars().all()
        grouped: dict[int, list[Any]] = {key: [] for key in ids}
        for version in versions:
            grouped.setdefault(int(version.blueprint_id), []).append(version)
        return [serialize_blueprint(item, versions=grouped.get(int(item.id), [])) for item in rows]

    async def create_blueprint(
        self,
        *,
        project_id: int,
        ontology: OntologyModel,
        data: Mapping[str, Any],
        user_id: int | None,
    ) -> dict[str, Any]:
        values = dict(data or {})
        key = str(values.get("blueprint_key") or "").strip()
        display_name = str(values.get("display_name") or "").strip()
        if not key or not display_name:
            raise ManagerServiceError("应用蓝图必须提供 blueprint_key 和 display_name")
        version = await self.get_published_version(
            project_id=project_id,
            ontology_id=int(ontology.id),
            ontology_version_id=values.get("ontology_version_id"),
        )
        registry = build_registry_package(ontology=ontology, version_record=version)
        try:
            definition = validate_blueprint_definition(values.get("definition") or {}, registry_package=registry)
        except OntologyBindingError as exc:
            raise ManagerServiceError(str(exc)) from exc
        existing = await self.db.scalar(
            select(OntologyAppBlueprint).where(
                OntologyAppBlueprint.project_id == int(project_id),
                OntologyAppBlueprint.blueprint_key == key,
            )
        )
        if existing is not None:
            raise ManagerServiceError("应用蓝图技术标识已存在")
        blueprint = OntologyAppBlueprint(
            project_id=int(project_id),
            ontology_id=int(ontology.id),
            blueprint_key=key,
            display_name=display_name,
            description=str(values.get("description") or "").strip() or None,
            status="draft",
            created_by=user_id,
            updated_by=user_id,
        )
        self.db.add(blueprint)
        await self.db.flush()
        contract = build_blueprint_version_contract(
            blueprint_key=key,
            version_no=1,
            ontology_version_id=int(version.id),
            definition=definition,
        )
        blueprint_version = OntologyAppBlueprintVersion(
            blueprint_id=int(blueprint.id),
            project_id=int(project_id),
            ontology_id=int(ontology.id),
            ontology_version_id=int(version.id),
            version_no=1,
            definition=contract["definition"],
            content_hash=contract["content_hash"],
            change_summary=str(values.get("change_summary") or "").strip() or None,
            status="draft",
            created_by=user_id,
        )
        self.db.add(blueprint_version)
        await self.db.flush()
        blueprint.draft_version_id = int(blueprint_version.id)
        await self.db.flush()
        return serialize_blueprint(blueprint, versions=[blueprint_version])

    async def create_blueprint_version(
        self,
        *,
        project_id: int,
        ontology: OntologyModel,
        blueprint_id: int,
        data: Mapping[str, Any],
        user_id: int | None,
    ) -> dict[str, Any]:
        blueprint = await self.db.scalar(
            select(OntologyAppBlueprint).where(
                OntologyAppBlueprint.id == int(blueprint_id),
                OntologyAppBlueprint.project_id == int(project_id),
                OntologyAppBlueprint.ontology_id == int(ontology.id),
            )
        )
        if blueprint is None:
            raise ManagerServiceError("应用蓝图不存在")
        values = dict(data or {})
        version = await self.get_published_version(
            project_id=project_id,
            ontology_id=int(ontology.id),
            ontology_version_id=values.get("ontology_version_id"),
        )
        registry = build_registry_package(ontology=ontology, version_record=version)
        try:
            definition = validate_blueprint_definition(values.get("definition") or {}, registry_package=registry)
        except OntologyBindingError as exc:
            raise ManagerServiceError(str(exc)) from exc
        last_number = await self.db.scalar(
            select(func.max(OntologyAppBlueprintVersion.version_no)).where(
                OntologyAppBlueprintVersion.blueprint_id == int(blueprint.id)
            )
        )
        version_no = int(last_number or 0) + 1
        contract = build_blueprint_version_contract(
            blueprint_key=blueprint.blueprint_key,
            version_no=version_no,
            ontology_version_id=int(version.id),
            definition=definition,
        )
        row = OntologyAppBlueprintVersion(
            blueprint_id=int(blueprint.id),
            project_id=int(project_id),
            ontology_id=int(ontology.id),
            ontology_version_id=int(version.id),
            version_no=version_no,
            definition=contract["definition"],
            content_hash=contract["content_hash"],
            change_summary=str(values.get("change_summary") or "").strip() or None,
            status="draft",
            created_by=user_id,
        )
        self.db.add(row)
        await self.db.flush()
        blueprint.draft_version_id = int(row.id)
        blueprint.status = "draft"
        blueprint.updated_by = user_id
        await self.db.flush()
        return serialize_blueprint_version(row)

    async def publish_blueprint_version(
        self,
        *,
        project_id: int,
        ontology_id: int,
        blueprint_id: int,
        version_id: int,
        user_id: int | None,
    ) -> dict[str, Any]:
        row = await self.db.scalar(
            select(OntologyAppBlueprintVersion)
            .join(OntologyAppBlueprint, OntologyAppBlueprint.id == OntologyAppBlueprintVersion.blueprint_id)
            .where(
                OntologyAppBlueprintVersion.id == int(version_id),
                OntologyAppBlueprintVersion.blueprint_id == int(blueprint_id),
                OntologyAppBlueprintVersion.project_id == int(project_id),
                OntologyAppBlueprintVersion.ontology_id == int(ontology_id),
            )
        )
        if row is None:
            raise ManagerServiceError("应用蓝图版本不存在")
        if str(row.status or "").lower() == "published":
            return serialize_blueprint_version(row)
        if str(row.status or "").lower() != "draft":
            raise ManagerServiceError("只有草稿应用蓝图版本可以发布")
        release = await self.get_published_version(
            project_id=project_id, ontology_id=ontology_id, ontology_version_id=row.ontology_version_id,
        )
        if (row.definition or {}).get("schema_version") == ACTION_VIEW:
            registry = build_registry_package(ontology=SimpleNamespace(id=ontology_id, project_id=project_id), version_record=release)
            try:
                validate_view(row.definition, registry)
            except OntologyBindingError as exc:
                raise ManagerServiceError(str(exc)) from exc
        blueprint = await self.db.scalar(
            select(OntologyAppBlueprint).where(OntologyAppBlueprint.id == int(blueprint_id))
        )
        if blueprint is None:
            raise ManagerServiceError("应用蓝图不存在")
        row.status = "published"
        row.published_by = user_id
        row.published_at = utc_now()
        blueprint.published_version_id = int(row.id)
        blueprint.draft_version_id = None
        blueprint.status = "published"
        blueprint.updated_by = user_id
        await self.db.flush()
        return serialize_blueprint_version(row)

    async def record_invocation(self, **kwargs: Any) -> OntologyCapabilityInvocation:
        payload = build_capability_invocation_record(**kwargs)
        row = OntologyCapabilityInvocation(**payload)
        self.db.add(row)
        await self.db.flush()
        return row

    async def update_capability_runtime_feedback(
        self,
        *,
        project_id: int,
        ontology_id: int,
        capability_kind: str,
        capability_key: str,
        status: str,
        success: bool,
        duration_ms: int | None = None,
        error_code: str | None = None,
    ) -> None:
        """Update bounded runtime feedback on the live capability declaration."""

        kind = str(capability_kind or "").strip().lower()
        model = OntologyAction if kind == "action" else OntologyFunction
        key_field = model.action_key if kind == "action" else model.function_key
        row = await self.db.scalar(
            select(model).where(
                model.project_id == int(project_id),
                model.ontology_id == int(ontology_id),
                key_field == str(capability_key),
            )
        )
        if row is None:
            return
        feedback = dict(getattr(row, "runtime_feedback", None) or {})
        feedback["invocation_count"] = int(feedback.get("invocation_count") or 0) + 1
        count_key = "success_count" if success else "failure_count"
        feedback[count_key] = int(feedback.get(count_key) or 0) + 1
        feedback["last_status"] = str(status or "unknown")
        if duration_ms is not None:
            feedback["last_duration_ms"] = max(0, int(duration_ms))
        if error_code:
            feedback["last_error_code"] = str(error_code)
        feedback["last_invoked_at"] = utc_now().isoformat()
        row.runtime_feedback = feedback
        await self.db.flush()

    async def list_invocations(
        self,
        *,
        project_id: int,
        ontology_id: int,
        ontology_version_id: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        stmt = select(OntologyCapabilityInvocation).where(
            OntologyCapabilityInvocation.project_id == int(project_id),
            OntologyCapabilityInvocation.ontology_id == int(ontology_id),
        )
        if ontology_version_id is not None:
            stmt = stmt.where(OntologyCapabilityInvocation.ontology_version_id == int(ontology_version_id))
        rows = (
            await self.db.execute(stmt.order_by(OntologyCapabilityInvocation.created_at.desc()).limit(max(1, min(int(limit), 500))))
        ).scalars().all()
        return [
            {
                "id": int(item.id),
                "ontology_version_id": item.ontology_version_id,
                "entity_id": item.entity_id,
                "capability_kind": item.capability_kind,
                "capability_key": item.capability_key,
                "source_consumer_key": item.source_consumer_key,
                "execution_id": item.execution_id,
                "idempotency_key": item.idempotency_key,
                "status": item.status,
                "success": bool(item.success),
                "request_summary": sanitize_invocation_payload(item.request_summary or {}),
                "result_summary": sanitize_invocation_payload(item.result_summary or {}),
                "error_code": item.error_code,
                "duration_ms": item.duration_ms,
                "conversation_id": item.conversation_id,
                "created_at": _timestamp(item.created_at),
            }
            for item in rows
        ]


__all__ = [
    "ManagerServiceError",
    "OntologyManagerService",
    "build_capability_invocation_record",
    "ensure_release_contains_capability",
    "serialize_application_binding",
    "serialize_blueprint",
    "serialize_blueprint_version",
    "validate_explicit_version_id",
]
