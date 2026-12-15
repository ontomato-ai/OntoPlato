"""本体迁移包导入。

支持新建项目与已有项目新增模型；不静默合并/覆盖。业务记录与导入回执/outbox同事务，
文件按run归属校验与回收；提交后的重建是可恢复阶段，不把导入成功冒充当前可发布。

落库顺序（有真实依赖，不能随意调换）：

1. 建项目（过授权门禁、项目名冲突自动改名）
2. 建数据源 + 落文件原件 + 建数据源表结构 + 物理资产
3. 建本体并灌入本体结构（``import_snapshot``）
4. 灌字段映射（``restore_field_mappings``，按对象/属性**别名**解析，故必须在第 3 步之后）
5. 灌映射包
6. 写审计

第 4 步依赖第 3 步：``restore_field_mappings`` 用 ``entity_key``/``attr_key``/中英文名
去匹配已存在的对象与属性；结构没先落库，映射会整批落成 ``unresolved``。
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.log_config import get_logger
from app.models import (
    AnalyticsSemanticAsset,
    AnalyticsSemanticEvidenceReference,
    AnalyticsSemanticOntologyReference,
    AnalyticsSemanticQuestionReference,
    AuditLog,
    BusinessQuestion,
    BusinessQuestionEvidence,
    BusinessQuestionSet,
    DataSource,
    DatasourceRow,
    File,
    OntologyEntity,
    OntologyGraphLayout,
    OntologyMappingBundle,
    OntologyModel,
    OntologyQuestionReference,
    OntologyQuestionValidation,
    OntologyRevision,
    PhysicalAsset,
    Project,
    ProjectMember,
    Role,
    SourceDataRevision,
    TableSchema,
    UserRole,
)
from app.time_utils import utc_now
from services.datasource_secret_service import DataSourceSecretService
from services.datasource_types import FILE_SOURCE_TYPES
from services.api_sources.identity import is_api_source_type
from services.ontology_package.contract import (
    CREDENTIAL_PLACEHOLDER,
    CREDENTIALS_PLAINTEXT,
    KNOWN_SECTION_KEYS,
    MANIFEST_NAME,
    NOT_IMPORTED_SECTION_KEYS,
    NOT_IMPORTED_SECTION_REASONS,
    REQUIRED_SECTION_KEYS,
    SECTION_BY_KEY,
    evaluate_compatibility,
)
from services.ontology_package.file_integrity import (
    FileIntegrityError, FileStage, cleanup_import_files, copy_verified, safe_relative, validate_entries,
    register_file_stage,
)
from services.ontology_package.credentials import restore_credentials
from services.ontology_package.crypto import decrypt_package, is_encrypted_package, probe_package
from services.ontology_package.refs import (
    DATASOURCE_REF_KEY,
    RewriteStats,
    rewrite_for_import,
    rewrite_project_path_prefix,
)
from services.ontology_package.mapping_state import imported_bundle_state, restore_imported_mapping_suppression
from services.ontology_package.composition_compat import analyze_composition_package, remap_plan_sources
from services.ontology_repository import OntologyRepository
from services.ontology_snapshot_service import OntologySnapshotService

logger = get_logger(__name__)


class PackageImportError(Exception):
    """导入失败。消息面向用户，应可直接展示。"""


@dataclass
class ImportOptions:
    """导入选项。"""

    package_password: str | None = None
    #: 目标项目名；缺省用「源项目名（导入）」。
    project_name: str | None = None
    #: 导入到现有项目时传入；为空时保持原行为，新建项目。
    target_project_id: int | None = None
    #: 选择性导入：只导入这些分区。None = 导入全部已知分区。
    sections: Sequence[str] | None = None


@dataclass
class ImportResult:
    """导入结果与如实报告。"""

    project_id: int
    project_name: str
    ontology_id: int
    namespace: str
    counts: Dict[str, int] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    skipped_sections: List[str] = field(default_factory=list)
    ignored_sections: List[str] = field(default_factory=list)
    needs_refill: List[Dict[str, Any]] = field(default_factory=list)
    datasource_refs: Dict[str, int] = field(default_factory=dict)
    package_manifest: Dict[str, Any] = field(default_factory=dict)
    datasource_readiness: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "project_id": self.project_id,
            "project_name": self.project_name,
            "ontology_id": self.ontology_id,
            "namespace": self.namespace,
            "counts": dict(self.counts),
            "warnings": list(self.warnings),
            "skipped_sections": list(self.skipped_sections),
            "ignored_sections": list(self.ignored_sections),
            "needs_refill": list(self.needs_refill),
            "datasource_refs": dict(self.datasource_refs),
            "datasource_readiness": list(self.datasource_readiness),
            "package": {
                "contract_version": self.package_manifest.get("contract_version"),
                "format_version": self.package_manifest.get("format_version"),
                "source": self.package_manifest.get("source") or {},
                "producer": self.package_manifest.get("producer") or {},
                "options": self.package_manifest.get("options") or {},
            },
        }


def _read_json(archive: zipfile.ZipFile, path: str) -> Any:
    try:
        raw = archive.read(path)
    except KeyError as exc:
        raise PackageImportError(f"迁移包缺少文件：{path}") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageImportError(f"迁移包内文件格式非法：{path}") from exc


def _replace_snapshot_uid_values(payload: Any, replacements: Mapping[str, str]) -> None:
    """就地替换快照中的类型 UID，保持对象与身份规则引用一致。"""
    if isinstance(payload, MutableMapping):
        for key, value in list(payload.items()):
            if isinstance(value, str) and value in replacements:
                payload[key] = replacements[value]
            else:
                _replace_snapshot_uid_values(value, replacements)
    elif isinstance(payload, list):
        for index, value in enumerate(payload):
            if isinstance(value, str) and value in replacements:
                payload[index] = replacements[value]
            else:
                _replace_snapshot_uid_values(value, replacements)


def _snapshot_platform_identity_uids(snapshot: Mapping[str, Any]) -> set[str]:
    candidates: set[str] = set()
    for item in snapshot.get("classes") or snapshot.get("classDefs") or []:
        if not isinstance(item, Mapping):
            continue
        identity_rule = item.get("identity_rule")
        for value in (
            item.get("platform_identity_uid"),
            identity_rule.get("object_type_uid") if isinstance(identity_rule, Mapping) else None,
        ):
            uid = str(value or "").strip()
            if uid:
                candidates.add(uid)
    return candidates


def _remap_conflicting_platform_identity_uids(
    snapshot: Mapping[str, Any], existing_uids: set[str]
) -> Dict[str, str]:
    """同实例复制对象时给冲突的不可变 UID 换新；跨实例迁移保留原 UID。"""
    candidates = _snapshot_platform_identity_uids(snapshot)
    replacements = {
        uid: f"objtype_{uuid.uuid4().hex}"
        for uid in sorted(candidates & existing_uids)
    }
    if replacements:
        _replace_snapshot_uid_values(snapshot, replacements)
    return replacements


def open_package(blob: bytes, *, password: str | None) -> tuple[Dict[str, Any], zipfile.ZipFile, bytes]:
    """解密（如需）并打开迁移包，返回 ``(manifest, zip, zip_bytes)``。"""
    if not blob:
        raise PackageImportError("请选择要导入的迁移包文件")
    zip_bytes = blob
    if is_encrypted_package(blob):
        if not str(password or ""):
            raise PackageImportError("该迁移包已加密，请输入导出时设置的口令")
        zip_bytes = decrypt_package(blob, str(password))
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise PackageImportError("迁移包已损坏或不是有效的包文件") from exc
    from services.ontology_package.file_integrity import validate_archive
    try:
        validate_archive(archive)
    except ValueError as exc:
        archive.close()
        raise PackageImportError(str(exc)) from exc
    if MANIFEST_NAME not in archive.namelist():
        raise PackageImportError("迁移包缺少清单文件（manifest.json），可能不是本系统导出的包")
    manifest = _read_json(archive, MANIFEST_NAME)
    if not isinstance(manifest, Mapping):
        raise PackageImportError("迁移包清单格式非法")
    return dict(manifest), archive, zip_bytes


def _resolve_project_name(db_ready_names: set[str], source_name: str, requested: str | None) -> str:
    """决定目标项目名：缺省「源项目名（导入）」，重名自动加序号。"""
    base = " ".join(str(requested or "").strip().split())
    if not base:
        base = f"{source_name.strip() or '导入项目'}（导入）"
    candidate = base
    index = 2
    while candidate.casefold() in db_ready_names:
        candidate = f"{base} {index}"
        index += 1
    return candidate


async def _existing_visible_names(db: AsyncSession) -> set[str]:
    rows = (
        await db.execute(
            select(func.lower(Project.name)).where(Project.status != "deleted")
        )
    ).all()
    return {str(row[0]) for row in rows if row and row[0]}


async def _create_project(
    db: AsyncSession,
    *,
    user_id: int,
    name: str,
) -> Project:
    project = Project(
        name=name,
        description="由本体迁移包导入",
        work_dir=f"./storage/{uuid.uuid4().hex[:12]}",
        status="active",
        config={"imported_from_package": True},
    )
    db.add(project)
    await db.flush()

    db.add(
        ProjectMember(
            project_id=project.id,
            user_id=int(user_id),
            default_identity="project_admin",
            added_by=int(user_id),
        )
    )
    owner_role = (
        await db.execute(select(Role).where(Role.code == "project_admin"))
    ).scalar_one_or_none()
    if owner_role is not None:
        db.add(
            UserRole(
                user_id=int(user_id),
                role_id=owner_role.id,
                scope_type="project",
                scope_id=project.id,
                granted_by=int(user_id),
                granted_reason="package_import",
            )
        )
    await db.flush()
    return project


def _new_file_id() -> str:
    return f"file_{uuid.uuid4().hex[:24]}"


def _json_safe(payload: Any) -> Any:
    """把不可 JSON 序列化的类型归一（datetime/Decimal 等）。"""
    if payload is None or isinstance(payload, (str, int, float, bool)):
        return payload
    if isinstance(payload, Mapping):
        return {str(key): _json_safe(value) for key, value in payload.items()}
    if isinstance(payload, (list, tuple, set)):
        return [_json_safe(item) for item in payload]
    return str(payload)


def _materialize_packaged_files(
    archive: zipfile.ZipFile,
    *,
    new_project_id: int,
    file_entries: Sequence[Mapping[str, Any]],
    file_registry: Sequence[Mapping[str, Any]],
    result: ImportResult,
    path_namespace: str | None = None,
) -> Dict[str, Dict[str, Any]]:
    """按 run 隔离写入，所有原件逐字节验证；失败关闭且只清本 run。"""
    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").absolute()
    stage = FileStage(storage_root, int(new_project_id), path_namespace or uuid.uuid4().hex)
    result._file_stage = stage
    registry_by_ref = {str(row.get("datasource_ref") or ""): row for row in file_registry}
    outcome: Dict[str, Dict[str, Any]] = {}
    try:
        validate_entries(archive, file_entries)
        for entry in file_entries:
            ref = str(entry["datasource_ref"])
            configured = str(entry.get("configured_path") or "")
            if configured:
                configured = safe_relative(configured)
                parts = configured.split("/")
                source_project_id = int(entry.get("source_project_id") or 0)
                if len(parts) < 2 or parts[0] != str(source_project_id):
                    raise FileIntegrityError(f"原件路径不属于源项目：{configured}")
                relative = "/".join(parts[1:])
            else:
                relative = f"data_access/{ref}/{safe_relative(entry.get('file_name'))}"
            target_relative, target_path = stage.target(relative)
            with archive.open(str(entry["arcname"])) as source, target_path.open("xb") as sink:
                size, checksum = copy_verified(source, sink, size=entry["bytes"], sha256=entry["sha256"])
            stage.checksums[target_relative] = {"bytes": size, "sha256": checksum}
            stage._persist()
            file_id = _new_file_id()
            registry = dict(registry_by_ref.get(ref) or {})
            outcome[ref] = {
                "file_path": target_relative, "object_key": target_relative,
                "file_id": file_id, "file_name": entry.get("file_name") or target_path.name,
                "_registry": {
                    "file_id": file_id, "module": str(registry.get("module") or "data_access"),
                    "entity_type": registry.get("entity_type"), "entity_id": registry.get("entity_id"),
                    "file_name": str(registry.get("file_name") or entry.get("file_name") or target_path.name),
                    "file_path": target_relative, "file_type": registry.get("file_type"),
                    "file_size": size, "checksum": checksum, "extra_data": registry.get("extra_data"),
                },
            }
    except Exception as exc:
        stage.cleanup()
        raise PackageImportError(f"迁移包原件验证失败：{exc}") from exc
    return outcome


async def _create_datasources(
    db: AsyncSession,
    *,
    project_id: int,
    source_project_id: int,
    user_id: int,
    definitions: Sequence[Mapping[str, Any]],
    credentials_section: Mapping[str, Any],
    materialized: Mapping[str, Mapping[str, Any]],
    result: ImportResult,
) -> Dict[str, int]:
    """建数据源，返回 ``{datasource_ref: 新 datasource_id}``。"""
    ref_to_id: Dict[str, int] = {}
    credential_index = dict(credentials_section.get("datasources") or {})
    mode = str(credentials_section.get("mode") or "").strip().lower() or None
    credential_service = DataSourceSecretService(db)

    for definition in definitions:
        ref = str(definition.get("datasource_ref") or "").strip()
        if not ref:
            continue
        config = dict(definition.get("config") or {})
        if is_api_source_type(definition.get("type")):
            from services.ontology_package.api_resources import portable_api_config
            config = portable_api_config(config)
        envelope = dict(credential_index.get(ref) or {})
        paths = [str(item) for item in (envelope.get("paths") or [])]
        values = dict(envelope.get("values") or {})

        # 先做项目前缀改写（文件型数据源把项目 id 编进了路径），再回填凭据。
        for key in ("file_path", "object_key"):
            if key in config and source_project_id:
                config[key] = rewrite_project_path_prefix(
                    config[key],
                    old_project_id=int(source_project_id),
                    new_project_id=int(project_id),
                )
        materialized_entry = dict(materialized.get(ref) or {})
        datasource_type = str(definition.get("type") or "").strip().lower()
        if not materialized_entry and datasource_type in FILE_SOURCE_TYPES:
            # 原件与物化快照资格独立；缺原件不意味着已导入业务行不能读取。
            result.warnings.append(
                f"数据源「{definition.get('name')}」是文件型数据源，但迁移包内没有它的原件"
                "（导出时可能未勾选「文件型数据源原件」，或源环境原件已丢失）；"
                "本次如已包含完整业务行，可直接读取该快照；重新解析或恢复原件时仍需上传文件"
            )
        if materialized_entry:
            registry = materialized_entry.pop("_registry", None)
            config.update({key: value for key, value in materialized_entry.items() if value is not None})
            if registry:
                db.add(
                    File(
                        file_id=str(registry["file_id"]),
                        project_id=int(project_id),
                        module=str(registry.get("module") or "data_access"),
                        entity_type=registry.get("entity_type"),
                        entity_id=registry.get("entity_id"),
                        file_name=str(registry.get("file_name") or "文件"),
                        file_path=str(registry.get("file_path") or ""),
                        file_type=registry.get("file_type"),
                        file_size=registry.get("file_size"),
                        checksum=registry.get("checksum"),
                        uploader_id=int(user_id),
                        uploaded_at=utc_now(),
                        is_active=True,
                        version=1,
                        extra_data=registry.get("extra_data"),
                    )
                )

        if mode == CREDENTIALS_PLAINTEXT:
            failed = restore_credentials(config, values)
            if failed:
                result.warnings.append(
                    f"数据源「{definition.get('name')}」有 {len(failed)} 个凭据字段未能写入，导入后请检查"
                )
                result.needs_refill.append(
                    {"datasource_ref": ref, "name": definition.get("name"), "fields": failed}
                )
        else:
            # 脱敏包：去掉占位符，登记待重填，避免把占位符当真实密码去连库。
            for path in paths:
                _drop_path(config, path)
            if paths:
                result.needs_refill.append(
                    {"datasource_ref": ref, "name": definition.get("name"), "fields": paths}
                )

        datasource = DataSource(
            project_id=int(project_id),
            name=str(definition.get("name") or f"数据源-{ref}"),
            type=str(definition.get("type") or "excel"),
            config=config,
            status="pending",  # 源环境连接状态不能作为目标实例已验证证据。
        )
        db.add(datasource)
        await db.flush()
        ref_to_id[ref] = int(datasource.id)

        # 源实例若把凭据存加密表，目标实例沿用同样的存储方式（保持形态一致）。
        if mode == CREDENTIALS_PLAINTEXT and str(envelope.get("storage") or "") == "secret_ref" and values:
            try:
                inline_values = {}
                for path, value in values.items():
                    leaf = str(path).rstrip("/").split("/")[-1]
                    if leaf:
                        inline_values[leaf] = value
                if inline_values:
                    secret_ref = await credential_service.store(
                        project_id=int(project_id),
                        connector_key=str(definition.get("type") or ""),
                        values=inline_values,
                        datasource_id=int(datasource.id),
                        created_by=int(user_id),
                    )
                    merged = dict(datasource.config or {})
                    merged["secret_ref"] = secret_ref
                    datasource.config = merged
                    await db.flush()
            except Exception as exc:
                result.warnings.append(
                    f"数据源「{definition.get('name')}」的凭据未能加密存储（{exc}），已保留为普通配置"
                )

    return ref_to_id


def _drop_path(payload: Any, path: str) -> None:
    """复用凭据 JSON Pointer 清除占位符，数组槽位不发生位移。"""
    from services.ontology_package.credentials import drop_by_path
    drop_by_path(payload, path)


async def import_ontology_package(
    db: AsyncSession,
    *,
    blob: bytes,
    user_id: int,
    options: ImportOptions | None = None,
    commit: bool = True,
    import_run_id: str | None = None,
) -> ImportResult:
    """导入本体迁移包，新建项目并灌入本体、映射与数据源。

    ``commit=False`` 供调用方把导入并入更大的事务（测试也用它复用回滚夹具）：
    此时只 flush 不提交，回滚即完全撤销。
    """
    opts = options or ImportOptions()
    from services.ontology_package.import_runs import authorize_import
    await authorize_import(db, user_id=user_id, target_project_id=opts.target_project_id)
    manifest, archive, zip_bytes = open_package(blob, password=opts.package_password)

    verdict = evaluate_compatibility(manifest)
    if not verdict.readable:
        raise PackageImportError(verdict.reason)

    # 授权门禁：导入 = 建项目，必须与手动建项目同一把尺子。
    try:
        from app.services.license_guard import ensure_license_allows_project_creation

        if not opts.target_project_id:
            await ensure_license_allows_project_creation(db)
    except Exception as exc:
        if exc.__class__.__name__ in {"ForbiddenException"}:
            raise PackageImportError(str(exc)) from exc
        logger.warning("授权校验未通过或被跳过：%s", exc)

    source = dict(manifest.get("source") or {})
    result = ImportResult(
        project_id=0,
        project_name="",
        ontology_id=0,
        namespace=str(source.get("ontology_namespace") or ""),
        ignored_sections=list(verdict.ignored_sections),
        package_manifest=manifest,
    )

    requested = {str(item) for item in (opts.sections or []) if str(item).strip()}
    active = set(KNOWN_SECTION_KEYS)
    if requested:
        active = (requested & set(KNOWN_SECTION_KEYS)) | set(REQUIRED_SECTION_KEYS)
    dropped = sorted(set(KNOWN_SECTION_KEYS) - active)
    result.skipped_sections = [key for key in dropped if key in (manifest.get("capabilities") or [])]

    section_records = {
        str(item["key"]): dict(item)
        for item in (manifest.get("sections") or [])
        if isinstance(item, Mapping) and item.get("key")
    }

    from services.ontology_package.readiness import validate_section_selection
    validate_section_selection(opts.sections, set(section_records))

    # 「格式允许、本实现不导入」的分区必须显式报告，绝不静默丢弃
    # （历史缺口：导出侧可产出映射规则版本分区，导入侧却直接跳过且不提示）。
    for key in sorted(NOT_IMPORTED_SECTION_KEYS & set(section_records)):
        if key in active and key in (manifest.get("capabilities") or []):
            result.ignored_sections.append(key)
            reason = NOT_IMPORTED_SECTION_REASONS.get(key) or "当前系统未实现该分区的导入"
            result.warnings.append(f"迁移包包含「{key}」分区，未导入：{reason}")

    def load(key: str, default: Any = None) -> Any:
        if key not in active:
            return default
        record = section_records.get(key)
        if not record:
            return default
        path = str(record.get("path") or "")
        if not path:
            return default
        payload = _read_json(archive, path)
        expected = str(record.get("sha256") or "")
        if expected:
            actual = hashlib.sha256(archive.read(path)).hexdigest()
            if actual != expected:
                raise PackageImportError(f"迁移包分区校验失败：{key}（内容与清单不一致）")
        return payload

    target_project_id = int(opts.target_project_id or 0)
    stats = RewriteStats()
    binding_ref_to_id = {}
    project: Project | None = None
    created_project = False
    import_file_namespace: str | None = None
    try:
        if target_project_id:
            project = await db.get(Project, target_project_id)
            if project is None or str(project.status or "").lower() == "deleted":
                raise PackageImportError("目标项目不存在或已删除")
            from services.active_ontology import preserve_active_before_import
            await preserve_active_before_import(db, project)
            import_file_namespace = f"ontology-package-{uuid.uuid4().hex[:12]}"
        else:
            names = await _existing_visible_names(db)
            project_name = _resolve_project_name(
                names,
                str(source.get("project_name") or ""),
                opts.project_name,
            )
            project = await _create_project(db, user_id=user_id, name=project_name)
            created_project = True
        result.project_id = int(project.id)
        result.project_name = project.name

        # ---- 数据源 ---------------------------------------------------------
        # 分区形态：本实现导出为数组；同时接受 {"definitions": [...]} 以便未来/第三方扩展。
        definitions_payload = load("datasources.definitions", [])
        if isinstance(definitions_payload, Mapping):
            definitions = list(definitions_payload.get("definitions") or [])
        else:
            definitions = list(definitions_payload or [])
        credentials_payload = load("datasources.credentials", {}) or {}
        files_payload = load("datasources.files", {}) or {}
        file_entries = list(files_payload.get("files") or []) if isinstance(files_payload, Mapping) else []
        file_registry = list(files_payload.get("registry") or []) if isinstance(files_payload, Mapping) else []
        # 仅在有明确合并定义时替换历史快照。普通 SQL 数据集按包内来源和行导入。
        schemas_raw = load("datasources.schemas", []) or []
        model_section = load("ontology.model", {}) or {}
        mapping_payload = load("mappings.field", {}) or {}
        mapping_definitions = (
            list(mapping_payload.get("mapping_definitions") or [])
            if isinstance(mapping_payload, Mapping)
            else list(mapping_payload or [])
        )
        layout_raw = load("ontology.layout", None)
        rows_section = load("datasources.rows", None)
        all_definitions = list(definitions)
        composition_analysis = analyze_composition_package(
            definitions=definitions,
            schemas=schemas_raw if isinstance(schemas_raw, list) else [],
            model=model_section if isinstance(model_section, Mapping) else {},
            mappings=mapping_definitions,
            rows_section=rows_section,
            layout=layout_raw,
        )
        definitions = composition_analysis.definitions
        schema_rows = composition_analysis.schemas
        model_section = composition_analysis.model
        mapping_definitions = composition_analysis.mappings
        rows_section = composition_analysis.rows_section
        layout = composition_analysis.layout
        if composition_analysis.skipped_datasources:
            result.counts["legacy_composition_datasources_skipped"] = composition_analysis.skipped_datasources
            result.warnings.append(
                f"已识别 {composition_analysis.skipped_datasources} 个旧版合并快照数据源；"
                "将按画布计划恢复为逻辑血缘，不会在目标项目创建持久化中间表"
            )

        if 'datasources.files' in active:
            validate_entries(archive, file_entries)
        if import_run_id:
            from services.ontology_package.file_integrity import recover_staged_files
            await recover_staged_files(db, import_run_id, int(project.id))
        materialized = (
            _materialize_packaged_files(
                archive,
                new_project_id=int(project.id),
                file_entries=file_entries,
                file_registry=file_registry,
                result=result,
                path_namespace=import_run_id or import_file_namespace,
            )
            if file_entries
            else {}
        )

        register_file_stage(db, result)
        ref_to_id = await _create_datasources(
            db,
            project_id=int(project.id),
            source_project_id=int(source.get("project_id") or 0),
            user_id=int(user_id),
            definitions=definitions,
            credentials_section=credentials_payload if isinstance(credentials_payload, Mapping) else {},
            materialized=materialized,
            result=result,
        )
        result.datasource_refs = dict(ref_to_id)
        result.counts["datasources"] = len(ref_to_id)

        # ---- 数据源表结构 ---------------------------------------------------
        # schema_rows 已在上方完成旧合并快照过滤。
        schema_count = 0
        for row in schema_rows if isinstance(schema_rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            source_id = _resolve_ref_from_row(row, ref_to_id)
            if source_id is None:
                continue
            payload = rewrite_for_import(dict(row), ref_to_id=ref_to_id, binding_ref_to_id=binding_ref_to_id, stats=stats)
            db.add(
                TableSchema(
                    data_source_id=int(source_id),
                    schema_name=payload.get("schema_name"),
                    table_name=str(payload.get("table_name") or ""),
                    table_ref=payload.get("table_ref"),
                    table_comment=payload.get("table_comment"),
                    columns=payload.get("columns") or [],
                    primary_key=payload.get("primary_key") or [],
                    foreign_keys=payload.get("foreign_keys"),
                    indexes=payload.get("indexes"),
                    semantic_metadata=payload.get("semantic_metadata"),
                    row_count=payload.get("row_count"),
                )
            )
            schema_count += 1
        result.counts["datasource_schemas"] = schema_count

        await db.flush()
        from services.ontology_package.api_resources import import_api_resources, repair_project_api_resources
        api_resources = load("datasources.api_resources", None)
        if api_resources is not None:
            binding_ref_to_id = await import_api_resources(
                db, project_id=int(project.id), definitions=api_resources,
                ref_to_id=ref_to_id, warnings=result.warnings,
            )
            result.counts["api_resources"] = len(binding_ref_to_id)
            covered_refs = {str(item.get("datasource_ref") or "") for item in api_resources}
            for definition in definitions:
                if is_api_source_type(definition.get("type")) and str(definition.get("datasource_ref") or "") not in covered_refs:
                    result.warnings.append(f"API 数据源「{definition.get('name')}」未包含资源定义，需在目标实例重新选择资源")
        elif "datasources.api_resources" not in section_records:
            repair = await repair_project_api_resources(
                db, project_id=int(project.id), apply=True, datasource_ids=list(ref_to_id.values()),
            )
            result.counts["api_resources"] = repair["created"]
            result.warnings.extend(repair["warnings"])
            if repair["created"]:
                result.warnings.append("旧包无 API 资源分区，已从明确资源标识重建元数据；旧绑定 ID 不重绑，须重新核对引用与连接")

        # ---- 物理资产 -------------------------------------------------------
        asset_rows = load("datasources.assets", []) or []
        asset_count = 0
        asset_parent_links: List[Any] = []
        asset_id_map: Dict[int, int] = {}
        for row in asset_rows if isinstance(asset_rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            source_id = _resolve_ref_from_row(row, ref_to_id)
            if source_id is None:
                continue
            payload = rewrite_for_import(dict(row), ref_to_id=ref_to_id, binding_ref_to_id=binding_ref_to_id, stats=stats)
            asset = PhysicalAsset(
                project_id=int(project.id),
                data_source_id=int(source_id),
                # asset_type / asset_path 非空，缺省值保证历史包也能落库。
                asset_type=str(payload.get("asset_type") or "table"),
                asset_path=str(payload.get("asset_path") or payload.get("table_name") or "unknown"),
                display_name=payload.get("display_name"),
                native_name=payload.get("native_name"),
                schema_name=payload.get("schema_name"),
                table_name=payload.get("table_name"),
                sheet_name=payload.get("sheet_name"),
                file_path=payload.get("file_path"),
                ordinal=payload.get("ordinal"),
                raw_metadata=payload.get("raw_metadata"),
                discovered_at=payload.get("discovered_at"),
                last_seen_at=payload.get("last_seen_at"),
                is_active=True if payload.get("is_active") is None else bool(payload.get("is_active")),
            )
            db.add(asset)
            # 立刻 flush 拿到新 id，供第二遍重建父子层级使用。
            await db.flush()
            asset_count += 1
            source_asset_id = payload.get("source_asset_id")
            if isinstance(source_asset_id, int):
                asset_id_map[source_asset_id] = int(asset.id)
            parent_source_id = payload.get("parent_asset_id")
            if isinstance(parent_source_id, int):
                asset_parent_links.append((asset, parent_source_id))

        # 第二遍重建层级：父节点可能排在子节点之后，必须等全部落库后再连。
        for asset, parent_source_id in asset_parent_links:
            parent_new_id = asset_id_map.get(int(parent_source_id))
            if parent_new_id is None:
                result.warnings.append(
                    f"物理资产「{asset.asset_path}」的上级不在包内，已作为顶层资产导入"
                )
                continue
            asset.parent_asset_id = parent_new_id
        result.counts["physical_assets"] = asset_count
        await db.flush()

        # ---- 文件型数据源业务行 ---------------------------------------------
        # 用户 2026-10-19：只带原件/表结构不带数据行时，导入后的项目"看得到表、看不到数据"。
        # rows_section 已在上方过滤旧合并快照行。
        if isinstance(rows_section, Mapping) and rows_section:
            await _import_file_rows(
                db,
                project_id=int(project.id),
                user_id=int(user_id),
                payload=rows_section,
                ref_to_id=ref_to_id,
                result=result,
            )
        else:
            result.counts["datasource_rows"] = 0
            file_source_ids = [
                int(item.get("source_datasource_id") or 0)
                for item in definitions
                if str(item.get("type") or "").strip().lower() in FILE_SOURCE_TYPES
            ]
            if file_source_ids:
                result.warnings.append(
                    "迁移包未包含文件型数据源业务行，导入后数据预览/分析为空；"
                    "可在目标环境重新识别文件并物化数据"
                )

        # ---- 本体 -----------------------------------------------------------
        meta = load("ontology.meta", {}) or {}
        # model_section 已在上方移除旧合并快照来源引用。
        # 本体结构里的数据源引用同样要改写：`source_refs[].datasource_id` 与
        # `source_refs[].identity_rule.datasource_id` 在导出时都变成了 ``datasource_ref``。
        # 此前只改写了字段映射/问题引用、漏了本体快照 ⇒ 导入后身份规则只剩
        # ``datasource_ref: "ds-1"`` 没有目标数据源 id，身份样本校验报
        # 「请选择对象身份所属的数据源」（项目 546/548 真机，2026-10-19）。
        model_section = rewrite_for_import(model_section, ref_to_id=ref_to_id, binding_ref_to_id=binding_ref_to_id, stats=stats)
        if not isinstance(model_section, Mapping):
            model_section = {}
        ontology_namespace = str(
            meta.get("namespace")
            or source.get("ontology_namespace")
            or f"imported_{uuid.uuid4().hex[:8]}"
        )
        if target_project_id:
            existing_namespaces = {
                str(value)
                for value in (
                    await db.execute(
                        select(OntologyModel.namespace).where(
                            OntologyModel.project_id == int(project.id)
                        )
                    )
                ).scalars().all()
                if value
            }
            if ontology_namespace in existing_namespaces:
                ontology_namespace = f"{ontology_namespace}_imported_{uuid.uuid4().hex[:8]}"
        ontology = OntologyModel(
            project_id=int(project.id),
            namespace=ontology_namespace,
            version=str(meta.get("version") or source.get("ontology_version") or "v1.0"),
            status=str(meta.get("status") or "draft"),
            confidence=meta.get("confidence") if isinstance(meta.get("confidence"), int) else 100,
            created_by=int(user_id),
            model_json={
                "name": meta.get("display_name") or f"{project.name} 本体",
                "description": meta.get("description") or "",
                "imported_from_package": True,
            },
        )
        db.add(ontology)
        await db.flush()
        result.ontology_id = int(ontology.id)
        result.namespace = ontology.namespace

        model_section = dict(model_section)
        uid_candidates = _snapshot_platform_identity_uids(model_section)
        existing_uid_rows = (
            await db.execute(
                select(OntologyEntity.platform_identity_uid).where(
                    OntologyEntity.platform_identity_uid.in_(uid_candidates)
                )
            )
        ).scalars().all() if uid_candidates else []
        uid_replacements = _remap_conflicting_platform_identity_uids(
            model_section, {str(uid) for uid in existing_uid_rows if uid}
        )
        if uid_replacements:
            result.counts["ontology_platform_identity_uids_reminted"] = len(uid_replacements)
            result.warnings.append(
                f"检测到 {len(uid_replacements)} 个对象类型身份与当前平台已有对象冲突，"
                "已为导入副本生成新的平台身份；包内对象与身份规则引用已同步改写"
            )
        restored = await OntologySnapshotService(OntologyRepository(db)).import_snapshot(
            project_id=int(project.id),
            ontology_id=int(ontology.id),
            snapshot=model_section,
        )
        result.counts.update({f"ontology_{key}": int(value) for key, value in (restored or {}).items()})

        # 画布合并计划是逻辑血缘的事实源。导入阶段直接恢复该血缘，不物化
        # ds_composition_* 中间表；union 按分支身份，join 在主表同步期关联。
        if composition_analysis.plans:
            from services.object_composition_logical import save_logical_composition

            source_ref_by_source_id: dict[int, str] = {}
            for definition in all_definitions:
                try:
                    source_id = int(definition.get("source_datasource_id") or 0)
                except (TypeError, ValueError):
                    source_id = 0
                ref = str(definition.get("datasource_ref") or "").strip()
                if source_id > 0 and ref:
                    source_ref_by_source_id[source_id] = ref

            def resolve_composition_source(token: str) -> int | None:
                text_token = str(token or "").strip()
                if text_token in ref_to_id:
                    return int(ref_to_id[text_token])
                try:
                    source_id = int(text_token)
                except (TypeError, ValueError):
                    return None
                source_ref = source_ref_by_source_id.get(source_id)
                return int(ref_to_id[source_ref]) if source_ref in ref_to_id else None

            logical_count = 0
            for record in composition_analysis.plans:
                try:
                    plan = remap_plan_sources(record.plan, resolve_composition_source)
                    response, _status, succeeded = await save_logical_composition(
                        db,
                        {
                            "project_id": int(project.id),
                            "ontology_id": int(ontology.id),
                            "composition_target": record.target,
                            "composition_plan": plan,
                            "replace_existing_mappings": True,
                            "current_user_id": int(user_id),
                        },
                    )
                except Exception as exc:
                    if record.legacy_staging:
                        raise PackageImportError(
                            f"旧版合并计划「{record.target}」无法恢复为逻辑血缘：{exc}"
                        ) from exc
                    result.warnings.append(f"合并画布计划「{record.target}」未能导入：{exc}")
                    continue
                if not succeeded:
                    message = str(response.get("message") or "目标对象不存在") if isinstance(response, Mapping) else "目标对象不存在"
                    if record.legacy_staging:
                        raise PackageImportError(f"旧版合并计划「{record.target}」无法恢复：{message}")
                    result.warnings.append(f"合并画布计划「{record.target}」未导入：{message}")
                    continue
                logical_count += 1
            result.counts["logical_compositions"] = logical_count

        # 建一条基线修订：映射包（bundle）的 semantic_revision_id 是非空外键，
        # 必须指向真实修订；顺带给导入的本体一个可追溯的起点。
        baseline_snapshot = await OntologyRepository(db).export_snapshot(
            project_id=int(project.id), ontology_id=int(ontology.id), prepare_legacy=False
        )
        baseline_hash = hashlib.sha256(
            json.dumps(_json_safe(baseline_snapshot), ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        baseline_revision = OntologyRevision(
            project_id=int(project.id),
            ontology_id=int(ontology.id),
            revision_no=1,
            parent_revision_id=None,
            snapshot=_json_safe(baseline_snapshot),
            content_hash=baseline_hash,
            change_set_id=None,
            created_by=int(user_id),
        )
        db.add(baseline_revision)
        await db.flush()
        result.counts["ontology_revisions"] = 1

        # ---- 字段映射 -------------------------------------------------------
        # mapping_definitions 已在上方剔除旧合并快照直接映射，逻辑计划会重建分支映射。
        if mapping_definitions:
            rewritten = rewrite_for_import(mapping_definitions, ref_to_id=ref_to_id, binding_ref_to_id=binding_ref_to_id, stats=stats)
            mapping_result = await OntologyRepository(db).restore_field_mappings(
                project_id=int(project.id),
                ontology_id=int(ontology.id),
                definitions=list(rewritten),
                updated_by="package_import",
            )
            suppressed_count = await restore_imported_mapping_suppression(
                db, project_id=int(project.id), ontology_id=int(ontology.id), user_id=int(user_id),
            )
            result.counts["field_mappings_scope_suppressed"] = suppressed_count
            if suppressed_count:
                result.warnings.append(
                    f"已保留 {suppressed_count} 条映射的范围排除决定与原因；迁移包不含源项目范围服务状态，"
                    "已清空源范围 hash，需在目标项目核对范围并重新确认。"
                )
            result.counts["field_mappings"] = int(mapping_result.get("restored") or 0)
            result.counts["field_mappings_unresolved"] = int(mapping_result.get("unresolved") or 0)
            if int(mapping_result.get("unresolved") or 0) > 0:
                result.warnings.append(
                    f"有 {mapping_result.get('unresolved')} 条字段映射未能在目标项目解析"
                    "（通常是缺少对应数据源或对象/属性未导入），已在映射中以「未解析」保留"
                )
        else:
            result.counts["field_mappings"] = 0

        # 映射规则编译**不在导入事务内做**：编译服务内部会 commit（它把规则画布/IR 当独立写路径），
        # 在导入事务中调用会破坏"要么全成功、要么全回滚"的原子性（commit=False 的调用方也会被提交）。
        # 由 API 在导入事务提交后调用 compile_imported_mapping_rules()（见 app/api/ontology/package.py）。

        # ---- 映射包 ---------------------------------------------------------
        bundle_rows = load("mappings.bundles", []) or []
        bundle_count = 0
        for row in bundle_rows if isinstance(bundle_rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            payload = rewrite_for_import(dict(row), ref_to_id=ref_to_id, binding_ref_to_id=binding_ref_to_id, stats=stats)
            db.add(
                OntologyMappingBundle(
                    project_id=int(project.id),
                    ontology_id=int(ontology.id),
                    # 源实例的修订 id 在目标实例无意义，统一切到本次导入的基线修订。
                    semantic_revision_id=int(baseline_revision.id),
                    bundle_no=payload.get("bundle_no"),
                    **imported_bundle_state(payload, semantic_revision_id=int(baseline_revision.id)),
                    created_by=int(user_id),
                )
            )
            bundle_count += 1
        result.counts["mapping_bundles"] = bundle_count
        if bundle_count:
            result.warnings.append(
                f"已将 {bundle_count} 个映射包导入为 draft（needs_rebuild）；源规则版本、验证结果和来源快照"
                "未作为目标可执行证据，需在目标项目重新编译并生成映射包。"
            )

        # ---- 图谱布局（可选） -------------------------------------------------
        # layout 已归一化；旧 nodes/viewport 根键不再作为 view_key 导入。
        if isinstance(layout, Mapping) and layout:
            for view_key, view in layout.items():
                if not isinstance(view, Mapping):
                    continue
                db.add(
                    OntologyGraphLayout(
                        project_id=int(project.id),
                        ontology_id=int(ontology.id),
                        view_key=str(view_key),
                        node_positions=view.get("node_positions") or view.get("nodes") or {},
                        viewport=view.get("viewport") or {},
                    )
                )
                result.counts["graph_layouts"] = int(result.counts.get("graph_layouts") or 0) + 1

        # ---- 业务问题（可选分区） ---------------------------------------------
        # 顺序要求：必须在**本体结构 + 字段映射之后**——本体支撑引用要指向新本体；
        # 问数语义又引用业务问题，所以业务问题必须先于问数语义导入。
        business_payload = load("business.questions", None)
        question_key_map: Dict[str, str] = {}
        question_id_map: Dict[int, int] = {}
        question_set_id_map: Dict[int, int] = {}
        if isinstance(business_payload, Mapping) and business_payload:
            question_key_map, question_id_map, question_set_id_map = await _import_business_questions(
                db,
                project_id=int(project.id),
                ontology_id=int(ontology.id),
                user_id=int(user_id),
                # 必须先解析 datasource_ref → 目标项目的新数据源 id，
                # 否则问题依据里的数据源引用会整批落成 NULL（测试抓到的真实缺陷）。
                payload=rewrite_for_import(business_payload, ref_to_id=ref_to_id, binding_ref_to_id=binding_ref_to_id, stats=stats),
                result=result,
            )
        else:
            result.counts["business_questions"] = 0

        # ---- 业务问题可回答性验证结果（可选分区） -------------------------------
        # 发布检查第 5 步读 ontology_question_validations；缺了会把导入项目误判成
        # 「业务问题尚未完成可回答性验证」（用户 2026-10-19 反馈的阻断项之一）。
        validations_payload = load("business.question_validations", None)
        if isinstance(validations_payload, Mapping) and validations_payload:
            _import_question_validations(
                db,
                project_id=int(project.id),
                ontology_id=int(ontology.id),
                payload=validations_payload,
                question_id_map=question_id_map,
                question_set_id_map=question_set_id_map,
                result=result,
            )
        else:
            result.counts["question_validations"] = 0

        # ---- 问数语义（可选分区） ---------------------------------------------
        analytics_payload = load("analytics.semantics", None)
        if isinstance(analytics_payload, Mapping) and analytics_payload:
            await _import_analytics_semantics(
                db,
                project_id=int(project.id),
                user_id=int(user_id),
                payload=rewrite_for_import(analytics_payload, ref_to_id=ref_to_id, binding_ref_to_id=binding_ref_to_id, stats=stats),
                question_key_map=question_key_map,
                question_id_map=question_id_map,
                result=result,
            )

        db.add(
            AuditLog(
                user_id=int(user_id),
                action="ontology_package.import",
                module="ontology",
                resource_type="project",
                resource_id=int(project.id),
                new_value={
                    "project_name": project.name,
                    "contract_version": manifest.get("contract_version"),
                    "source_project": source.get("project_name"),
                    "source_namespace": source.get("ontology_namespace"),
                    "counts": dict(result.counts),
                    "package_sha256": hashlib.sha256(zip_bytes).hexdigest()[:32],
                },
            )
        )
        from services.ontology_package.readiness import source_readiness
        result.datasource_readiness = source_readiness(
            definitions, row_section=rows_section, files_section=files_payload,
            api_resources=load("datasources.api_resources", []) or [], needs_refill=result.needs_refill,
        )
        result.counts["rewrite_resolved"] = stats.datasource_refs_resolved
        result.counts["rewrite_unresolved"] = stats.datasource_refs_unresolved
        unresolved_bindings = sorted({ref for ref in stats.unresolved_refs if ref.startswith("resource_binding")})
        if unresolved_bindings:
            result.warnings.append("以下 API 资源引用无法精确重绑，已置空，需人工重新绑定：" + "、".join(unresolved_bindings))
        await db.flush()
        if import_run_id:
            from services.ontology_package.import_runs import mark_import_committed
            await mark_import_committed(db, import_run_id, result)
        if commit:
            await db.commit()
        return result
    except Exception:
        await db.rollback()
        try:
            cleanup_import_files(result)
        except Exception:  # 清理失败不掩盖原始异常
            logger.warning("清理导入 run 原件失败", exc_info=True)
        raise
    finally:
        archive.close()


def _resolve_ref_from_row(row: Mapping[str, Any], ref_to_id: Mapping[str, int]) -> int | None:
    """从行里取数据源引用并解析成目标项目的新数据源 id。

    只认 ``datasource_ref``。行里的 ``datasource_id`` 是**源实例**的数字 id，在目标实例
    没有任何意义——按它去找数据源一定找错，所以宁可返回 None（上层跳过该行并留痕），
    也不做「碰巧对上就绑定」的危险猜测。
    """
    ref = str(row.get(DATASOURCE_REF_KEY) or "").strip()
    if not ref:
        return None
    return ref_to_id.get(ref)


# --------------------------------------------------------------------------- #
# 业务问题 / 问数语义（可选分区）
# --------------------------------------------------------------------------- #


async def _load_existing_keys(db: AsyncSession, column: Any) -> set[str]:
    """取某列全库已有值，用于业务键冲突检测。

    业务问题的 ``question_set_id``/``question_id``/``evidence_id`` 是**全局唯一**字符串键
    （不是按项目隔离），同一实例导入两次同一个包会撞唯一约束，所以必须先查已有值。
    """
    rows = (await db.execute(select(column))).all()
    return {str(row[0]).strip() for row in rows if row[0] not in (None, "")}


def _claim_business_key(existing: set[str], base: Any, *, fallback_prefix: str, suffix: str) -> str:
    """占用一个业务键：原键可用就保留（保证包内引用继续有效），冲突则加后缀。"""
    candidate = str(base or "").strip()
    if not candidate:
        candidate = f"{fallback_prefix}_{uuid.uuid4().hex[:16]}"
    if candidate not in existing:
        existing.add(candidate)
        return candidate
    candidate = f"{candidate}_{suffix}"
    while candidate in existing:
        candidate = f"{candidate[:-4]}_{uuid.uuid4().hex[:4]}" if len(candidate) > 4 else f"{candidate}_{uuid.uuid4().hex[:4]}"
    existing.add(candidate)
    return candidate


def _rewrite_question_key_refs(values: Any, key_map: Mapping[str, str]) -> Any:
    """把问数语义里指向业务问题的键（``question_refs`` 列表 / ``question_key``）改成导入后的键。"""
    if isinstance(values, list):
        return [key_map.get(str(item), item) if isinstance(item, str) else item for item in values]
    if isinstance(values, str):
        return key_map.get(values, values)
    return values


async def _import_file_rows(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int,
    payload: Mapping[str, Any],
    ref_to_id: Mapping[str, int],
    result: ImportResult,
) -> int:
    """导入文件型数据源已持久化的业务行，并建一条导入修订（用户 2026-10-19）。

    只装原件、不装业务行时，目标项目"看得到表、看不到数据"：预览/源分析/映射样例试跑都读 ``datasource_rows``。这里按源行原样落库（row_key / 行序 / source_row_ref 保留），
    并为每个数据源建一条 ``accepted`` 修订，供托管数据对账与数据版本读取。
    """
    from services.ontology_package.row_snapshot import json_bytes, prepare_rows

    grouped = prepare_rows(payload, ref_to_id=ref_to_id, result=result)
    total = 0
    for datasource_id, items in grouped.items():
        datasource = await db.get(DataSource, int(datasource_id))
        if datasource is None or int(getattr(datasource, "project_id", 0) or 0) != int(project_id):
            result.counts["datasource_rows_rejected"] = len(items)
            raise ValueError("迁移业务行的数据源不属于目标项目")
        imported_rows: List[DatasourceRow] = []
        fingerprint = hashlib.sha256()
        for item in items:
            table_name = item["table_name"]
            row_data = item["row_data"]
            row_index = item["row_index"]
            source_row_ref = item["source_row_ref"]
            row_key = item["row_key"]
            row_hash = item["row_hash"]
            fingerprint.update(json_bytes({
                "table_name": table_name, "row_key": row_key, "row_index": row_index,
                "row_data": row_data, "source_row_ref": source_row_ref,
            }) + b"\n")
            imported_rows.append(DatasourceRow(
                datasource_id=int(datasource_id),
                table_name=table_name,
                row_key=row_key,
                row_index=row_index,
                row_data=dict(row_data),
                row_hash=row_hash,
                row_version=int(item.get("row_version") or 1),
                row_state=str(item.get("row_state") or "active"),
                source_row_ref=dict(source_row_ref),
            ))
        if not imported_rows:
            continue
        db.add_all(imported_rows)
        await db.flush()
        revision = SourceDataRevision(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            parent_revision_id=None,
            schema_snapshot_id=None,
            content_fingerprint="sha256:" + fingerprint.hexdigest(),
            row_count=len(imported_rows),
            origin="package_import",
            status="accepted",
            created_by=int(user_id),
        )
        db.add(revision)
        await db.flush()
        for row in imported_rows:
            row.data_revision_id = int(revision.id)
        datasource.current_data_revision_id = int(revision.id)
        datasource.status = "connected"  # 文件快照已在目标实例校验并物化。
        config = dict(datasource.config or {})
        processing = config.get("excel_processing")
        if isinstance(processing, Mapping):
            config["excel_processing"] = {
                **dict(processing),
                "stage": "completed",
                "rows_ready": True,
                "completion_pending": False,
                "processed_rows": len(imported_rows),
                "total_rows": len(imported_rows),
            }
            datasource.config = config
        total += len(imported_rows)

    await db.flush()
    result.counts["datasource_rows"] = total
    return total


def _import_question_validations(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    payload: Mapping[str, Any],
    question_id_map: Mapping[int, int],
    question_set_id_map: Mapping[int, int],
    result: ImportResult,
) -> int:
    """导入业务问题可回答性验证结果（发布检查第 5 步依赖它）。"""
    validations = payload.get("validations") if isinstance(payload, Mapping) else None
    if not isinstance(validations, list):
        result.counts["question_validations"] = 0
        return 0
    from datetime import datetime
    from services.ontology_package.validation_evidence import imported_question_evidence

    imported = 0
    for row in validations:
        if not isinstance(row, Mapping):
            continue
        source_question_id = row.get("source_question_id")
        target_question_id = (
            question_id_map.get(int(source_question_id))
            if isinstance(source_question_id, int)
            else None
        )
        if not target_question_id:
            continue
        source_set_id = row.get("source_question_set_id")
        target_set_id = (
            question_set_id_map.get(int(source_set_id))
            if isinstance(source_set_id, int)
            else None
        )
        validated_at = row.get("validated_at")
        if isinstance(validated_at, str):
            try:
                validated_at = datetime.fromisoformat(validated_at.replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                validated_at = None
        record = OntologyQuestionValidation(
            validation_id=f"val_imp_{uuid.uuid4().hex[:20]}",
            project_id=int(project_id),
            ontology_version_id=int(ontology_id),
            question_set_id=int(target_set_id) if target_set_id else None,
            question_id=int(target_question_id),
            validation_status="not_validated",
            answerability_score=float(row.get("answerability_score") or 0),
            coverage_score=float(row.get("coverage_score") or 0),
            missing_entities=row.get("missing_entities") or [],
            missing_relations=row.get("missing_relations") or [],
            missing_attributes=row.get("missing_attributes") or [],
            ambiguity_notes=row.get("ambiguity_notes"),
            evidence_path=imported_question_evidence(row),
            suggested_repairs=row.get("suggested_repairs") or [],
            validated_by=str(row.get("validated_by") or "package_import"),
            validated_at=validated_at or utc_now(),
        )
        db.add(record)
        imported += 1
    result.counts["question_validations"] = imported
    if imported:
        result.warnings.append('源实例业务问题验证已作为历史证据保留，目标实例须重新验证后才能作为当前发布依据。')
    return imported


async def _import_business_questions(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    user_id: int,
    payload: Mapping[str, Any],
    result: ImportResult,
) -> tuple[Dict[str, str], Dict[int, int], Dict[int, int]]:
    """导入业务问题分区。

    返回三个映射：``{源业务键: 目标业务键}``（资产里的 ``question_refs``）、
    ``{源问题行 id: 目标行 id}``（``analytics_semantic_question_refs.question_id`` 这种整数外键）、
    ``{源问题集行 id: 目标行 id}``（问题可回答性验证结果需要它）。
    """
    suffix = f"p{int(project_id)}"
    existing_set_keys = await _load_existing_keys(db, BusinessQuestionSet.question_set_id)
    existing_question_keys = await _load_existing_keys(db, BusinessQuestion.question_id)
    existing_evidence_keys = await _load_existing_keys(db, BusinessQuestionEvidence.evidence_id)

    set_id_map: Dict[int, int] = {}
    for row in payload.get("question_sets") or []:
        if not isinstance(row, Mapping):
            continue
        record = BusinessQuestionSet(
            question_set_id=_claim_business_key(
                existing_set_keys, row.get("question_set_id"), fallback_prefix="bqs", suffix=suffix
            ),
            project_id=int(project_id),
            name=str(row.get("name") or "业务问题集"),
            description=row.get("description"),
            scope_type=str(row.get("scope_type") or "project"),
            target_module=str(row.get("target_module") or "knowledge_extraction"),
            version=int(row.get("version") or 1),
            status=str(row.get("status") or "draft"),
            created_by=int(user_id),
        )
        db.add(record)
        await db.flush()
        source_id = row.get("source_row_id")
        if isinstance(source_id, int):
            set_id_map[source_id] = int(record.id)
    result.counts["business_question_sets"] = len(set_id_map)

    question_id_map: Dict[int, int] = {}
    question_key_map: Dict[str, str] = {}
    for row in payload.get("questions") or []:
        if not isinstance(row, Mapping):
            continue
        source_set_id = row.get("source_question_set_id")
        target_set_id = set_id_map.get(source_set_id) if isinstance(source_set_id, int) else None
        if target_set_id is None:
            result.warnings.append(
                f"业务问题「{row.get('title')}」的问题集不在包内，已跳过该问题"
            )
            continue
        original_key = str(row.get("question_id") or "").strip()
        final_key = _claim_business_key(
            existing_question_keys, original_key, fallback_prefix="bq", suffix=suffix
        )
        record = BusinessQuestion(
            question_id=final_key,
            project_id=int(project_id),
            question_set_id=int(target_set_id),
            title=str(row.get("title") or "未命名问题"),
            question_text=str(row.get("question_text") or ""),
            question_type=str(row.get("question_type") or "descriptive"),
            complexity_level=str(row.get("complexity_level") or "medium"),
            scenario_type=str(row.get("scenario_type") or "general"),
            priority=str(row.get("priority") or "medium"),
            status=str(row.get("status") or "confirmed"),
            origin=str(row.get("origin") or "ai_generated"),
            confidence_score=row.get("confidence_score"),
            evidence_summary=row.get("evidence_summary"),
            expected_answer_shape=row.get("expected_answer_shape") or {},
            expected_entities=row.get("expected_entities") or [],
            expected_relations=row.get("expected_relations") or [],
            expected_attributes=row.get("expected_attributes") or [],
            expected_datasources=row.get("expected_datasources") or [],
            notes=row.get("notes"),
            created_by=int(user_id),
            reviewed_by=None,
        )
        db.add(record)
        await db.flush()
        source_id = row.get("source_row_id")
        if isinstance(source_id, int):
            question_id_map[source_id] = int(record.id)
        if original_key:
            question_key_map[original_key] = final_key
    result.counts["business_questions"] = len(question_id_map)
    await db.flush()

    evidence_count = 0
    for row in payload.get("evidences") or []:
        if not isinstance(row, Mapping):
            continue
        source_question_id = row.get("source_question_id")
        target_question_id = (
            question_id_map.get(source_question_id) if isinstance(source_question_id, int) else None
        )
        if target_question_id is None:
            continue
        db.add(
            BusinessQuestionEvidence(
                evidence_id=_claim_business_key(
                    existing_evidence_keys, row.get("evidence_id"), fallback_prefix="bqe", suffix=suffix
                ),
                question_id=int(target_question_id),
                source_type=str(row.get("source_type") or "unknown"),
                # 这是证据自己的来源 id 列（String），与追溯用的 source_row_id 无关
                source_id=row.get("source_id"),
                # datasource_id 已被 rewrite_for_import 解析成目标项目的新数据源 id；
                # 指向知识素材/逻辑表的软引用在导出时已改名 source_*，这里一律不绑定
                # （裸 id 在目标实例可能指向不相干的另一行）。
                datasource_id=row.get("datasource_id"),
                logical_table_id=None,
                document_id=None,
                knowledge_fragment_id=None,
                entity_id=row.get("entity_id"),
                relation_id=row.get("relation_id"),
                confidence_score=row.get("confidence_score"),
                note=row.get("note"),
            )
        )
        evidence_count += 1
    result.counts["business_question_evidences"] = evidence_count

    reference_count = 0
    for row in payload.get("ontology_references") or []:
        if not isinstance(row, Mapping):
            continue
        source_question_id = row.get("source_question_id")
        target_question_id = (
            question_id_map.get(source_question_id) if isinstance(source_question_id, int) else None
        )
        if target_question_id is None:
            continue
        db.add(
            OntologyQuestionReference(
                project_id=int(project_id),
                # 包内只有一个本体，统一指向本次导入的新本体
                ontology_id=int(ontology_id),
                question_id=int(target_question_id),
                target_type=str(row.get("target_type") or "object"),
                target_key=str(row.get("target_key") or ""),
                support_role=str(row.get("support_role") or "required_object"),
                validation_status=str(row.get("validation_status") or "supported"),
                missing_reason=row.get("missing_reason"),
                evidence_refs=row.get("evidence_refs") or [],
                confidence=float(row.get("confidence") or 0),
                source=str(row.get("source") or "agent"),
                reason=row.get("reason"),
                metadata_json=row.get("metadata_json") or {},
                created_by=int(user_id),
            )
        )
        reference_count += 1
    result.counts["ontology_question_references"] = reference_count
    await db.flush()
    return question_key_map, question_id_map, set_id_map


async def _import_analytics_semantics(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int,
    payload: Mapping[str, Any],
    question_key_map: Mapping[str, str],
    question_id_map: Mapping[int, int],
    result: ImportResult,
) -> None:
    """导入问数语义分区（资产 → 问题/本体/依据引用）。"""
    asset_id_map: Dict[int, int] = {}
    knowledge_evidence_refs = 0
    for row in payload.get("assets") or []:
        if not isinstance(row, Mapping):
            continue
        raw_evidence_refs = row.get("evidence_refs") or []
        if isinstance(raw_evidence_refs, list):
            knowledge_evidence_refs += len(raw_evidence_refs)
        record = AnalyticsSemanticAsset(
            project_id=int(project_id),
            asset_type=str(row.get("asset_type") or "term"),
            name=str(row.get("name") or "未命名语义资产"),
            description=row.get("description"),
            aliases=row.get("aliases") or [],
            expression=row.get("expression"),
            conditions=row.get("conditions") or [],
            ontology_refs=row.get("ontology_refs") or [],
            field_refs=row.get("field_refs") or [],
            # 资产里的 question_refs 是业务问题业务键，按导入后的新键改写
            question_refs=_rewrite_question_key_refs(row.get("question_refs") or [], question_key_map),
            evidence_refs=raw_evidence_refs,
            status=str(row.get("status") or "draft"),
            confidence=float(row.get("confidence") or 0),
            metadata_json=row.get("metadata_json") or {},
            created_by=int(user_id),
            created_by_agent_run_id=None,
        )
        db.add(record)
        await db.flush()
        source_id = row.get("source_row_id")
        if isinstance(source_id, int):
            asset_id_map[source_id] = int(record.id)
    result.counts["analytics_semantic_assets"] = len(asset_id_map)
    await db.flush()

    question_ref_count = 0
    for row in payload.get("question_refs") or []:
        if not isinstance(row, Mapping):
            continue
        target_asset_id = asset_id_map.get(row.get("source_asset_id"))
        if target_asset_id is None:
            continue
        source_question_id = row.get("source_question_id")
        db.add(
            AnalyticsSemanticQuestionReference(
                project_id=int(project_id),
                asset_id=int(target_asset_id),
                # 源实例的裸整数外键在这里**可以精确重绑**：同一个事务里刚建过业务问题，
                # question_id_map 就是权威映射，不是猜测；映射不到（问题未随包导入）才置空。
                question_id=(
                    question_id_map.get(source_question_id)
                    if isinstance(source_question_id, int)
                    else None
                ),
                question_key=_rewrite_question_key_refs(row.get("question_key"), question_key_map),
                role=str(row.get("role") or "supports"),
                confidence=float(row.get("confidence") or 0),
                metadata_json=row.get("metadata_json") or {},
            )
        )
        question_ref_count += 1
        _ = source_question_id
    result.counts["analytics_semantic_question_refs"] = question_ref_count

    ontology_ref_count = 0
    for row in payload.get("ontology_refs") or []:
        if not isinstance(row, Mapping):
            continue
        target_asset_id = asset_id_map.get(row.get("source_asset_id"))
        if target_asset_id is None:
            continue
        db.add(
            AnalyticsSemanticOntologyReference(
                project_id=int(project_id),
                asset_id=int(target_asset_id),
                target_type=str(row.get("target_type") or "object"),
                target_key=str(row.get("target_key") or ""),
                role=str(row.get("role") or "explains"),
                confidence=float(row.get("confidence") or 0),
                metadata_json=row.get("metadata_json") or {},
            )
        )
        ontology_ref_count += 1
    result.counts["analytics_semantic_ontology_refs"] = ontology_ref_count

    evidence_ref_count = 0
    for row in payload.get("evidence_refs") or []:
        if not isinstance(row, Mapping):
            continue
        target_asset_id = asset_id_map.get(row.get("source_asset_id"))
        if target_asset_id is None:
            continue
        db.add(
            AnalyticsSemanticEvidenceReference(
                project_id=int(project_id),
                asset_id=int(target_asset_id),
                evidence_type=str(row.get("evidence_type") or "unknown"),
                evidence_ref=str(row.get("evidence_ref") or ""),
                excerpt=row.get("excerpt"),
                confidence=float(row.get("confidence") or 0),
                metadata_json=row.get("metadata_json") or {},
            )
        )
        evidence_ref_count += 1
    result.counts["analytics_semantic_evidence_refs"] = evidence_ref_count
    await db.flush()

    if knowledge_evidence_refs or evidence_ref_count:
        # 依据引用指向知识素材（术语/对象/关系/资料），而知识素材不在迁移包内：
        # 如实提示，避免用户以为依据也能在新环境打开。
        result.warnings.append(
            f"问数语义含 {knowledge_evidence_refs + evidence_ref_count} 条「依据引用」，"
            "它们指向知识素材（知识素材不在迁移包内，本包只装本体）；"
            "依据文字仍保留在资产上，如需可追溯原文请另行迁移知识素材"
        )


async def inspect_ontology_package(blob: bytes, *, password: str | None = None) -> Dict[str, Any]:
    """只看不导：给导入界面用的预检信息。

    - 加密包且未给口令 → 返回 ``needs_password=True`` 与信封来源信息，不尝试解密；
    - 否则返回清单摘要 + 兼容结论 + 建议项目名，让用户确认后再真正导入。
    """
    if is_encrypted_package(blob) and not str(password or ""):
        probe = probe_package(blob)
        return {
            "encrypted": True,
            "needs_password": True,
            "compatible": None,
            "compatibility_reason": "该迁移包已加密，请输入导出时设置的口令",
            "source": {},
            "producer": {},
            "options": {},
            "sections": [],
            "counts": {},
            "suggested_project_name": "",
            "can_import": False,
            "envelope": {
                "contract": probe.get("contract"),
                "format_version": probe.get("format_version"),
                "plain_bytes": probe.get("plain_bytes"),
                "plain_sha256": probe.get("plain_sha256"),
                "exported_at": probe.get("exported_at"),
            },
        }

    manifest, archive, _zip_bytes = open_package(blob, password=password)
    try:
        verdict = evaluate_compatibility(manifest)
        counts: Dict[str, int] = {}
        sections: List[Dict[str, Any]] = []
        for item in manifest.get("sections") or []:
            if not isinstance(item, Mapping):
                continue
            sections.append(
                {
                    "key": str(item.get("key") or ""),
                    "known": str(item.get("key") or "") in KNOWN_SECTION_KEYS,
                    "bytes": item.get("bytes"),
                    "counts": dict(item.get("counts") or {}),
                }
            )
            for name, value in dict(item.get("counts") or {}).items():
                try:
                    counts[str(name)] = max(int(counts.get(str(name)) or 0), int(value))
                except (TypeError, ValueError):
                    continue
        source = dict(manifest.get("source") or {})
        from services.ontology_package.readiness import SECTION_DEPENDENCIES, source_readiness
        records = {str(item.get('key')): item for item in manifest.get('sections') or [] if isinstance(item, Mapping)}
        def read_section(key, default):
            record = records.get(key)
            if not record:
                return default
            raw = archive.read(record['path'])
            if not record.get('sha256') or hashlib.sha256(raw).hexdigest() != record['sha256']:
                raise PackageImportError(f'迁移包分区校验失败：{key}')
            return json.loads(raw.decode('utf-8'))
        definitions = read_section('datasources.definitions', [])
        if isinstance(definitions, Mapping):
            definitions = definitions.get('definitions') or []
        readiness = source_readiness(definitions,
            row_section=read_section('datasources.rows', {}),
            files_section=read_section('datasources.files', {}),
            api_resources=read_section('datasources.api_resources', []))
        return {
            "encrypted": is_encrypted_package(blob),
            "needs_password": False,
            "compatible": verdict.readable,
            "compatibility_reason": verdict.reason,
            "ignored_sections": list(verdict.ignored_sections),
            "missing_capabilities": list(verdict.missing_capabilities),
            "missing_required_sections": list(verdict.missing_required_sections),
            "source": source,
            "producer": dict(manifest.get("producer") or {}),
            "options": dict(manifest.get("options") or {}),
            "contract_version": manifest.get("contract_version"),
            "format_version": manifest.get("format_version"),
            "min_reader_version": manifest.get("min_reader_version"),
            "datasource_count": manifest.get("datasource_count"),
            "sections": sections,
            "section_dependencies": SECTION_DEPENDENCIES,
            "datasource_readiness": readiness,
            "counts": counts,
            "suggested_project_name": f"{source.get('project_name') or '导入项目'}（导入）",
            "can_import": verdict.readable,
        }
    finally:
        archive.close()


async def compile_imported_mapping_rules(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    updated_by: str = "package_import",
) -> Dict[str, Any]:
    """导入事务提交后，按字段映射在目标项目重编译可执行规则 + IR（用户 2026-10-19）。

    为什么必须放在导入事务之外：字段映射只是"定义"，发布检查/数据同步读的是编译产物；
    而编译服务内部会 commit（它把规则画布/IR 当独立写路径），放进导入事务会破坏原子性
    （`commit=False` 的调用方也会被中途提交）。文件业务行已在导入事务内落库，
    因此这里可以顺带把新生成的中高风险规则跑样例试跑。
    """
    from services.tools.adapters.ontology import _auto_compile_mapping_rules_after_write

    try:
        # 目标实例按实际持久行重建文件字段证据，再编译迁移来的语义映射。
        from services.file_table_curation import rebuild_local_structured_type_evidence
        from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
        from app.models import OntologyFieldMapping
        imported_source_ids = select(OntologyFieldMapping.datasource_id).where(
            OntologyFieldMapping.project_id == int(project_id), OntologyFieldMapping.ontology_id == int(ontology_id))
        source_rows = (await db.execute(select(DataSource).where(
            DataSource.project_id == int(project_id), DataSource.type.in_(LOCAL_STRUCTURED_SOURCE_TYPES),
            DataSource.id.in_(imported_source_ids)
        ))).scalars().all()
        for source in source_rows:
            await rebuild_local_structured_type_evidence(db, datasource_id=int(source.id))
        await db.commit()
        summary = await _auto_compile_mapping_rules_after_write(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            updated_by=updated_by,
            run_dry_run=True,
        )
        return dict(summary) if isinstance(summary, Mapping) else {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("import auto compile mapping rules failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


__all__ = [
    "PackageImportError",
    "ImportOptions",
    "ImportResult",
    "open_package",
    "inspect_ontology_package",
    "import_ontology_package",
    "compile_imported_mapping_rules",
]
