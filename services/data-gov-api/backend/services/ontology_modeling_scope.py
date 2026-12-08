"""Project-level source-scope resolution for ontology modeling."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote

from sqlalchemy import or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DataSource,
    AuditLog,
    OntologyFieldMapping,
    OntologyAttribute,
    OntologyEntity,
    OntologyMappingRuleVersion,
    OntologyModel,
    OntologyModelingEvidenceAnalysis,
    OntologyModelingScopeRule,
    OntologyModelingScopeState,
    OntologyRelationship,
    Project,
    TableSchema,
)


from services.modeling_operation_feedback import scope_feedback, valid_decision_ref

INCLUDE = "include"
EXCLUDE = "exclude"
INHERIT = "inherit"


class ModelingScopeError(ValueError):
    """A stable business error raised by modeling-scope services."""

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


async def can_edit_modeling_scope(db, user, project_id):
    from app.services.authz.authorization_service import AuthorizationService
    if not user or not user.is_active or user.status != "active":
        return False
    return user.is_superuser or await AuthorizationService(db).has_permission(
        user=user, permission_code='datasource.manage', scope_type='project', scope_id=project_id)


async def require_scope_tool_actor(db, user_id, project_id):
    from app.models import User
    from app.exceptions import NotFoundException
    from app.services.authz.project_access import verify_project_access
    user = await db.get(User, user_id, populate_existing=True) if user_id else None
    if not await can_edit_modeling_scope(db, user, project_id):
        raise ModelingScopeError('modeling_scope_forbidden', '需要当前用户拥有本项目的建模范围编辑权限。')
    try:
        await verify_project_access(project_id, user, db)
    except NotFoundException as exc:
        raise ModelingScopeError('modeling_scope_forbidden', '项目不可访问。') from exc


@dataclass(frozen=True)
class ScopeInventoryItem:
    resource_key: str
    parent_key: str | None
    depth: int
    target_type: str
    datasource_id: int
    table_schema_id: int | None = None
    table_name: str | None = None
    table_ref: str | None = None
    schema_name: str | None = None
    field_name: str | None = None
    field_key: str | None = None
    display_name: str | None = None
    resource_snapshot: Mapping[str, Any] | None = None

    def to_record(self) -> dict[str, Any]:
        record = asdict(self)
        record["resource_snapshot"] = dict(self.resource_snapshot or {})
        return record


@dataclass(frozen=True)
class EffectiveScope:
    resource_key: str
    direct_state: str
    effective_state: str
    inherited_from: str | None
    descendant_state: str | None
    reason: str | None
    include_exception_count: int = 0
    exclude_exception_count: int = 0

    def to_record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ResolvedProjectScope:
    project_id: int
    revision: int
    scope_hash: str
    inventory: tuple[ScopeInventoryItem, ...]
    by_resource_key: Mapping[str, EffectiveScope]
    stale_rules: tuple[OntologyModelingScopeRule, ...] = ()

    def get(self, resource_key: str) -> EffectiveScope | None:
        return self.by_resource_key.get(resource_key)

    def is_excluded(self, resource_key: str) -> bool:
        item = self.get(resource_key)
        return bool(item and item.effective_state == EXCLUDE)

    def to_record(self) -> dict[str, Any]:
        resolved_items = []
        hidden = {item.resource_key for item in self.inventory if (item.resource_snapshot or {}).get("preparation_partition")}
        for item in self.inventory:
            if item.resource_key in hidden or item.parent_key in hidden:
                continue
            scope = self.by_resource_key[item.resource_key]
            resolved_items.append({**item.to_record(), **scope.to_record()})
        return {
            "project_id": self.project_id,
            "revision": self.revision,
            "scope_hash": self.scope_hash,
            "items": resolved_items,
            "stale_rules": [_rule_record(rule) for rule in self.stale_rules],
        }


def _rule_record(rule: OntologyModelingScopeRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "project_id": rule.project_id,
        "datasource_id": rule.datasource_id,
        "table_schema_id": rule.table_schema_id,
        "target_type": rule.target_type,
        "resource_key": rule.resource_key,
        "field_key": rule.field_key,
        "directive": rule.directive,
        "reason": rule.reason,
        "resource_snapshot": dict(rule.resource_snapshot or {}),
        "stale_at": rule.stale_at.isoformat() if rule.stale_at else None,
        "stale_reason": rule.stale_reason,
    }


def resolve_effective_scope(
    inventory: Sequence[ScopeInventoryItem] | Sequence[Any],
    rules: Iterable[OntologyModelingScopeRule] | Iterable[Any],
) -> dict[str, EffectiveScope]:
    """Resolve explicit rules using field > table > datasource inheritance."""

    direct_rules = {
        str(rule.resource_key): rule
        for rule in rules
        if getattr(rule, "stale_at", None) is None
        and str(getattr(rule, "directive", "")) in {INCLUDE, EXCLUDE}
    }
    ordered = sorted(inventory, key=lambda item: (int(item.depth), str(item.resource_key)))
    resolved: dict[str, EffectiveScope] = {}
    children: dict[str, list[str]] = {}
    for item in ordered:
        key = str(item.resource_key)
        parent_key = str(item.parent_key) if item.parent_key else None
        rule = direct_rules.get(key)
        parent = resolved.get(parent_key) if parent_key else None
        if rule is not None:
            direct_state = str(rule.directive)
            effective_state = direct_state
            inherited_from = None
            reason = str(getattr(rule, "reason", "") or "") or None
        elif parent is not None:
            direct_state = INHERIT
            effective_state = parent.effective_state
            inherited_from = parent_key
            reason = parent.reason
        else:
            direct_state = INHERIT
            effective_state = INCLUDE
            inherited_from = None
            reason = None
        resolved[key] = EffectiveScope(
            resource_key=key,
            direct_state=direct_state,
            effective_state=effective_state,
            inherited_from=inherited_from,
            descendant_state=None,
            reason=reason,
        )
        if parent_key:
            children.setdefault(parent_key, []).append(key)

    def leaf_states(key: str) -> set[str]:
        child_keys = children.get(key, [])
        if not child_keys:
            return {resolved[key].effective_state}
        result: set[str] = set()
        for child_key in child_keys:
            result.update(leaf_states(child_key))
        return result

    for key, child_keys in children.items():
        if not child_keys:
            continue
        states = leaf_states(key)
        descendant_state = (
            "mixed"
            if len(states) > 1
            else "all_included"
            if INCLUDE in states
            else "all_excluded"
        )
        descendant_keys: set[str] = set()

        def collect_descendants(parent_key: str) -> None:
            for child_key in children.get(parent_key, []):
                descendant_keys.add(child_key)
                collect_descendants(child_key)

        collect_descendants(key)
        resolved[key] = replace(
            resolved[key],
            descendant_state=descendant_state,
            include_exception_count=sum(
                1 for child_key in descendant_keys if resolved[child_key].direct_state == INCLUDE
            ),
            exclude_exception_count=sum(
                1 for child_key in descendant_keys if resolved[child_key].direct_state == EXCLUDE
            ),
        )
    return resolved


def compute_row_scope_fingerprint(rows: Sequence[Mapping[str, Any]]) -> str:
    """行范围（排除条件）指纹：与结构范围一起构成 scope_hash。

    `rows` 每项 `{resource_key, match_mode, exclusions}`；空列表返回空串（= 无行范围）。
    行范围不参与 inventory（它是数据源 config 上的状态），但**必须参与 scope_hash**，
    否则改了行规则不会让本体完成度/映射 IR/发布校验失效。
    """
    payload = []
    for row in rows or []:
        exclusions = row.get("exclusions") or []
        normalized = [
            [str(item.get("column") or ""), str(item.get("op") or ""), item.get("value")]
            for item in exclusions
            if isinstance(item, Mapping) and item.get("column")
        ]
        if not normalized:
            continue
        payload.append([
            str(row.get("resource_key") or ""),
            str(row.get("match_mode") or "any"),
            sorted(normalized, key=lambda item: json.dumps(item, ensure_ascii=True, sort_keys=True, default=str)),
        ])
    if not payload:
        return ""
    payload.sort(key=lambda item: item[0])
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def compute_scope_hash(
    inventory: Sequence[ScopeInventoryItem] | Sequence[Any],
    resolved: Mapping[str, EffectiveScope],
    row_scope_fingerprint: str = "",
) -> str:
    """Hash only inventory identity and effective state, never governance prose.

    `row_scope_fingerprint` 非空时追加进 payload —— **无行范围的项目 hash 与历史完全一致**
    （兼容存量），有行范围时才参与，避免"改了行规则却不失效"。
    """

    payload = [
        (str(item.resource_key), resolved[str(item.resource_key)].effective_state)
        for item in sorted(inventory, key=lambda row: str(row.resource_key))
    ]
    if row_scope_fingerprint:
        payload.append(["__row_scope__", str(row_scope_fingerprint)])
    encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def compute_impact_hash(
    *,
    expected_revision: int,
    changes: Sequence[Mapping[str, Any]],
    dependencies: Sequence[Mapping[str, Any]],
    effective_changes: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Bind a preview to one revision and deterministic dependency snapshot."""

    payload = {
        "expected_revision": int(expected_revision),
        "changes": sorted(
            [dict(item) for item in changes],
            key=lambda item: json.dumps(item, ensure_ascii=True, sort_keys=True),
        ),
        "effective_changes": sorted(
            [dict(item) for item in effective_changes],
            key=lambda item: json.dumps(item, ensure_ascii=True, sort_keys=True),
        ),
        "dependencies": sorted(
            [dict(item) for item in dependencies],
            key=lambda item: json.dumps(item, ensure_ascii=True, sort_keys=True),
        ),
    }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


_CONFLICT_IDENTITY_IGNORED_KEYS = {
    "compiled_scope_hashes",
    "current_scope_hash",
    "excluded_sources",
    "message",
    "severity",
    "stale_rule_version_count",
}


def conflict_identity(conflict: Mapping[str, Any]) -> str:
    """Build a stable identity that survives scope-hash refreshes and wording changes."""

    stable = {
        str(key): value
        for key, value in conflict.items()
        if str(key) not in _CONFLICT_IDENTITY_IGNORED_KEYS
    }
    return json.dumps(stable, ensure_ascii=True, sort_keys=True, default=str, separators=(",", ":"))


def classify_scope_conflicts(
    baseline: Sequence[Mapping[str, Any]],
    after: Sequence[Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Separate existing, newly introduced, and resolved dependencies for a preview."""

    baseline_by_identity: dict[str, list[dict[str, Any]]] = {}
    after_by_identity: dict[str, list[dict[str, Any]]] = {}
    for item in baseline:
        baseline_by_identity.setdefault(conflict_identity(item), []).append(dict(item))
    for item in after:
        after_by_identity.setdefault(conflict_identity(item), []).append(dict(item))

    existing: list[dict[str, Any]] = []
    newly_introduced: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    for identity, items in after_by_identity.items():
        (existing if identity in baseline_by_identity else newly_introduced).extend(items)
    for identity, items in baseline_by_identity.items():
        if identity not in after_by_identity:
            resolved.extend(items)
    return {
        "existing": existing,
        "new": newly_introduced,
        "resolved": resolved,
    }


def mapping_rule_scope_conflicts(
    versions: Sequence[OntologyMappingRuleVersion] | Sequence[Any],
    scope: ResolvedProjectScope | Any,
) -> list[dict[str, Any]]:
    """返回仍消费「已排除出建模范围」来源的就绪/已发布可执行映射规则。

    规则级粒度：只按规则自身 source_refs 判定，不再用项目级 scope_hash 整体比对，
    避免「新增一个与本规则无关的数据源就把全部规则标过期」的过度告警。
    仅当规则引用的来源字段当前已被排除出建模范围时，才标记该规则需要重新编译。
    """

    from services.ontology_modeling_source_evidence import collect_source_refs

    # 与 list_conflicts 同口径的「被排除来源」索引，兼容 table_name / table_ref 两种别名。
    excluded_fields: dict[tuple[int, str, str], Any] = {}
    resolved = getattr(scope, "by_resource_key", {}) or {}
    for item in (getattr(scope, "inventory", None) or ()):
        if str(getattr(item, "target_type", "")) != "field":
            continue
        effective = resolved.get(str(getattr(item, "resource_key", "")))
        if effective is None or str(getattr(effective, "effective_state", "")) != EXCLUDE:
            continue
        for table_alias in {getattr(item, "table_name", None), getattr(item, "table_ref", None)}:
            if not table_alias:
                continue
            excluded_fields[(int(getattr(item, "datasource_id", 0) or 0), str(table_alias), str(getattr(item, "field_name", "") or ""))] = item

    latest_versions: dict[tuple[int, str], Any] = {}
    for version in versions:
        key = (
            int(getattr(version, "ontology_id", 0) or 0),
            str(getattr(version, "mapping_definition_id", "") or ""),
        )
        current = latest_versions.get(key)
        rank = (
            int(getattr(version, "version_no", 0) or 0),
            int(getattr(version, "id", 0) or 0),
        )
        current_rank = (
            int(getattr(current, "version_no", 0) or 0),
            int(getattr(current, "id", 0) or 0),
        ) if current is not None else (-1, -1)
        if rank > current_rank:
            latest_versions[key] = version
    stale_by_ontology: dict[int, list[tuple[Any, Any]]] = {}
    for version in latest_versions.values():
        ir_snapshot = version.ir_snapshot if isinstance(version.ir_snapshot, dict) else {}
        mapping_ir = ir_snapshot.get("mapping_ir") if isinstance(ir_snapshot.get("mapping_ir"), dict) else {}
        excluded = None
        for ref in collect_source_refs(mapping_ir):
            source_key = (
                int(ref.get("datasource_id") or 0),
                str(ref.get("table_name") or ""),
                str(ref.get("field_name") or ""),
            )
            item = excluded_fields.get(source_key)
            if item is not None:
                excluded = item
                break
        if excluded is None:
            continue
        stale_by_ontology.setdefault(int(version.ontology_id), []).append((version, excluded))
    conflicts: list[dict[str, Any]] = []
    for ontology_id, rows in sorted(stale_by_ontology.items()):
        conflicts.append({
            "kind": "mapping_rule_scope_stale",
            "severity": "blocking",
            "ontology_id": ontology_id,
            "rule_version_ids": [int(version.id) for version, _item in rows],
            "mapping_keys": [str(version.mapping_definition_id or "") for version, _item in rows],
            "stale_rule_version_count": len(rows),
            "excluded_sources": sorted({
                f"{getattr(item, 'table_name', '') or ''}.{getattr(item, 'field_name', '') or ''}".strip(".")
                for _version, item in rows
            }),
            "message": "部分已就绪或已发布的映射规则引用了不再参与建模的来源，需要重新编译或调整建模范围。",
        })
    return conflicts


def datasource_resource_key(datasource_id: int) -> str:
    return f"datasource:{int(datasource_id)}"


def table_identity(table: TableSchema | Any) -> str:
    return str(
        getattr(table, "table_ref", None)
        or (
            f"{getattr(table, 'schema_name', '')}.{getattr(table, 'table_name', '')}"
            if getattr(table, "schema_name", None)
            else getattr(table, "table_name", "")
        )
    ).strip()


def table_resource_key(datasource_id: int, identity: str) -> str:
    return f"{datasource_resource_key(datasource_id)}/table:{quote(str(identity), safe='')}"


def column_name(column: Mapping[str, Any]) -> str:
    source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
    return str(
        column.get("name")
        or column.get("field_name")
        or column.get("column_name")
        or source_ref.get("original_name")
        or ""
    ).strip()


def column_identity(column: Mapping[str, Any]) -> str:
    source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
    return str(source_ref.get("physical_key") or column_name(column)).strip()


def field_resource_key(table_key: str, field_key: str) -> str:
    return f"{table_key}/field:{quote(str(field_key), safe='')}"


def build_scope_inventory(
    datasources: Sequence[DataSource] | Sequence[Any],
    tables: Sequence[TableSchema] | Sequence[Any],
) -> list[ScopeInventoryItem]:
    """Build one stable datasource/table/field inventory without reading data rows."""
    from services.datasource_catalog import is_catalog_table

    tables_by_source: dict[int, list[Any]] = {}
    for table in tables:
        tables_by_source.setdefault(int(table.data_source_id), []).append(table)

    inventory: list[ScopeInventoryItem] = []
    for datasource in sorted(datasources, key=lambda item: int(item.id)):
        datasource_id = int(datasource.id)
        datasource_key = datasource_resource_key(datasource_id)
        inventory.append(
            ScopeInventoryItem(
                resource_key=datasource_key,
                parent_key=None,
                depth=0,
                target_type="datasource",
                datasource_id=datasource_id,
                display_name=str(getattr(datasource, "name", "") or ""),
                resource_snapshot={
                    "datasource_id": datasource_id,
                    "datasource_name": str(getattr(datasource, "name", "") or ""),
                    "datasource_type": str(getattr(datasource, "type", "") or ""),
                },
            )
        )
        source_tables = sorted(
            tables_by_source.get(datasource_id, []),
            key=lambda item: (table_identity(item), int(getattr(item, "id", 0) or 0)),
        )
        for table in source_tables:
            identity = table_identity(table)
            if not identity:
                continue
            table_key = table_resource_key(datasource_id, identity)
            table_name = str(getattr(table, "table_name", "") or identity)
            inventory.append(
                ScopeInventoryItem(
                    resource_key=table_key,
                    parent_key=datasource_key,
                    depth=1,
                    target_type="table",
                    datasource_id=datasource_id,
                    table_schema_id=int(table.id) if getattr(table, "id", None) else None,
                    table_name=table_name,
                    table_ref=identity,
                    schema_name=str(getattr(table, "schema_name", "") or "") or None,
                    display_name=str(getattr(table, "table_comment", "") or table_name),
                    resource_snapshot={
                        "datasource_id": datasource_id,
                        "table_schema_id": getattr(table, "id", None),
                        "schema_name": getattr(table, "schema_name", None),
                        "table_name": table_name,
                        "table_ref": identity,
                        **({"preparation_partition": True} if not is_catalog_table(table) else {}),
                    },
                )
            )
            seen_field_keys: set[str] = set()
            for raw_column in list(getattr(table, "columns", None) or []):
                if not isinstance(raw_column, dict):
                    continue
                name = column_name(raw_column)
                stable_field_key = column_identity(raw_column)
                if not name or not stable_field_key or stable_field_key in seen_field_keys:
                    continue
                seen_field_keys.add(stable_field_key)
                inventory.append(
                    ScopeInventoryItem(
                        resource_key=field_resource_key(table_key, stable_field_key),
                        parent_key=table_key,
                        depth=2,
                        target_type="field",
                        datasource_id=datasource_id,
                        table_schema_id=int(table.id) if getattr(table, "id", None) else None,
                        table_name=table_name,
                        table_ref=identity,
                        schema_name=str(getattr(table, "schema_name", "") or "") or None,
                        field_name=name,
                        field_key=stable_field_key,
                        display_name=str(
                            raw_column.get("display_name")
                            or raw_column.get("semantic_name")
                            or name
                        ),
                        resource_snapshot={
                            "datasource_id": datasource_id,
                            "table_schema_id": getattr(table, "id", None),
                            "schema_name": getattr(table, "schema_name", None),
                            "table_name": table_name,
                            "table_ref": identity,
                            "field_name": name,
                            "field_key": stable_field_key,
                            "source_ref": dict(raw_column.get("source_ref") or {}),
                        },
                    )
                )
    return inventory


class OntologyModelingScopeService:
    """Read and resolve project scope from authoritative source metadata."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_state(
        self,
        project_id: int,
        *,
        for_update: bool = False,
        create: bool = False,
        persist_on_lock: bool = True,
    ) -> OntologyModelingScopeState:
        if for_update:
            await self.db.execute(
                select(Project.id).where(Project.id == int(project_id)).with_for_update()
            )
        query = select(OntologyModelingScopeState).where(
            OntologyModelingScopeState.project_id == int(project_id)
        )
        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        state = (await self.db.execute(query)).scalar_one_or_none()
        if state is None:
            state = OntologyModelingScopeState(
                project_id=int(project_id),
                revision=0,
                scope_hash="",
            )
            if create or (for_update and persist_on_lock):
                self.db.add(state)
                await self.db.flush()
        return state

    async def load_inventory(
        self,
        project_id: int,
        *,
        datasource_ids: Sequence[int] | None = None,
    ) -> list[ScopeInventoryItem]:
        source_query = select(DataSource).where(DataSource.project_id == int(project_id))
        if datasource_ids:
            source_query = source_query.where(DataSource.id.in_([int(item) for item in datasource_ids]))
        sources = (await self.db.execute(source_query.order_by(DataSource.id))).scalars().all()
        source_ids = [int(source.id) for source in sources]
        if not source_ids:
            return []
        tables = (
            await self.db.execute(
                select(TableSchema)
                .where(TableSchema.data_source_id.in_(source_ids))
                .order_by(TableSchema.data_source_id, TableSchema.table_name, TableSchema.id)
            )
        ).scalars().all()
        return build_scope_inventory(sources, tables)

    async def load_row_scope_rows(self, project_id: int) -> list[dict[str, Any]]:
        """读取项目下各数据源的「行范围」配置（`data_sources.config.row_scope`）。

        只返回**启用且条件非空**的数据源；用于并入 scope_hash 与影响面判断。
        """
        rows = (
            await self.db.execute(
                select(DataSource.id, DataSource.config).where(
                    DataSource.project_id == int(project_id)
                )
            )
        ).all()
        collected: list[dict[str, Any]] = []
        for source_id, config in rows:
            scope = (config or {}).get("row_scope") if isinstance(config, Mapping) else None
            if not isinstance(scope, Mapping) or scope.get("enabled") is False:
                continue
            exclusions = scope.get("exclusions") or []
            if not exclusions:
                continue
            collected.append(
                {
                    "resource_key": datasource_resource_key(int(source_id)),
                    "datasource_id": int(source_id),
                    "match_mode": str(scope.get("match_mode") or "any"),
                    "exclusions": exclusions,
                }
            )
        return collected

    async def _datasource_columns(self, datasource_id: int) -> set[str]:
        """该数据源所有表的物理列名集合（行范围条件白名单）。"""
        tables = (
            await self.db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id == int(datasource_id)
                )
            )
        ).scalars().all()
        columns: set[str] = set()
        for table in tables:
            for column in (getattr(table, "columns", None) or []):
                if isinstance(column, Mapping):
                    name = str(column.get("name") or "").strip()
                    if name:
                        columns.add(name)
        return columns

    async def resolve_project(
        self,
        project_id: int,
        *,
        datasource_ids: Sequence[int] | None = None,
    ) -> ResolvedProjectScope:
        full_inventory = await self.load_inventory(project_id)
        rule_query = select(OntologyModelingScopeRule).where(
            OntologyModelingScopeRule.project_id == int(project_id)
        )
        rules = (await self.db.execute(rule_query)).scalars().all()
        full_resolved = resolve_effective_scope(full_inventory, rules)
        row_scope_fingerprint = compute_row_scope_fingerprint(
            await self.load_row_scope_rows(project_id)
        )
        computed_hash = compute_scope_hash(full_inventory, full_resolved, row_scope_fingerprint)
        selected_ids = {int(item) for item in datasource_ids or []}
        inventory = (
            [item for item in full_inventory if item.datasource_id in selected_ids]
            if selected_ids
            else full_inventory
        )
        resolved = {
            item.resource_key: full_resolved[item.resource_key]
            for item in inventory
        }
        state = await self.get_state(project_id)
        revision = int(state.revision) if state else 0
        scope_hash = computed_hash
        stale_rules = tuple(
            rule
            for rule in rules
            if rule.stale_at is not None
            and (not selected_ids or int(rule.datasource_id) in selected_ids)
        )
        return ResolvedProjectScope(
            project_id=int(project_id),
            revision=revision,
            scope_hash=scope_hash,
            inventory=tuple(inventory),
            by_resource_key=resolved,
            stale_rules=stale_rules,
        )

    async def list_conflicts(
        self,
        project_id: int,
        *,
        resolved_scope: ResolvedProjectScope | None = None,
    ) -> list[dict[str, Any]]:
        scope = resolved_scope or await self.resolve_project(project_id)
        excluded_fields = {
            (
                item.datasource_id,
                str(table_alias),
                str(item.field_name or ""),
            ): item
            for item in scope.inventory
            if item.target_type == "field" and scope.is_excluded(item.resource_key)
            for table_alias in {item.table_name, item.table_ref}
            if table_alias
        }
        mappings = (
            await self.db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.scope_suppressed.is_(False),
                    or_(OntologyFieldMapping.status.is_(None), OntologyFieldMapping.status.notin_(["ignored", "unresolved", "superseded", "deleted", "rejected", "retired", "inactive"])),
                )
            )
        ).scalars().all()
        conflicts: list[dict[str, Any]] = []

        from services.ontology_modeling_source_evidence import collect_source_refs

        def append_source_conflicts(
            *,
            kind: str,
            target_id: int,
            ontology_id: int,
            target_key: str,
            payload: Any,
            message: str,
        ) -> None:
            seen_resources: set[str] = set()
            for ref in collect_source_refs(payload):
                source_key = (
                    int(ref.get("datasource_id") or 0),
                    str(ref.get("table_name") or ""),
                    str(ref.get("field_name") or ""),
                )
                item = excluded_fields.get(source_key)
                if item is None or item.resource_key in seen_resources:
                    continue
                seen_resources.add(item.resource_key)
                conflicts.append(
                    {
                        "kind": kind,
                        "severity": "blocking",
                        "target_id": int(target_id),
                        "target_key": target_key,
                        "ontology_id": int(ontology_id),
                        "resource_key": item.resource_key,
                        "datasource_id": item.datasource_id,
                        "table_name": item.table_name,
                        "field_name": item.field_name,
                        "message": message,
                    }
                )

        entities = (
            await self.db.execute(
                select(OntologyEntity).where(OntologyEntity.project_id == int(project_id))
            )
        ).scalars().all()
        for entity in entities:
            append_source_conflicts(
                kind="identity_rule",
                target_id=int(entity.id),
                ontology_id=int(entity.ontology_id),
                target_key=str(entity.entity_key or ""),
                payload={"source_refs": entity.source_refs},
                message="对象身份规则引用了不参与本体建模的来源字段。",
            )
        attributes = (
            await self.db.execute(
                select(OntologyAttribute)
                .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
                .where(OntologyEntity.project_id == int(project_id))
            )
        ).scalars().all()
        for attribute in attributes:
            append_source_conflicts(
                kind="attribute_source",
                target_id=int(attribute.id),
                ontology_id=int(attribute.ontology_id),
                target_key=str(attribute.attr_key or ""),
                payload={"source_field_refs": attribute.source_field_refs},
                message="本体属性来源引用了不参与本体建模的字段。",
            )
        relationships = (
            await self.db.execute(
                select(OntologyRelationship).where(
                    OntologyRelationship.project_id == int(project_id)
                )
            )
        ).scalars().all()
        for relationship in relationships:
            append_source_conflicts(
                kind="relationship_source",
                target_id=int(relationship.id),
                ontology_id=int(relationship.ontology_id),
                target_key=str(relationship.relationship_key or ""),
                payload={
                    "source_field_refs": relationship.source_field_refs,
                    "relationship_rule": relationship.relationship_rule,
                    "relationship_mapping": relationship.relationship_mapping or {},
                },
                message="本体关系连接规则引用了不参与建模的来源字段。",
            )
        from services.ontology_modeling_source_evidence import knowledge_adoption_scope_conflicts

        evidence_analyses = list((
            await self.db.execute(
                select(OntologyModelingEvidenceAnalysis).where(
                    OntologyModelingEvidenceAnalysis.project_id == int(project_id)
                ).order_by(OntologyModelingEvidenceAnalysis.id.desc())
            )
        ).scalars().all())
        fresh_analyses = []
        for analysis in evidence_analyses:
            payload = analysis.analysis_payload if isinstance(analysis.analysis_payload, dict) else {}
            binding = payload.get("modeling_scope") if isinstance(payload.get("modeling_scope"), dict) else {}
            bound_hash = str(binding.get("scope_hash") or "").strip()
            if bound_hash == scope.scope_hash or (not bound_hash and scope.revision == 0):
                fresh_analyses.append(analysis)
        latest_project_analysis = next(
            (item for item in fresh_analyses if item.ontology_id is None),
            None,
        )
        ontology_ids = list((await self.db.execute(
            select(OntologyModel.id).where(OntologyModel.project_id == int(project_id))
        )).scalars().all())
        effective_analyses: list[tuple[OntologyModelingEvidenceAnalysis, int | None]] = []
        for ontology_id in ontology_ids:
            selected = next(
                (item for item in fresh_analyses if item.ontology_id == int(ontology_id)),
                latest_project_analysis,
            )
            if selected is not None:
                effective_analyses.append((selected, int(ontology_id)))
        if not ontology_ids and latest_project_analysis is not None:
            effective_analyses.append((latest_project_analysis, None))
        for evidence_analysis, effective_ontology_id in effective_analyses:
            knowledge_conflicts = await knowledge_adoption_scope_conflicts(
                self.db,
                project_id=int(project_id),
                analysis=dict(evidence_analysis.analysis_payload or {}),
                scope=scope,
            )
            conflicts.extend(
                {
                    **item,
                    "ontology_id": effective_ontology_id,
                    "evidence_analysis_id": int(evidence_analysis.id),
                }
                for item in knowledge_conflicts
            )
        mapping_keys: set[str] = set()
        for mapping in mappings:
            source_key = (
                int(mapping.datasource_id or 0),
                str(mapping.table_name or ""),
                str(mapping.field_name or ""),
            )
            item = excluded_fields.get(source_key)
            if item is None:
                continue
            mapping_key = str(mapping.mapping_key or "").strip()
            if mapping_key:
                mapping_keys.add(mapping_key)
            conflicts.append(
                {
                    "kind": "field_mapping",
                    "severity": "blocking",
                    "mapping_id": int(mapping.id),
                    "mapping_key": mapping_key or None,
                    "ontology_id": int(mapping.ontology_id),
                    "resource_key": item.resource_key,
                    "datasource_id": item.datasource_id,
                    "table_name": item.table_name,
                    "field_name": item.field_name,
                    "message": "活动字段映射引用了不参与本体建模的来源字段。",
                }
            )
        if mapping_keys:
            versions = (
                await self.db.execute(
                    select(OntologyMappingRuleVersion).where(
                        OntologyMappingRuleVersion.project_id == int(project_id),
                        OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_keys),
                        OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                    )
                )
            ).scalars().all()
            conflicts.extend(
                {
                    "kind": "mapping_rule",
                    "severity": "blocking",
                    "rule_version_id": int(version.id),
                    "mapping_key": version.mapping_definition_id,
                    "ontology_id": int(version.ontology_id),
                    "message": "ready/published 映射规则仍消费已排除来源。",
                }
                for version in versions
            )
        all_ready_versions = (
            await self.db.execute(
                select(OntologyMappingRuleVersion).where(
                    OntologyMappingRuleVersion.project_id == int(project_id),
                    OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                    tuple_(
                        OntologyMappingRuleVersion.ontology_id,
                        OntologyMappingRuleVersion.mapping_definition_id,
                    ).in_(
                        select(
                            OntologyFieldMapping.ontology_id,
                            OntologyFieldMapping.mapping_key,
                        ).where(
                            OntologyFieldMapping.project_id == int(project_id),
                            OntologyFieldMapping.scope_suppressed.is_(False),
                            OntologyFieldMapping.mapping_key.is_not(None),
                            or_(
                                OntologyFieldMapping.status.is_(None),
                                OntologyFieldMapping.status.notin_(["ignored", "unresolved", "superseded", "deleted", "rejected", "retired", "inactive"]),
                            ),
                        )
                    ),
                )
            )
        ).scalars().all()
        conflicts.extend(mapping_rule_scope_conflicts(all_ready_versions, scope))
        return sorted(
            conflicts,
            key=lambda item: (
                str(item.get("kind") or ""),
                int(item.get("mapping_id") or item.get("rule_version_id") or item.get("target_id") or 0),
            ),
        )

    async def list_suppressed_mappings(
        self,
        project_id: int,
        *,
        resolved_scope: ResolvedProjectScope | None = None,
    ) -> list[dict[str, Any]]:
        scope = resolved_scope or await self.resolve_project(project_id)
        mappings = (
            await self.db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.scope_suppressed.is_(True),
                ).order_by(OntologyFieldMapping.id)
            )
        ).scalars().all()
        from services.ontology_modeling_source_evidence import (
            collect_source_refs,
            scope_ref_is_excluded,
        )

        rows = []
        for mapping in mappings:
            refs = collect_source_refs({
                **dict(mapping.raw_payload or {}),
                "source": {
                    "datasource_id": mapping.datasource_id,
                    "table_name": mapping.table_name,
                    "field_name": mapping.field_name,
                },
            })
            rows.append({
                "mapping_id": int(mapping.id),
                "mapping_key": mapping.mapping_key,
                "ontology_id": int(mapping.ontology_id),
                "datasource_id": mapping.datasource_id,
                "table_name": mapping.table_name,
                "field_name": mapping.field_name,
                "reason": mapping.scope_suppressed_reason,
                "suppressed_scope_hash": mapping.scope_suppressed_scope_hash,
                "can_reactivate": bool(refs) and not any(
                    scope_ref_is_excluded(scope, ref) for ref in refs
                ),
            })
        return rows

    async def _active_rules(self, project_id: int) -> list[OntologyModelingScopeRule]:
        return (
            await self.db.execute(
                select(OntologyModelingScopeRule).where(
                    OntologyModelingScopeRule.project_id == int(project_id),
                    OntologyModelingScopeRule.stale_at.is_(None),
                )
            )
        ).scalars().all()

    async def preview_changes(
        self,
        *,
        project_id: int,
        expected_revision: int,
        changes: Sequence[Any],
    ) -> dict[str, Any]:
        state = await self.get_state(project_id)
        if int(state.revision or 0) != int(expected_revision):
            raise ModelingScopeError(
                "scope_revision_conflict",
                "建模范围已被其他用户修改，请刷新后重新预览。",
                details={"expected_revision": expected_revision, "actual_revision": state.revision},
            )
        inventory = await self.load_inventory(project_id)
        current_rules = await self._active_rules(project_id)
        before = resolve_effective_scope(inventory, current_rules)
        inventory_by_key = {item.resource_key: item for item in inventory}
        simulated = {
            rule.resource_key: SimpleScopeRule(
                resource_key=rule.resource_key,
                directive=rule.directive,
                reason=rule.reason,
            )
            for rule in current_rules
        }
        normalized_changes: list[dict[str, Any]] = []
        seen_resource_keys: set[str] = set()
        for change in changes:
            item = await self.find_inventory_item(
                project_id=project_id,
                datasource_id=change.datasource_id,
                target_type=change.target_type,
                table_schema_id=change.table_schema_id,
                table_name=change.table_name,
                field_key=change.field_key,
                field_name=change.field_name,
            )
            if item.resource_key in seen_resource_keys:
                raise ModelingScopeError(
                    "scope_duplicate_target",
                    "同一批次不能重复修改同一个本体建模范围目标。",
                    details={"resource_key": item.resource_key},
                )
            seen_resource_keys.add(item.resource_key)
            if change.direct_state == INHERIT:
                simulated.pop(item.resource_key, None)
            else:
                # 父级排除下的参与例外原本强制填原因；2026-09-16 起原因只做留痕，不再作为门禁。
                simulated[item.resource_key] = SimpleScopeRule(
                    resource_key=item.resource_key,
                    directive=change.direct_state,
                    reason=change.reason,
                )
            normalized_changes.append(
                {
                    "resource_key": item.resource_key,
                    "target_type": item.target_type,
                    "datasource_id": item.datasource_id,
                    "table_schema_id": item.table_schema_id,
                    "field_key": item.field_key,
                    "direct_state": change.direct_state,
                    "reason": change.reason,
                }
            )
        after = resolve_effective_scope(inventory, simulated.values())
        changed_items = []
        for key, item in inventory_by_key.items():
            if before[key].direct_state == after[key].direct_state and before[key].effective_state == after[key].effective_state:
                continue
            changed_items.append(
                {
                    "resource_key": key,
                    "target_type": item.target_type,
                    "before_direct_state": before[key].direct_state,
                    "after_direct_state": after[key].direct_state,
                    "before_effective_state": before[key].effective_state,
                    "after_effective_state": after[key].effective_state,
                }
            )
        # 行范围不参与结构 preview（它按数据源 config 单独变更），但 hash 必须一致：
        # 带上当前行范围指纹，避免"行范围已配 + 结构变更"时 hash 与 apply 后不一致。
        row_scope_fingerprint = compute_row_scope_fingerprint(
            await self.load_row_scope_rows(project_id)
        )
        before_hash = compute_scope_hash(inventory, before, row_scope_fingerprint)
        after_hash = compute_scope_hash(inventory, after, row_scope_fingerprint)
        before_scope = ResolvedProjectScope(
            project_id=int(project_id),
            revision=int(expected_revision),
            scope_hash=before_hash,
            inventory=tuple(inventory),
            by_resource_key=before,
        )
        simulated_scope = ResolvedProjectScope(
            project_id=int(project_id),
            revision=int(expected_revision) + (1 if before_hash != after_hash else 0),
            scope_hash=after_hash,
            inventory=tuple(inventory),
            by_resource_key=after,
        )
        baseline_dependencies = await self.list_conflicts(project_id, resolved_scope=before_scope)
        dependencies = await self.list_conflicts(project_id, resolved_scope=simulated_scope)
        classified_dependencies = classify_scope_conflicts(
            baseline_dependencies,
            dependencies,
        )
        newly_introduced = classified_dependencies["new"]
        existing_dependencies = classified_dependencies["existing"]
        resolved_dependencies = classified_dependencies["resolved"]
        impact_hash = compute_impact_hash(
            expected_revision=expected_revision,
            changes=normalized_changes,
            dependencies=dependencies,
            effective_changes=changed_items,
        )
        impact = {
            "project_id": int(project_id),
            "expected_revision": int(expected_revision),
            "before_scope_hash": before_hash,
            "after_scope_hash": simulated_scope.scope_hash,
            "semantic_scope_changed": before_hash != simulated_scope.scope_hash,
            "requested_changes": normalized_changes,
            "effective_changes": changed_items,
            "affected_descendant_count": max(len(changed_items) - len(normalized_changes), 0),
            "dependencies": dependencies,
            "baseline_dependencies": baseline_dependencies,
            "new_dependencies": newly_introduced,
            "existing_dependencies": existing_dependencies,
            "historical_dependencies": existing_dependencies,
            "resolved_dependencies": resolved_dependencies,
            "conflict_summary": _conflict_summary(dependencies),
            "new_conflict_summary": _conflict_summary(newly_introduced),
            "existing_conflict_summary": _conflict_summary(existing_dependencies),
            "resolved_conflict_summary": _conflict_summary(resolved_dependencies),
            "dependency_summary": {
                "total": len(dependencies),
                "new": len(newly_introduced),
                "existing": len(existing_dependencies),
                "resolved": len(resolved_dependencies),
            },
            "invalidations": [
                "ontology_completion",
                "mapping_ir_validation",
                "release_validation",
            ] if before_hash != simulated_scope.scope_hash else [],
            "impact_hash": impact_hash,
        }

        return {**impact, "feedback": scope_feedback(impact)}

    async def apply_changes(
        self,
        *,
        project_id: int,
        expected_revision: int,
        impact_hash: str | None = None,
        decision_ref: str | None = None,
        changes: Sequence[Any],
        user_id: int | None,
    ) -> dict[str, Any]:
        state = await self.get_state(project_id, for_update=True, persist_on_lock=False)
        # Actor + project + pinned preview identify retries. Compare the original
        # request too, so reusing the hash with different changes is never accepted.
        request_fingerprint = None
        if impact_hash and user_id:
            records = [dict((k, getattr(c, k, None)) for k in SimpleChange.__annotations__) for c in changes]
            request_fingerprint = compute_impact_hash(expected_revision=expected_revision, changes=records, dependencies=[])
        if request_fingerprint and int(state.revision or 0) != int(expected_revision):
            prior = (await self.db.execute(select(AuditLog.new_value).where(
                AuditLog.user_id == user_id, AuditLog.resource_id == project_id,
                AuditLog.action == 'ontology_modeling_scope.update', AuditLog.new_value['impact_hash'].as_string() == impact_hash,
            ).order_by(AuditLog.id.desc()).limit(1))).scalar_one_or_none()
            if prior and prior.get('request_fingerprint') == request_fingerprint:
                return {'project_id': project_id, 'outcome': 'already_applied', 'applied_revision': prior['revision'],
                        'revision': state.revision, 'scope_hash': state.scope_hash, 'business_refresh_events': []}
        if int(state.revision or 0) != int(expected_revision):
            raise ModelingScopeError(
                "scope_revision_conflict",
                "建模范围已被其他用户修改，请刷新后重新预览。",
                details={"expected_revision": expected_revision, "actual_revision": state.revision},
            )
        impact = await self.preview_changes(
            project_id=project_id,
            expected_revision=expected_revision,
            changes=changes,
        )
        # impact_hash 可缺省：缺省＝调用方没有先预览（前端「改完直接保存」），
        # 这里刚算出的 impact 就是当前事实，没有可比对的对象；带 hash 时仍拦截「预览后事实已变」。
        if impact_hash and impact["impact_hash"] != impact_hash:
            raise ModelingScopeError(
                "scope_impact_changed",
                "影响预览后业务事实已变化，请重新确认。",
            )
        feedback = impact["feedback"]
        if feedback["disposition"] == "needs_decision" and not valid_decision_ref(
            decision_ref, project_id, user_id, impact_hash,
        ):
            raise ModelingScopeError("scope_decision_required", feedback["message"], details={"feedback": feedback})
        self.db.add(state)  # For a fresh project, persist only after the decision checks.
        existing_rules = {
            rule.resource_key: rule
            for rule in await self._active_rules(project_id)
        }
        inventory_by_key = {
            item.resource_key: item
            for item in await self.load_inventory(project_id)
        }
        for change_record in impact["requested_changes"]:
            resource_key = change_record["resource_key"]
            existing = existing_rules.get(resource_key)
            direct_state = change_record["direct_state"]
            if direct_state == INHERIT:
                if existing is not None:
                    await self.db.delete(existing)
                continue
            item = inventory_by_key[resource_key]
            if existing is None:
                existing = OntologyModelingScopeRule(
                    project_id=int(project_id),
                    datasource_id=item.datasource_id,
                    table_schema_id=item.table_schema_id,
                    target_type=item.target_type,
                    resource_key=item.resource_key,
                    field_key=item.field_key,
                    created_by=user_id,
                )
                self.db.add(existing)
            existing.directive = direct_state
            existing.reason = change_record.get("reason")
            existing.resource_snapshot = dict(item.resource_snapshot or {})
            existing.updated_by = user_id
        await self.db.flush()
        state.revision = int(state.revision or 0) + 1
        state.scope_hash = str(impact["after_scope_hash"])
        state.updated_by = user_id
        self.db.add(
            AuditLog(
                user_id=user_id,
                action="ontology_modeling_scope.update",
                module="ontology",
                resource_type="ontology_modeling_scope",
                resource_id=int(project_id),
                old_value={
                    "revision": int(expected_revision),
                    "scope_hash": impact["before_scope_hash"],
                },
                new_value={
                    "revision": state.revision,
                    "scope_hash": state.scope_hash,
                    "changes": impact["requested_changes"],
                    "decision": "apply_with_pending" if feedback["disposition"] == "needs_decision" else None,
                    "impact_hash": impact["impact_hash"],
                    "request_fingerprint": request_fingerprint,
                    "conflict_summary": impact["conflict_summary"],
                },
            )
        )
        await self.db.flush()
        await self._refresh_relationship_bindings(project_id)
        return {
            **impact,
            "outcome": "applied",
            "remaining": impact["dependencies"],
            "revision": state.revision,
            "scope_hash": state.scope_hash,
            "business_refresh_events": ["ontology_modeling_scope_updated"],
        }

    async def _stale_published_batches(
        self, *, project_id: int, datasource_id: int, reason: str
    ) -> list[int]:
        """把该项目已发布/在途的同步批次标记为 stale（只加标记，不改状态机）。

        批次表在 `data_sync` schema（由 data-sync 服务管理），这里只往 `scope_config`
        追加一个 `row_scope_stale` 标记键：不改表结构、不动批次状态，data-sync 解析时
        忽略多余键；但用户/审计能一眼看出"这条批次的行口径已经过时"。
        """
        from sqlalchemy import text

        rows = (
            await self.db.execute(
                text(
                    "select id from data_sync.release_batches"
                    " where project_id = :pid"
                    "   and status in ('completed','running','pending')"
                    "   and (scope_config is null or scope_config not like '%row_scope_stale%')"
                ),
                {"pid": int(project_id)},
            )
        ).all()
        batch_ids = [int(row[0]) for row in rows]
        marker = f"row_scope_changed:datasource:{int(datasource_id)}:{str(reason or '')[:200]}"
        for batch_id in batch_ids:
            await self.db.execute(
                text(
                    "update data_sync.release_batches set"
                    " scope_config = jsonb_set("
                    "   coalesce(nullif(scope_config,'')::jsonb, '{}'::jsonb),"
                    "   '{row_scope_stale}', to_jsonb(cast(:marker as text)), true"
                    " )::text,"
                    " updated_at = :now"
                    " where id = :bid"
                ),
                {
                    "marker": marker,
                    "now": datetime.now(timezone.utc).isoformat(),
                    "bid": int(batch_id),
                },
            )
        return batch_ids

    async def apply_row_scope(
        self,
        *,
        project_id: int,
        datasource_id: int,
        row_scope: Mapping[str, Any] | None,
        user_id: int | None,
        reason: str = "",
    ) -> dict[str, Any]:
        """应用/清除数据源「行范围」（排除条件），并完成 scope_hash 与失效闭环。

        与结构范围共用 revision/scope_hash 语义（手动 API 与 AI 工具都走这里，口径不分裂）：
        - `row_scope` 为空 / enabled=false / 条件为空 → 清除；
        - revision 仅在 hash 实际变化时 +1（重复保存同一配置幂等）；
        - 返回 `invalidations` 与 `reminders`（已发布数据不会自动收敛，需要重新同步）。
        """
        from services.source_row_scope import (
            RowScopeError,
            normalize_exclusions,
            normalize_match_mode,
            validate_row_scope_columns,
        )

        datasource = (
            await self.db.execute(
                select(DataSource)
                .where(
                    DataSource.id == int(datasource_id),
                    DataSource.project_id == int(project_id),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if datasource is None:
            raise ModelingScopeError(
                "datasource_not_found",
                "数据源不存在或不属于当前项目。",
            )

        normalized: dict[str, Any] | None = None
        if row_scope:
            try:
                exclusions = normalize_exclusions(row_scope.get("exclusions"))
                match_mode = normalize_match_mode(row_scope.get("match_mode"))
            except RowScopeError as exc:
                raise ModelingScopeError("invalid_row_scope", str(exc)) from exc
            if row_scope.get("enabled") is not False and exclusions:
                normalized = {
                    "enabled": True,
                    "match_mode": match_mode,
                    "exclusions": exclusions,
                }
        if normalized is not None:
            # 列必须真实存在（手动 API 与 AI 工具共用这一道，避免写入不存在的列导致过滤静默失效）
            known_columns = await self._datasource_columns(int(datasource_id))
            try:
                validate_row_scope_columns(normalized["exclusions"], known_columns)
            except RowScopeError as exc:
                raise ModelingScopeError(
                    "unknown_row_scope_column",
                    str(exc),
                ) from exc

        state = await self.get_state(project_id, for_update=True)
        before_hash = (await self.resolve_project(project_id)).scope_hash
        config = dict(getattr(datasource, "config", None) or {})
        if normalized is None:
            config.pop("row_scope", None)
        else:
            config["row_scope"] = normalized
        datasource.config = config
        self.db.add(datasource)
        await self.db.flush()

        after_scope = await self.resolve_project(project_id)
        changed = before_hash != after_scope.scope_hash
        if changed:
            state.revision = int(state.revision or 0) + 1
            state.updated_by = user_id
        state.scope_hash = after_scope.scope_hash
        self.db.add(
            AuditLog(
                user_id=user_id,
                action="ontology_modeling_scope.row_scope_update",
                module="ontology",
                resource_type="datasource_row_scope",
                resource_id=int(datasource_id),
                old_value={"scope_hash": before_hash},
                new_value={
                    "scope_hash": state.scope_hash,
                    "revision": int(state.revision or 0),
                    "row_scope": normalized,
                    "reason": str(reason or ""),
                },
            )
        )
        stale_batch_ids: list[int] = []
        if changed:
            stale_batch_ids = await self._stale_published_batches(
                project_id=project_id,
                datasource_id=datasource_id,
                reason=str(reason or ""),
            )
        await self.db.flush()
        if changed:
            await self._refresh_relationship_bindings(project_id, invalidate_evidence=True)
        return {
            "datasource_id": int(datasource_id),
            "row_scope": normalized or {"enabled": False, "match_mode": "any", "exclusions": []},
            "revision": int(state.revision or 0),
            "scope_hash": state.scope_hash,
            "changed": changed,
            "stale_release_batches": stale_batch_ids,
            "invalidations": (
                ["ontology_completion", "mapping_ir_validation", "release_validation"]
                if changed
                else []
            ),
            "reminders": (
                [
                    "行范围已变化：已发布到目标系统的数据不会自动收敛，需重新同步（建议全量）才能与当前口径一致。",
                    "身份规则/主键候选与字段画像会按新行范围重算；已完成的本体校验需要重新执行。",
                    *(
                        [f"已把 {len(stale_batch_ids)} 条已完成/在途同步批次标记为 stale（行口径已过时），请按需重新发布。"]
                        if stale_batch_ids
                        else []
                    ),
                ]
                if changed
                else []
            ),
            "business_refresh_events": [
                "ontology_modeling_scope_updated",
                "datasource_row_scope_updated",
            ],
        }

    async def resolve_mapping_conflicts(
        self,
        *,
        project_id: int,
        expected_revision: int,
        action: str,
        mapping_ids: Sequence[int],
        reason: str,
        user_id: int | None,
    ) -> dict[str, Any]:
        state = await self.get_state(project_id, for_update=True)
        if int(state.revision or 0) != int(expected_revision):
            raise ModelingScopeError(
                "scope_revision_conflict",
                "建模范围已变化，请刷新冲突后重试。",
            )
        mappings = (
            await self.db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.id.in_([int(item) for item in mapping_ids]),
                ).with_for_update()
            )
        ).scalars().all()
        if len(mappings) != len(set(int(item) for item in mapping_ids)):
            raise ModelingScopeError("scope_target_stale", "部分字段映射不存在或不属于当前项目。")
        if action == "keep_as_include_exception":
            changes = []
            inventory = await self.load_inventory(project_id)
            for mapping in mappings:
                candidates = [
                    item
                    for item in inventory
                    if item.target_type == "field"
                    and item.datasource_id == int(mapping.datasource_id or 0)
                    and item.table_name == str(mapping.table_name or "")
                    and item.field_name == str(mapping.field_name or "")
                ]
                if len(candidates) != 1:
                    raise ModelingScopeError("scope_target_stale", "映射来源字段无法唯一定位。")
                item = candidates[0]
                changes.append(
                    SimpleChange(
                        target_type="field",
                        datasource_id=item.datasource_id,
                        table_schema_id=item.table_schema_id,
                        table_name=item.table_name,
                        field_key=item.field_key,
                        field_name=item.field_name,
                        direct_state=INCLUDE,
                        reason=reason,
                    )
                )
            preview = await self.preview_changes(
                project_id=project_id,
                expected_revision=expected_revision,
                changes=changes,
            )
            return await self.apply_changes(
                project_id=project_id,
                expected_revision=expected_revision,
                impact_hash=preview["impact_hash"],
                changes=changes,
                user_id=user_id,
            )
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        suppress = action == "suppress_mapping"
        if action not in {"suppress_mapping", "reactivate_mapping"}:
            raise ModelingScopeError("scope_invalid_resolution", "不支持的范围冲突处理动作。")
        before = {
            int(mapping.id): {
                "scope_suppressed": bool(mapping.scope_suppressed),
                "scope_suppressed_reason": mapping.scope_suppressed_reason,
                "scope_suppressed_scope_hash": mapping.scope_suppressed_scope_hash,
            }
            for mapping in mappings
        }
        from services.ontology_modeling_source_evidence import (
            OntologyModelingScopeGuard,
            collect_source_refs,
            scope_ref_is_excluded,
        )

        refs: list[dict[str, Any]] = []
        refs_by_mapping: dict[int, list[dict[str, Any]]] = {}
        for mapping in mappings:
            mapping_refs = collect_source_refs(
                {
                    **dict(mapping.raw_payload or {}),
                    "source": {
                        "datasource_id": mapping.datasource_id,
                        "table_name": mapping.table_name,
                        "field_name": mapping.field_name,
                    },
                }
            )
            refs_by_mapping[int(mapping.id)] = mapping_refs
            refs.extend(mapping_refs)
        if suppress:
            current_scope = await self.resolve_project(project_id)
            invalid_mapping_ids = [
                int(mapping.id)
                for mapping in mappings
                if not refs_by_mapping.get(int(mapping.id))
                or not any(
                    scope_ref_is_excluded(current_scope, ref)
                    for ref in refs_by_mapping[int(mapping.id)]
                )
            ]
            if invalid_mapping_ids:
                raise ModelingScopeError(
                    "scope_invalid_resolution",
                    "只有引用已排除来源的冲突映射才能按范围软停用。",
                    details={"invalid_mapping_ids": invalid_mapping_ids},
                )
        else:
            await OntologyModelingScopeGuard(
                self.db,
                scope_service=self,
            ).validate_refs(
                project_id=int(project_id),
                refs=refs,
                expected_scope_hash=str(state.scope_hash or ""),
            )
        for mapping in mappings:
            mapping.scope_suppressed = suppress
            mapping.scope_suppressed_reason = reason if suppress else None
            mapping.scope_suppressed_by = user_id if suppress else None
            mapping.scope_suppressed_at = now if suppress else None
            mapping.scope_suppressed_scope_hash = state.scope_hash if suppress else None
        state.revision = int(state.revision or 0) + 1
        state.updated_by = user_id
        self.db.add(
            AuditLog(
                user_id=user_id,
                action=f"ontology_modeling_scope.{action}",
                module="ontology",
                resource_type="ontology_modeling_scope",
                resource_id=int(project_id),
                old_value={"revision": state.revision - 1, "mappings": before},
                new_value={
                    "revision": state.revision,
                    "scope_hash": state.scope_hash,
                    "mapping_ids": list(mapping_ids),
                    "scope_suppressed": suppress,
                    "reason": reason,
                },
            )
        )
        await self.db.flush()
        await self._refresh_relationship_bindings(project_id)
        conflicts = await self.list_conflicts(project_id)
        return {
            "project_id": int(project_id),
            "revision": int(state.revision or 0),
            "scope_hash": state.scope_hash,
            "resolved_mapping_ids": [int(item.id) for item in mappings],
            "action": action,
            "conflicts": conflicts,
            "conflict_summary": _conflict_summary(conflicts),
            "business_refresh_events": ["ontology_modeling_scope_updated"],
        }

    async def resolve_stale_rule(
        self,
        *,
        project_id: int,
        expected_revision: int,
        action: str,
        stale_rule_id: int,
        target: Any | None,
        impact_hash: str | None = None,
        reason: str,
        user_id: int | None,
    ) -> dict[str, Any]:
        state = await self.get_state(project_id, for_update=True)
        if int(state.revision or 0) != int(expected_revision):
            raise ModelingScopeError(
                "scope_revision_conflict",
                "建模范围已变化，请刷新失效规则后重试。",
            )
        rule = (
            await self.db.execute(
                select(OntologyModelingScopeRule).where(
                    OntologyModelingScopeRule.id == int(stale_rule_id),
                    OntologyModelingScopeRule.project_id == int(project_id),
                    OntologyModelingScopeRule.stale_at.is_not(None),
                ).with_for_update()
            )
        ).scalar_one_or_none()
        if rule is None:
            raise ModelingScopeError("scope_target_stale", "失效范围规则不存在或已被其他用户处理。")
        if action not in {"delete", "rebind"}:
            raise ModelingScopeError("scope_invalid_resolution", "不支持的失效规则处理动作。")
        before_scope = await self.resolve_project(project_id)
        before_rule = _rule_record(rule)
        rebound_resource_key = None
        if action == "delete":
            await self.db.delete(rule)
        else:
            if target is None:
                raise ModelingScopeError("scope_target_stale", "重新绑定缺少目标资源。")
            if str(target.target_type) != str(rule.target_type):
                raise ModelingScopeError(
                    "scope_rebind_target_type_mismatch",
                    "失效范围规则只能重新绑定到相同层级的资源。",
                    details={
                        "rule_target_type": rule.target_type,
                        "requested_target_type": target.target_type,
                    },
                )
            if str(target.direct_state) != str(rule.directive):
                raise ModelingScopeError(
                    "scope_rebind_directive_mismatch",
                    "重新绑定必须保留原范围规则的参与状态。",
                )
            impact = await self.preview_changes(
                project_id=project_id,
                expected_revision=expected_revision,
                changes=[target],
            )
            if impact["impact_hash"] != str(impact_hash or ""):
                raise ModelingScopeError(
                    "scope_impact_changed",
                    "失效规则重绑影响已变化，请重新预览后确认。",
                )
            item = await self.find_inventory_item(
                project_id=project_id,
                datasource_id=target.datasource_id,
                target_type=target.target_type,
                table_schema_id=target.table_schema_id,
                table_name=target.table_name,
                field_key=target.field_key,
                field_name=target.field_name,
            )
            existing = (
                await self.db.execute(
                    select(OntologyModelingScopeRule).where(
                        OntologyModelingScopeRule.project_id == int(project_id),
                        OntologyModelingScopeRule.resource_hash == sha256(
                            item.resource_key.encode("utf-8")
                        ).hexdigest(),
                        OntologyModelingScopeRule.stale_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise ModelingScopeError("scope_duplicate_target", "目标资源已有直接范围规则。")
            rule.datasource_id = item.datasource_id
            rule.table_schema_id = item.table_schema_id
            rule.target_type = item.target_type
            rule.resource_key = item.resource_key
            rule.field_key = item.field_key
            rule.reason = str(reason or rule.reason or "").strip() or None
            rule.resource_snapshot = dict(item.resource_snapshot or {})
            rule.stale_at = None
            rule.stale_reason = None
            rule.updated_by = user_id
            rebound_resource_key = item.resource_key
        await self.db.flush()
        after_scope = await self.resolve_project(project_id)
        state.revision = int(state.revision or 0) + 1
        state.scope_hash = after_scope.scope_hash
        state.updated_by = user_id
        self.db.add(AuditLog(
            user_id=user_id,
            action=f"ontology_modeling_scope.stale_rule_{action}",
            module="ontology",
            resource_type="ontology_modeling_scope",
            resource_id=int(project_id),
            old_value={"revision": expected_revision, "scope_hash": before_scope.scope_hash, "rule": before_rule},
            new_value={
                "revision": state.revision,
                "scope_hash": state.scope_hash,
                "stale_rule_id": int(stale_rule_id),
                "rebound_resource_key": rebound_resource_key,
                "reason": reason,
                "impact_hash": impact_hash if action == "rebind" else None,
            },
        ))
        await self.db.flush()
        return {
            "project_id": int(project_id),
            "revision": int(state.revision),
            "scope_hash": str(state.scope_hash or ""),
            "action": action,
            "stale_rule_id": int(stale_rule_id),
            "rebound_resource_key": rebound_resource_key,
            "business_refresh_events": ["ontology_modeling_scope_updated"],
        }

    async def reconcile_schema_inventory(
        self,
        *,
        project_id: int,
        datasource_id: int,
        schema_changed: bool = False,
    ) -> dict[str, Any]:
        """Rebind stable physical identities and stale rules after Schema refresh."""

        state = await self.get_state(project_id, for_update=True)
        previous_hash = str(state.scope_hash or "")
        inventory = await self.load_inventory(project_id, datasource_ids=[datasource_id])
        current_by_key = {item.resource_key: item for item in inventory}
        current_by_table_id = {
            int(item.table_schema_id): item
            for item in inventory
            if item.target_type == "table" and item.table_schema_id is not None
        }
        current_fields_by_identity = {
            (int(item.table_schema_id), str(item.field_key)): item
            for item in inventory
            if item.target_type == "field"
            and item.table_schema_id is not None
            and item.field_key
        }
        rules = (
            await self.db.execute(
                select(OntologyModelingScopeRule).where(
                    OntologyModelingScopeRule.project_id == int(project_id),
                    OntologyModelingScopeRule.datasource_id == int(datasource_id),
                    OntologyModelingScopeRule.stale_at.is_(None),
                )
            )
        ).scalars().all()
        rebound = 0
        stale = 0
        snapshot_updated = 0
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for rule in rules:
            if rule.resource_key in current_by_key:
                next_snapshot = dict(current_by_key[rule.resource_key].resource_snapshot or {})
                if dict(rule.resource_snapshot or {}) != next_snapshot:
                    rule.resource_snapshot = next_snapshot
                    snapshot_updated += 1
                continue
            snapshot = dict(rule.resource_snapshot or {})
            candidate = None
            table_schema_id = snapshot.get("table_schema_id") or rule.table_schema_id
            if rule.target_type == "table" and table_schema_id:
                candidate = current_by_table_id.get(int(table_schema_id))
            elif rule.target_type == "field" and table_schema_id:
                stable_field_key = str(snapshot.get("field_key") or rule.field_key or "")
                candidate = current_fields_by_identity.get((int(table_schema_id), stable_field_key))
            elif rule.target_type == "datasource":
                candidate = next((item for item in inventory if item.target_type == "datasource"), None)
            if candidate is not None:
                rule.resource_key = candidate.resource_key
                rule.table_schema_id = candidate.table_schema_id
                rule.field_key = candidate.field_key
                rule.resource_snapshot = dict(candidate.resource_snapshot or {})
                rebound += 1
            else:
                rule.stale_at = now
                rule.stale_reason = "schema_resource_missing_or_ambiguous"
                stale += 1
        await self.db.flush()
        project_scope = await self.resolve_project(project_id)
        semantic_changed = project_scope.scope_hash != previous_hash
        if semantic_changed or rebound or stale or snapshot_updated or schema_changed:
            state.revision = int(state.revision or 0) + 1
            state.scope_hash = project_scope.scope_hash
            self.db.add(
                AuditLog(
                    action="ontology_modeling_scope.schema_reconciled",
                    module="ontology",
                    resource_type="ontology_modeling_scope",
                    resource_id=int(project_id),
                    old_value={"scope_hash": previous_hash},
                    new_value={
                        "scope_hash": state.scope_hash,
                        "revision": state.revision,
                        "datasource_id": int(datasource_id),
                        "rebound_rule_count": rebound,
                        "stale_rule_count": stale,
                        "snapshot_updated_rule_count": snapshot_updated,
                        "schema_changed": bool(schema_changed),
                    },
                )
            )
            await self.db.flush()
            await self._refresh_relationship_bindings(project_id)
        return {
            "project_id": int(project_id),
            "datasource_id": int(datasource_id),
            "revision": int(state.revision or 0),
            "scope_hash": str(state.scope_hash or project_scope.scope_hash),
            "semantic_changed": semantic_changed,
            "rebound_rule_count": rebound,
            "stale_rule_count": stale,
            "snapshot_updated_rule_count": snapshot_updated,
            "schema_changed": bool(schema_changed),
        }

    async def _refresh_relationship_bindings(self, project_id: int, *, invalidate_evidence: bool = False) -> None:
        """范围与来源目录变化只失效执行绑定，不删除业务关系或修改冻结版本。"""
        from services.object_relationship_service import refresh_object_relationship_bindings
        from services.ontology_repository import OntologyRepository
        ontology_ids = (await self.db.execute(select(OntologyModel.id).where(
            OntologyModel.project_id == int(project_id)))).scalars().all()
        repository = OntologyRepository(self.db)
        for ontology_id in ontology_ids:
            await refresh_object_relationship_bindings(self.db, project_id=project_id,
                ontology_id=ontology_id, repository=repository, invalidate_evidence=invalidate_evidence)

    async def record_inventory_change(
        self,
        *,
        project_id: int,
        previous_scope_hash: str,
        reason: str,
        user_id: int | None,
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Advance the project revision after a source inventory transaction."""

        state = await self.get_state(project_id, for_update=True)
        current_scope = await self.resolve_project(project_id)
        state.revision = int(state.revision or 0) + 1
        state.scope_hash = current_scope.scope_hash
        state.updated_by = user_id
        self.db.add(
            AuditLog(
                user_id=user_id,
                action=f"ontology_modeling_scope.{reason}",
                module="ontology",
                resource_type="ontology_modeling_scope",
                resource_id=int(project_id),
                old_value={
                    "revision": state.revision - 1,
                    "scope_hash": str(previous_scope_hash or ""),
                },
                new_value={
                    "revision": state.revision,
                    "scope_hash": state.scope_hash,
                    **dict(details or {}),
                },
            )
        )
        await self.db.flush()
        await self._refresh_relationship_bindings(project_id)
        return {
            "project_id": int(project_id),
            "revision": int(state.revision),
            "scope_hash": str(state.scope_hash or ""),
            "semantic_changed": str(previous_scope_hash or "") != state.scope_hash,
            "business_refresh_events": ["ontology_modeling_scope_updated"],
        }

    async def find_inventory_item(
        self,
        *,
        project_id: int,
        datasource_id: int,
        target_type: str,
        table_schema_id: int | None = None,
        table_name: str | None = None,
        field_key: str | None = None,
        field_name: str | None = None,
    ) -> ScopeInventoryItem:
        inventory = await self.load_inventory(project_id, datasource_ids=[datasource_id])
        matches = [item for item in inventory if item.target_type == target_type]
        if target_type == "datasource":
            matches = [item for item in matches if item.datasource_id == int(datasource_id)]
        elif target_type == "table":
            matches = [
                item
                for item in matches
                if (table_schema_id and item.table_schema_id == int(table_schema_id))
                or (not table_schema_id and table_name and table_name in {item.table_name, item.table_ref})
            ]
        elif target_type == "field":
            matches = [
                item
                for item in matches
                if (
                    (table_schema_id and item.table_schema_id == int(table_schema_id))
                    or (not table_schema_id and table_name and table_name in {item.table_name, item.table_ref})
                )
                and (
                    (field_key and item.field_key == field_key)
                    or (not field_key and field_name and item.field_name == field_name)
                )
            ]
        if len(matches) != 1:
            raise ModelingScopeError(
                "scope_target_stale",
                "建模范围目标已失效或无法唯一定位。",
                details={
                    "datasource_id": datasource_id,
                    "target_type": target_type,
                    "table_schema_id": table_schema_id,
                    "table_name": table_name,
                    "field_key": field_key,
                    "field_name": field_name,
                    "match_count": len(matches),
                },
            )
        return matches[0]


@dataclass(frozen=True)
class SimpleScopeRule:
    resource_key: str
    directive: str
    reason: str | None = None
    stale_at: None = None


@dataclass(frozen=True)
class SimpleChange:
    target_type: str
    datasource_id: int
    table_schema_id: int | None
    table_name: str | None
    field_key: str | None
    field_name: str | None
    direct_state: str
    reason: str | None


def _conflict_summary(conflicts: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        "total": len(conflicts),
        "blocking": sum(1 for item in conflicts if item.get("severity") == "blocking"),
        "field_mapping": sum(1 for item in conflicts if item.get("kind") == "field_mapping"),
        "mapping_rule": sum(1 for item in conflicts if item.get("kind") == "mapping_rule"),
    }


__all__ = [
    "EXCLUDE",
    "INCLUDE",
    "INHERIT",
    "EffectiveScope",
    "ModelingScopeError",
    "OntologyModelingScopeService",
    "ResolvedProjectScope",
    "ScopeInventoryItem",
    "build_scope_inventory",
    "column_identity",
    "column_name",
    "classify_scope_conflicts",
    "conflict_identity",
    "compute_scope_hash",
    "compute_impact_hash",
    "datasource_resource_key",
    "field_resource_key",
    "mapping_rule_scope_conflicts",
    "resolve_effective_scope",
    "table_identity",
    "table_resource_key",
]
