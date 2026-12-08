"""本体迁移包导出。

产出「只装本体」的标准包：本体模型 + 字段映射 + 数据映射 + 数据源配置
（文件型数据源连原件），不含知识资产、问数语义、业务问题与运行记录。

实现要点：

- **复用既有序列化**：本体结构取 ``OntologyRepository.export_snapshot``，字段映射取
  ``list_field_mappings``。这两个形状已经被导入侧消费（``import_snapshot`` /
  ``restore_field_mappings``），因此导出/导入天然对称，不需要另造一套中间格式。
- **只带被本体引用的数据源**：从本体快照 + 字段映射里收集 ``datasource_id``，
  只打包这些数据源；项目里其它无关数据源不进包，避免「迁移包越滚越大」。
- **落盘流式打包**：文件型数据源的原件可能是大文件，走 ``ZipFile.write`` 从磁盘流式写入
  临时文件，不把二进制读进内存。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.log_config import get_logger
from app.models import (
    AnalyticsSemanticAsset,
    AnalyticsSemanticEvidenceReference,
    AnalyticsSemanticOntologyReference,
    AnalyticsSemanticQuestionReference,
    BusinessQuestion,
    BusinessQuestionEvidence,
    BusinessQuestionSet,
    DataSource,
    DatasourceRow,
    File as FileRecord,
    OntologyGraphLayout,
    OntologyMappingBundle,
    OntologyModel,
    OntologyQuestionReference,
    OntologyQuestionValidation,
    PhysicalAsset,
    Project,
    TableSchema,
)
from app.time_utils import utc_now_iso
from services.datasource_catalog import _resolve_file_path
from services.datasource_secret_service import DataSourceSecretService, merge_datasource_secret_values
from services.datasource_secrets import connector_secret_fields
from services.datasource_types import FILE_SOURCE_TYPES, LOCAL_STRUCTURED_SOURCE_TYPES
from services.ontology_package.contract import (
    CREDENTIALS_PLAINTEXT,
    MANIFEST_NAME,
    README_NAME,
    SECTION_BY_KEY,
    SectionRecord,
    build_manifest,
)
from services.ontology_package.credentials import (
    DatasourceCredentialEnvelope,
    CredentialSafetyError,
    collect_credential_paths,
    extract_credentials,
    redact_credentials,
    resolve_credentials_mode,
)
from services.ontology_package.credential_policy import declared_credential_fields, verify_redacted_credentials
from services.ontology_package.file_integrity import (
    FileIntegrityError, owned_path, safe_relative, write_verified_zip_file,
)
from services.ontology_package.crypto import encrypt_package
from services.ontology_package.composition_compat import (
    clean_internal_model_sources,
    composition_layout_plans,
    filter_internal_mapping_definitions,
    key_fields_from_identity,
    legacy_datasource_ids_from_assets,
    normalize_layout_section,
    plan_schema_records,
    plan_source_ids,
    prune_stale_composition_source_refs,
    remap_plan_sources,
)
from services.object_composition import view_key as composition_view_key
from services.ontology_package.refs import (
    RewriteStats,
    build_datasource_ref_map,
    collect_datasource_ids,
    rewrite_for_export,
)
from services.ontology_package.mapping_state import (
    MAPPING_VOLATILE_PROJECTION_KEYS,
    portable_bundle_manifest,
    portable_mapping_definition,
)
from services.ontology_repository import OntologyRepository

logger = get_logger(__name__)

#: 单个文件型数据源原件的默认大小上限（超出则跳过并如实报告）。
DEFAULT_MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
#: 包内文件总量默认上限。
DEFAULT_MAX_TOTAL_FILE_BYTES = 4 * 1024 * 1024 * 1024
#: 包内文件型数据源业务行的默认上限（条数 / 估算字节）。超限的数据源会跳过并如实报告，
#: 目标环境仍可凭原件重新识别（只是首次打开时看不到数据）。
DEFAULT_MAX_ROW_ROWS = 200_000
DEFAULT_MAX_ROW_BYTES = 128 * 1024 * 1024

@dataclass
class ExportOptions:
    """导出选项。默认值即「安全且完整」的一档。"""

    #: 凭据模式：``plaintext``（需配口令加密）或 ``redacted``。
    credentials_mode: str = CREDENTIALS_PLAINTEXT
    #: 是否打包文件型数据源原件。
    include_files: bool = True
    #: 是否打包数据源表结构快照（字段映射重绑依赖它，默认带上）。
    include_schemas: bool = True
    #: 是否打包文件型数据源**已持久化的业务行**（数据预览/分析/样本样例试跑依赖它；默认带上）。
    include_rows: bool = True
    #: 是否打包物理资产目录。
    include_assets: bool = True
    #: 是否打包映射包（mapping bundle）。
    include_bundles: bool = True
    #: 是否打包业务问题（可选分区，默认一起带走）。
    include_business_questions: bool = True
    #: 是否打包问数语义资产（可选分区，默认一起带走）。
    include_analytics_semantics: bool = True
    #: 包口令。明文模式必填。
    package_password: str | None = None
    #: 单文件上限。
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    #: 文件总量上限。
    max_total_file_bytes: int = DEFAULT_MAX_TOTAL_FILE_BYTES


@dataclass
class ExportResult:
    """导出结果。``path`` 是落盘的包文件，调用方负责在响应结束后清理。"""

    path: Path
    filename: str
    encrypted: bool
    bytes: int
    manifest: Dict[str, Any]
    report: Dict[str, Any] = field(default_factory=dict)


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False, default=str).encode("utf-8")


def _row_to_dict(row: Any, *, skip: Sequence[str] = ("id",)) -> Dict[str, Any]:
    """把 ORM 行按列名转成 dict。

    走 ``__table__.columns`` 而不是手写字段清单：表加列时自动带上，不会悄悄漏字段
    （这是「向上兼容」在导出侧的体现）。
    """
    payload: Dict[str, Any] = {}
    for column in row.__table__.columns:
        name = column.name
        if name in skip:
            continue
        value = getattr(row, name, None)
        payload[name] = value
    return payload


def _json_safe(payload: Any) -> Any:
    """把不可 JSON 序列化的类型归一（datetime/Decimal 等）。"""
    if payload is None or isinstance(payload, (str, int, float, bool)):
        return payload
    if isinstance(payload, Mapping):
        return {str(key): _json_safe(value) for key, value in payload.items()}
    if isinstance(payload, (list, tuple, set)):
        return [_json_safe(item) for item in payload]
    return str(payload)


def _safe_arc_name(name: str) -> str:
    cleaned = str(name or "unnamed").replace("\\", "/").split("/")[-1]
    cleaned = cleaned.strip() or "unnamed"
    return cleaned.replace("\x00", "")


async def _load_datasources(db: AsyncSession, *, project_id: int, datasource_ids: Sequence[int]) -> List[DataSource]:
    if not datasource_ids:
        return []
    rows = (
        await db.execute(
            select(DataSource)
            .where(DataSource.project_id == project_id, DataSource.id.in_(list(datasource_ids)))
            .order_by(DataSource.id)
        )
    ).scalars().all()
    return list(rows)


async def _credential_envelope_for_datasource(
    db: AsyncSession,
    *,
    project_id: int,
    datasource: DataSource,
    options: ExportOptions,
    report: Dict[str, Any],
) -> tuple[Dict[str, Any], DatasourceCredentialEnvelope]:
    """在产包前证明凭据归档完整；失败消息不包含凭据、名称或外部异常。"""
    config = dict(datasource.config or {})
    secret_ref = str(config.get("secret_ref") or "").strip()
    public_config = {key: value for key, value in config.items() if key not in {"secret_ref", "has_secret"}}
    secret_values: Dict[str, Any] = {}
    if secret_ref:
        try:
            secret_values = await DataSourceSecretService(db).resolve(
                project_id=project_id, secret_ref=secret_ref, datasource_id=int(datasource.id),
            )
        except Exception:
            raise CredentialSafetyError("凭据无法安全读取，已中止导出") from None
    full_config = _json_safe(merge_datasource_secret_values(str(datasource.type or ""), public_config, secret_values))
    from services.api_sources.identity import is_api_source_type
    if is_api_source_type(datasource.type):
        from services.ontology_package.api_resources import portable_api_config
        full_config = portable_api_config(full_config)
    declared = declared_credential_fields(full_config, connector_secret_fields(str(datasource.type or "")))
    paths = collect_credential_paths(full_config, declared_fields=declared)
    envelope = DatasourceCredentialEnvelope(paths=list(paths), storage="secret_ref" if secret_ref else "inline")
    if resolve_credentials_mode(options.credentials_mode) == CREDENTIALS_PLAINTEXT:
        envelope.values = extract_credentials(full_config, paths)
        return full_config, envelope
    config_out = redact_credentials(full_config, paths)
    verify_redacted_credentials(config_out, paths, declared_fields=declared)
    envelope.needs_refill = list(paths)
    return config_out, envelope


async def _build_datasource_section(
    db: AsyncSession,
    *,
    project_id: int,
    id_to_ref: Mapping[int, str],
    options: ExportOptions,
    stats: RewriteStats,
    report: Dict[str, Any],
) -> tuple[List[Dict[str, Any]], Dict[str, DatasourceCredentialEnvelope], List[Dict[str, Any]]]:
    """构造数据源定义分区，并算出凭据信封与文件清单。"""
    datasources = await _load_datasources(db, project_id=project_id, datasource_ids=list(id_to_ref.keys()))
    credential_service = DataSourceSecretService(db)
    definitions: List[Dict[str, Any]] = []
    envelopes: Dict[str, DatasourceCredentialEnvelope] = {}
    file_entries: List[Dict[str, Any]] = []

    plaintext = resolve_credentials_mode(options.credentials_mode) == CREDENTIALS_PLAINTEXT

    for datasource in datasources:
        ref = id_to_ref.get(int(datasource.id))
        if not ref:
            continue
        config = dict(datasource.config or {})
        config_out, envelope = await _credential_envelope_for_datasource(
            db, project_id=project_id, datasource=datasource, options=options, report=report,
        )
        envelopes[ref] = envelope

        definition = {
            "datasource_ref": ref,
            "source_datasource_id": int(datasource.id),
            "name": datasource.name,
            "type": datasource.type,
            "status": datasource.status,
            "config": config_out,
            "credentials": envelope.to_dict(include_values=plaintext),
            "created_at": datasource.created_at,
            "connected_at": datasource.connected_at,
        }

        if str(datasource.type or "").strip().lower() in FILE_SOURCE_TYPES:
            _build_packaged_files(project_id=project_id, ref=ref, config=config,
                                  options=options, report=report, file_entries=file_entries)
        definitions.append(definition)

    return definitions, envelopes, file_entries


def _build_packaged_files(*, project_id: int, ref: str, config: Mapping[str, Any],
                          options: ExportOptions, report: Dict[str, Any],
                          file_entries: List[Dict[str, Any]]) -> None:
    """先选择、核验和预算所有原件，漏带逐来源明示；清单只包含将写入的文件。"""
    if not options.include_files:
        report.setdefault("file_integrity", []).append({"datasource_ref": ref, "included": False,
                                                       "reason": "files_disabled"})
        return
    try:
        resolved = _resolve_file_path(project_id, config)
        if resolved is None:
            raise FileIntegrityError("未找到原件")
        root = Path(settings.FILE_STORAGE_PATH or "./storage").absolute()
        relative = Path(resolved).absolute().relative_to(root).as_posix()
        safe_relative(relative)
        if relative.split("/")[0] != str(project_id):
            raise FileIntegrityError("原件不属于源项目")
        resolved = owned_path(root, relative)
        if not resolved.is_file():
            raise FileIntegrityError("原件不是普通文件")
        size = resolved.stat().st_size
        if size > options.max_file_bytes:
            raise FileIntegrityError(f"原件超过单文件预算（{options.max_file_bytes} 字节）")
        if size + sum(int(item["bytes"]) for item in file_entries) > options.max_total_file_bytes:
            raise FileIntegrityError(f"原件超过总预算（{options.max_total_file_bytes} 字节）")
        entry = {"datasource_ref": ref, "arcname": f"files/{ref}/{_safe_arc_name(resolved.name)}",
                 "file_name": resolved.name, "bytes": size, "sha256": _file_sha256(resolved),
                 "source_project_id": project_id, "configured_path": relative,
                 "_resolved_path": resolved}
        file_entries.append(entry)
        report.setdefault("file_integrity", []).append({"datasource_ref": ref, "included": True,
                                                       "bytes": size, "sha256": entry["sha256"]})
    except (OSError, ValueError) as exc:
        report.setdefault("warnings", []).append(f"数据源「{ref}」原件未携带：{exc}")
        report.setdefault("file_integrity", []).append({"datasource_ref": ref, "included": False,
                                                       "reason": str(exc)})


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: 业务问题/问数语义里指向**未随包搬运**的实体的软引用键（裸整数、无外键）。
#: 这类值导入后极可能指向目标实例里**不相干的另一行**（id 复用），所以导出时统一改名为
#: ``source_*`` 只作追溯，导入时丢弃——绝不按原值绑定（与 datasource_ref 的「不猜」原则一致）。
UNPORTED_SOFT_REF_KEYS = (
    "logical_table_id",
    "document_id",
    "knowledge_fragment_id",
    "ontology_version_id",
)


def _rename_keys(payload: Mapping[str, Any], mapping: Mapping[str, str]) -> Dict[str, Any]:
    return {mapping.get(str(key), str(key)): value for key, value in payload.items()}


def _detach_unported_soft_refs(payload: Dict[str, Any]) -> Dict[str, Any]:
    """把指向未搬运实体的软引用改名成 ``source_*``（保留可追溯、不再当有效引用）。"""
    for key in UNPORTED_SOFT_REF_KEYS:
        if key in payload:
            payload[f"source_{key}"] = payload.pop(key)
    return payload


async def _build_business_questions_section(db: AsyncSession, *, project_id: int) -> Dict[str, Any]:
    """组装业务问题分区（问题集 → 问题 → 依据 / 本体支撑引用）。

    层级靠**自增整数外键**串起来（``business_questions.question_set_id`` 是 int，
    与问题集的字符串业务键 ``question_set_id`` 同名不同义），所以这里把 int 外键统一改名为
    ``source_*``，导入侧按新 id 重建父子关系。
    """
    sets = (
        await db.execute(
            select(BusinessQuestionSet)
            .where(BusinessQuestionSet.project_id == int(project_id))
            .order_by(BusinessQuestionSet.id)
        )
    ).scalars().all()
    questions = (
        await db.execute(
            select(BusinessQuestion)
            .where(BusinessQuestion.project_id == int(project_id))
            .order_by(BusinessQuestion.id)
        )
    ).scalars().all()
    question_ids = [int(row.id) for row in questions]
    evidences = (
        await db.execute(
            select(BusinessQuestionEvidence)
            .where(BusinessQuestionEvidence.question_id.in_(question_ids))
            .order_by(BusinessQuestionEvidence.id)
        )
    ).scalars().all() if question_ids else []
    references = (
        await db.execute(
            select(OntologyQuestionReference)
            .where(OntologyQuestionReference.project_id == int(project_id))
            .order_by(OntologyQuestionReference.id)
        )
    ).scalars().all()

    return {
        # 追溯用的源行 id 一律叫 source_row_id：`business_question_evidences` 真有一列
        # 叫 `source_id`（证据来源 id），用 source_id 做追溯键会把它覆盖掉。
        "question_sets": [
            {**_row_to_dict(row, skip=("id", "created_by")), "source_row_id": int(row.id)} for row in sets
        ],
        "questions": [
            _rename_keys(
                {**_row_to_dict(row, skip=("id", "created_by", "reviewed_by")), "source_row_id": int(row.id)},
                {"question_set_id": "source_question_set_id"},
            )
            for row in questions
        ],
        "evidences": [
            _detach_unported_soft_refs(
                _rename_keys(
                    _row_to_dict(row, skip=("id",)),
                    {"question_id": "source_question_id"},
                )
            )
            for row in evidences
        ],
        # ontology_id 是硬外键，但目标实例的本体是新建的：导出只留问题归属，
        # 导入侧统一指向本次导入的新本体。
        "ontology_references": [
            {
                **_row_to_dict(row, skip=("id", "ontology_id", "created_by")),
                "source_question_id": int(row.question_id),
            }
            for row in references
        ],
    }


async def _build_analytics_semantics_section(db: AsyncSession, *, project_id: int) -> Dict[str, Any]:
    """组装问数语义分区（资产 → 问题/本体/依据三类引用）。

    资产自带的 ``ontology_refs`` / ``field_refs`` / ``question_refs`` 存的是**语义名与业务键**
    （如 ``订单``、``订单.配送时长``、``bq_xxx``），可跨实例直接使用；
    只有 ``evidence_refs`` 里的知识资产整数 id 会悬空（知识素材不在迁移包内）。
    """
    assets = (
        await db.execute(
            select(AnalyticsSemanticAsset)
            .where(AnalyticsSemanticAsset.project_id == int(project_id))
            .order_by(AnalyticsSemanticAsset.id)
        )
    ).scalars().all()
    asset_ids = [int(row.id) for row in assets]
    question_refs = (
        await db.execute(
            select(AnalyticsSemanticQuestionReference)
            .where(AnalyticsSemanticQuestionReference.asset_id.in_(asset_ids))
            .order_by(AnalyticsSemanticQuestionReference.id)
        )
    ).scalars().all() if asset_ids else []
    ontology_refs = (
        await db.execute(
            select(AnalyticsSemanticOntologyReference)
            .where(AnalyticsSemanticOntologyReference.asset_id.in_(asset_ids))
            .order_by(AnalyticsSemanticOntologyReference.id)
        )
    ).scalars().all() if asset_ids else []
    evidence_refs = (
        await db.execute(
            select(AnalyticsSemanticEvidenceReference)
            .where(AnalyticsSemanticEvidenceReference.asset_id.in_(asset_ids))
            .order_by(AnalyticsSemanticEvidenceReference.id)
        )
    ).scalars().all() if asset_ids else []

    return {
        "assets": [
            # created_by_agent_run_id 是源实例的运行 id，搬过去无意义
            {
                **_row_to_dict(row, skip=("id", "created_by", "created_by_agent_run_id")),
                "source_row_id": int(row.id),
            }
            for row in assets
        ],
        "question_refs": [
            _rename_keys(
                _row_to_dict(row, skip=("id",)),
                {"asset_id": "source_asset_id", "question_id": "source_question_id"},
            )
            for row in question_refs
        ],
        "ontology_refs": [
            _rename_keys(_row_to_dict(row, skip=("id",)), {"asset_id": "source_asset_id"})
            for row in ontology_refs
        ],
        "evidence_refs": [
            _rename_keys(_row_to_dict(row, skip=("id",)), {"asset_id": "source_asset_id"})
            for row in evidence_refs
        ],
    }


async def _build_file_rows_section(
    db: AsyncSession,
    *,
    project_id: int,
    definitions: Sequence[Mapping[str, Any]],
    include_rows: bool,
    report: Dict[str, Any],
) -> Dict[str, Any] | None:
    """导出文件型数据源已持久化的业务行（用户 2026-10-19）。

    导入侧只带原件 + 表结构时，目标项目打开数据源会"看得到表、看不到数据"
    （预览/分析/样例试跑都读 ``datasource_rows``）。这里把业务行随包带过去，
    让导入后的项目开箱即用；关系型数据源不适用（它们按连接实时读取）。

    上限：超过条数/字节上限的数据源整体跳过并报告，不产出半截数据。
    """
    if not include_rows:
        report.setdefault("skipped_sections", []).append("datasources.rows")
        return None
    file_datasources = [
        (str(item.get("datasource_ref") or ""), int(item.get("source_datasource_id") or 0))
        for item in definitions
        if str(item.get("type") or "").strip().lower() in LOCAL_STRUCTURED_SOURCE_TYPES
        and int(item.get("source_datasource_id") or 0) > 0
    ]
    if not file_datasources:
        return None

    from services.ontology_package.row_snapshot import build_rows_snapshot

    return await build_rows_snapshot(
        db, project_id=project_id,
        definitions=[item for item in definitions
                     if str(item.get("type") or "").strip().lower() in LOCAL_STRUCTURED_SOURCE_TYPES
                     and int(item.get("source_datasource_id") or 0) > 0],
        max_rows=DEFAULT_MAX_ROW_ROWS, max_bytes=DEFAULT_MAX_ROW_BYTES, report=report,
    )


async def _build_question_validations_section(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> Dict[str, Any] | None:
    """导出业务问题的可回答性验证结果（发布检查第 5 步依赖它）。"""
    rows = (
        await db.execute(
            select(OntologyQuestionValidation)
            .where(
                OntologyQuestionValidation.project_id == int(project_id),
                OntologyQuestionValidation.ontology_version_id == int(ontology_id),
            )
            .order_by(OntologyQuestionValidation.id)
        )
    ).scalars().all()
    if not rows:
        return None
    return {
        "validations": [
            {
                **_row_to_dict(
                    row,
                    skip=("id", "validation_id", "project_id", "ontology_version_id", "question_id", "question_set_id"),
                ),
                "source_question_id": int(row.question_id),
                "source_question_set_id": int(row.question_set_id) if row.question_set_id else None,
            }
            for row in rows
        ],
        "counts": {"validations": len(rows)},
    }


def _mapping_is_suppressed(definition: Mapping[str, Any]) -> bool:
    if bool(definition.get("scope_suppressed")):
        return True
    raw_payload = definition.get("raw_payload")
    return isinstance(raw_payload, Mapping) and bool(raw_payload.get("scope_suppressed"))

def _schema_export_dict(row: TableSchema) -> dict[str, Any]:
    return {
        "data_source_id": int(row.data_source_id),
        "table_name": row.table_name,
        "semantic_metadata": dict(row.semantic_metadata or {}),
    }


def _class_by_target(snapshot: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for entity in snapshot.get("classes") or []:
        if not isinstance(entity, Mapping):
            continue
        for key in (entity.get("class_name"), entity.get("entity_key"), entity.get("class_alias")):
            text = str(key or "").strip()
            if text:
                result.setdefault(text, entity)
    return result


def _portable_composition_plans(
    *, snapshot: Mapping[str, Any], schema_records: Sequence[Any], manual_layouts: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    classes = _class_by_target(snapshot)
    plans = {
        record.target: dict(record.plan)
        for record in schema_records
        if record.target in classes
    }
    for plan in composition_layout_plans(manual_layouts):
        target = str(plan.get("target") or "").strip()
        if target not in classes:
            continue
        payload = dict(plan)
        if not payload.get("key_fields"):
            schema_plan = plans.get(target) or {}
            payload["key_fields"] = list(schema_plan.get("key_fields") or [])
        if not payload.get("key_fields"):
            payload["key_fields"] = key_fields_from_identity(classes[target])
        plans[target] = payload
    return plans


def _portable_layout_section(
    *, snapshot: Mapping[str, Any], plans: Mapping[str, Mapping[str, Any]],
    manual_layouts: Mapping[str, Mapping[str, Any]], id_to_ref: Mapping[int, str],
) -> dict[str, Any]:
    layout = normalize_layout_section(snapshot.get("layout"), include_composition=False)

    def resolve_source(token: str) -> str | None:
        text = str(token or "").strip()
        if text in set(id_to_ref.values()):
            return text
        try:
            source_id = int(text)
        except (TypeError, ValueError):
            return None
        return id_to_ref.get(source_id)

    for frozen_plan in plans.values():
        plan = remap_plan_sources(frozen_plan, resolve_source)
        target = str(plan.get("target") or "").strip()
        key = composition_view_key(target)
        source_view = manual_layouts.get(key) or {}
        viewport = source_view.get("viewport") if isinstance(source_view.get("viewport"), Mapping) else {}
        layout[key] = {
            "node_positions": {"union": plan},
            "viewport": dict(viewport),
        }
    return layout

async def export_ontology_package(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    exported_by: str | None = None,
    options: ExportOptions | None = None,
) -> ExportResult:
    """导出一个本体的迁移包，返回落盘文件与清单。"""
    opts = options or ExportOptions()
    mode = resolve_credentials_mode(opts.credentials_mode)
    if mode == CREDENTIALS_PLAINTEXT and not str(opts.package_password or ""):
        raise ValueError("明文包含凭据时必须设置迁移包口令（用于加密包文件）")

    project = (
        await db.execute(select(Project).where(Project.id == int(project_id)))
    ).scalar_one_or_none()
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")
    ontology = (
        await db.execute(
            select(OntologyModel).where(
                OntologyModel.id == int(ontology_id),
                OntologyModel.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if ontology is None:
        raise ValueError(f"本体不存在：{ontology_id}")

    repo = OntologyRepository(db)
    await repo.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)

    report: Dict[str, Any] = {"warnings": [], "skipped_sections": []}
    stats = RewriteStats()

    # 1) 取原始快照与字段映射（此时仍带内部 id）
    raw_snapshot = await repo.export_snapshot(
        project_id=project_id, ontology_id=ontology_id, prepare_legacy=False
    )
    raw_snapshot = prune_stale_composition_source_refs(raw_snapshot)
    raw_snapshot.pop("metadata", None)
    mapping_data = await repo.list_field_mappings(
        project_id=project_id, ontology_id=ontology_id, prepare_legacy=False
    )
    raw_mappings = list(mapping_data.get("mapping_definitions") or [])

    # 2) 识别旧版持久化合并中间表，先从快照/映射中移除其引用。
    #    画布计划会随 ontology.layout 进入包内，由导入侧恢复为逻辑血缘。
    raw_referenced_ids: set[int] = set()
    raw_referenced_ids.update(collect_datasource_ids(raw_snapshot))
    raw_referenced_ids.update(collect_datasource_ids(raw_mappings))
    referenced_datasources = await _load_datasources(
        db, project_id=int(project_id), datasource_ids=sorted(raw_referenced_ids),
    )
    all_schema_rows = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id.in_(sorted(raw_referenced_ids)))
            .order_by(TableSchema.data_source_id, TableSchema.table_name)
        )
    ).scalars().all() if raw_referenced_ids else []
    schema_export_rows = [_schema_export_dict(row) for row in all_schema_rows]
    available_raw_ids = {int(item.id) for item in referenced_datasources}
    missing_raw_ids = raw_referenced_ids - available_raw_ids
    kept_raw_mappings: list[dict[str, Any]] = []
    dropped_suppressed_mappings = 0
    for raw_mapping in raw_mappings:
        if not isinstance(raw_mapping, Mapping):
            continue
        mapping_source_ids = set(collect_datasource_ids(raw_mapping))
        missing_sources = mapping_source_ids & missing_raw_ids
        if _mapping_is_suppressed(raw_mapping) and missing_sources:
            dropped_suppressed_mappings += 1
            continue
        if missing_sources:
            raise ValueError(
                "字段映射仍引用已不存在的数据源，无法安全导出："
                + "、".join(str(item) for item in sorted(missing_sources))
            )
        kept_raw_mappings.append(dict(raw_mapping))
    if dropped_suppressed_mappings:
        report["warnings"].append(
            f"已忽略 {dropped_suppressed_mappings} 条指向已删除快照的失活映射"
        )
    legacy_ids = legacy_datasource_ids_from_assets(
        datasources=referenced_datasources, schemas=schema_export_rows, model=raw_snapshot,
    )
    legacy_tables = {
        str(item.get("table_name") or "").strip()
        for item in schema_export_rows
        if int(item.get("data_source_id") or 0) in legacy_ids and str(item.get("table_name") or "").strip()
    }
    export_snapshot = (
        clean_internal_model_sources(raw_snapshot, datasource_ids=legacy_ids, tables=legacy_tables)
        if legacy_ids else raw_snapshot
    )
    export_mappings = (
        filter_internal_mapping_definitions(kept_raw_mappings, datasource_ids=legacy_ids, tables=legacy_tables)
        if legacy_ids else kept_raw_mappings
    )
    manual_layout_rows = (
        await db.execute(
            select(OntologyGraphLayout).where(
                OntologyGraphLayout.project_id == int(project_id),
                OntologyGraphLayout.ontology_id == int(ontology_id),
                OntologyGraphLayout.view_key.startswith("manual-union-v1-"),
            ).order_by(OntologyGraphLayout.id)
        )
    ).scalars().all()
    manual_layouts = {
        str(row.view_key): {
            "node_positions": dict(row.node_positions or {}),
            "viewport": dict(row.viewport or {}),
        }
        for row in manual_layout_rows
    }
    schema_plan_records = plan_schema_records(
        datasources=[source for source in referenced_datasources if int(source.id) in legacy_ids],
        schemas=schema_export_rows,
        model=export_snapshot,
    )
    composition_plans = _portable_composition_plans(
        snapshot=export_snapshot,
        schema_records=schema_plan_records,
        manual_layouts=manual_layouts,
    )
    plan_datasource_ids = {
        source_id
        for plan in composition_plans.values()
        for source_id in plan_source_ids(plan)
    }
    available_ids = {int(item.id) for item in referenced_datasources if int(item.id) not in legacy_ids}
    additional_sources = await _load_datasources(
        db, project_id=project_id, datasource_ids=sorted(plan_datasource_ids - available_raw_ids),
    ) if plan_datasource_ids - available_raw_ids else []
    available_raw_ids.update(int(source.id) for source in additional_sources)
    available_ids.update(int(source.id) for source in additional_sources)
    missing_plan_sources = plan_datasource_ids - available_ids
    if missing_plan_sources:
        raise ValueError("部分合并规则引用了已不存在的数据源。请核对对应对象的来源后重试。")
    if legacy_ids:
        report["warnings"].append(
            f"已将 {len(legacy_ids)} 个旧版合并快照数据源转换为逻辑合并计划；"
            "目标项目不会创建持久化中间表"
        )
    referenced_ids: set[int] = set()
    referenced_ids.update(collect_datasource_ids(export_snapshot))
    referenced_ids.update(collect_datasource_ids(export_mappings))
    referenced_ids.update(plan_datasource_ids)
    referenced_ids.difference_update(legacy_ids)
    unknown_referenced_ids = referenced_ids - available_raw_ids
    if unknown_referenced_ids:
        raise ValueError(
            "本体快照仍引用已不存在的数据源，无法安全导出："
            + "、".join(str(item) for item in sorted(unknown_referenced_ids))
        )
    id_to_ref = build_datasource_ref_map(sorted(referenced_ids))

    # 3) 数据源定义 + 凭据 + 文件登记
    definitions, envelopes, file_entries = await _build_datasource_section(
        db,
        project_id=project_id,
        id_to_ref=id_to_ref,
        options=opts,
        stats=stats,
        report=report,
    )

    from services.ontology_package.api_resources import export_api_resources
    api_resources, binding_id_to_ref = await export_api_resources(
        db, project_id=project_id, id_to_ref=id_to_ref,
    )
    # 4) 改写内部 id → 稳定引用
    snapshot_out = rewrite_for_export(export_snapshot, id_to_ref=id_to_ref, binding_id_to_ref=binding_id_to_ref, stats=stats)
    mappings_out = rewrite_for_export(export_mappings, id_to_ref=id_to_ref, binding_id_to_ref=binding_id_to_ref, stats=stats)
    layout_section = _portable_layout_section(
        snapshot=export_snapshot,
        plans=composition_plans,
        manual_layouts=manual_layouts,
        id_to_ref=id_to_ref,
    )

    # 5) 组装分区
    sections: Dict[str, Any] = {}
    sections["ontology.meta"] = {
        "namespace": ontology.namespace,
        "version": ontology.version,
        "status": ontology.status,
        "confidence": ontology.confidence,
        "display_name": (ontology.model_json or {}).get("name") if isinstance(ontology.model_json, dict) else None,
        "description": (ontology.model_json or {}).get("description") if isinstance(ontology.model_json, dict) else None,
        "source_ontology_id": int(ontology.id),
    }
    model_section = {key: value for key, value in snapshot_out.items() if key not in {"layout", "metadata"}}
    sections["ontology.model"] = model_section
    if layout_section:
        sections["ontology.layout"] = layout_section
    else:
        report["skipped_sections"].append("ontology.layout")

    sections["mappings.field"] = {
        "mapping_definitions": [
            portable_mapping_definition(definition)
            for definition in mappings_out
            if isinstance(definition, Mapping)
        ],
        "mapping_meta": _json_safe(mapping_data.get("mapping_meta") or {}),
    }

    if opts.include_bundles:
        bundles = (
            await db.execute(
                select(OntologyMappingBundle)
                .where(
                    OntologyMappingBundle.project_id == int(project_id),
                    OntologyMappingBundle.ontology_id == int(ontology_id),
                )
                .order_by(OntologyMappingBundle.bundle_no, OntologyMappingBundle.id)
            )
        ).scalars().all()
        sections["mappings.bundles"] = [
            rewrite_for_export(
                {**_row_to_dict(row), "manifest": portable_bundle_manifest(row.manifest or {}),
                 "source_schema_refs": [], "content_hash": None, "status": "draft"},
                id_to_ref=id_to_ref, binding_id_to_ref=binding_id_to_ref, stats=stats,
            ) for row in bundles
        ]
        if bundles:
            report["warnings"].append("映射包按待重建草稿导出；源规则、验证结果和来源快照须在目标项目重新生成。")
    else:
        report["skipped_sections"].append("mappings.bundles")

    # 编译后的规则版本**不随包搬运**：它的 schema/data 指纹绑定源实例，导入后平台会按
    # 字段映射确定性重编译；搬过去反而会让目标项目误以为已有可执行规则（指纹却是旧的）。
    # 契约里仍保留该分区（未来版本可实现），导入侧遇到会如实报告「未导入」。
    report["skipped_sections"].append("mappings.rule_versions")

    sections["datasources.definitions"] = definitions
    sections["datasources.api_resources"] = api_resources

    if opts.include_schemas:
        schemas: List[Dict[str, Any]] = []
        if id_to_ref:
            rows = (
                await db.execute(
                    select(TableSchema)
                    .where(TableSchema.data_source_id.in_(list(id_to_ref.keys())))
                    .order_by(TableSchema.data_source_id, TableSchema.table_name)
                )
            ).scalars().all()
            schemas = [
                rewrite_for_export(_row_to_dict(row), id_to_ref=id_to_ref, binding_id_to_ref=binding_id_to_ref, stats=stats) for row in rows
            ]
        sections["datasources.schemas"] = schemas
    else:
        report["skipped_sections"].append("datasources.schemas")

    if opts.include_assets:
        assets: List[Dict[str, Any]] = []
        if id_to_ref:
            rows = (
                await db.execute(
                    select(PhysicalAsset)
                    .where(PhysicalAsset.data_source_id.in_(list(id_to_ref.keys())))
                    .order_by(PhysicalAsset.data_source_id, PhysicalAsset.asset_path)
                )
            ).scalars().all()
            for row in rows:
                payload = rewrite_for_export(_row_to_dict(row), id_to_ref=id_to_ref, binding_id_to_ref=binding_id_to_ref, stats=stats)
                # 资产是自引用树（parent_asset_id），必须带上源 id 才能在导入侧重建层级。
                payload["source_asset_id"] = int(row.id)
                assets.append(payload)
        sections["datasources.assets"] = assets
    else:
        report["skipped_sections"].append("datasources.assets")

    if opts.include_files:
        # 文件登记行随原件一起带走：否则目标项目里数据源的 file_id 会悬空，
        # 「项目资源/文件」列表看不到这些文件。
        ref_by_file_id = {
            str((definition.get("config") or {}).get("file_id") or "").strip(): str(
                definition.get("datasource_ref") or ""
            )
            for definition in definitions
        }
        file_ids = [item for item in ref_by_file_id if item]
        registry: List[Dict[str, Any]] = []
        if file_ids:
            registry_rows = (
                await db.execute(
                    select(FileRecord)
                    .where(
                        FileRecord.project_id == int(project_id),
                        FileRecord.file_id.in_(file_ids),
                    )
                    .order_by(FileRecord.id)
                )
            ).scalars().all()
            for row in registry_rows:
                payload = _row_to_dict(
                    row,
                    skip=("id", "uploader_id", "uploaded_at", "deleted_at", "version", "parent_file_id"),
                )
                payload["datasource_ref"] = ref_by_file_id.get(str(row.file_id), "")
                registry.append(_json_safe(payload))
        sections["datasources.files"] = {
            "files": [
                {key: value for key, value in entry.items() if key != "_resolved_path"}
                for entry in file_entries
            ],
            "registry": registry,
        }
    else:
        report["skipped_sections"].append("datasources.files")

    # 文件型数据源业务行：数据预览 / 源分析 / 映射样例试跑都直接读这些行。
    # 只带原件不带行时，导入后的项目"看得到表、看不到数据"（用户 2026-10-19 反馈）。
    file_rows_section = await _build_file_rows_section(
        db,
        project_id=int(project_id),
        definitions=definitions,
        include_rows=bool(getattr(opts, "include_rows", True)),
        report=report,
    )
    if file_rows_section:
        sections["datasources.rows"] = file_rows_section
    elif "datasources.rows" not in report["skipped_sections"]:
        report["skipped_sections"].append("datasources.rows")

    # 5b) 业务问题 / 问数语义：**可选分区**（用户 2026-09-29 追加要求：支持一起导出，但不是必选）
    # 它们引用的本体/映射/数据源都在同一个包里，所以放在数据源之后组装；
    # 分区内以语义名与业务键为主，只有自增 int 外键需要改名为 source_* 由导入侧重绑。
    if opts.include_business_questions:
        sections["business.questions"] = rewrite_for_export(
            await _build_business_questions_section(db, project_id=project_id),
            id_to_ref=id_to_ref,
            binding_id_to_ref=binding_id_to_ref,
            stats=stats,
        )
    else:
        report["skipped_sections"].append("business.questions")

    # 问题可回答性验证结果：发布检查第 5 步读它，缺了会把导入项目误判成"业务问题尚未验证"。
    if opts.include_business_questions:
        question_validations = await _build_question_validations_section(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
        )
        if question_validations:
            sections["business.question_validations"] = question_validations
        else:
            report["skipped_sections"].append("business.question_validations")
    else:
        report["skipped_sections"].append("business.question_validations")

    if opts.include_analytics_semantics:
        sections["analytics.semantics"] = rewrite_for_export(
            await _build_analytics_semantics_section(db, project_id=project_id),
            id_to_ref=id_to_ref,
            binding_id_to_ref=binding_id_to_ref,
            stats=stats,
        )
    else:
        report["skipped_sections"].append("analytics.semantics")

    # 6) 凭据分区汇总（放在 manifest 之外的一个独立分区，便于整体审计与重填提示）
    credentials_section = {
        "mode": mode,
        "datasources": {ref: envelope.to_dict(include_values=(mode == CREDENTIALS_PLAINTEXT))
                        for ref, envelope in envelopes.items()},
    }
    sections["datasources.credentials"] = credentials_section

    from services.ontology_package.readiness import source_readiness
    report['datasource_readiness'] = source_readiness(definitions,
        row_section=sections.get('datasources.rows'), files_section=sections.get('datasources.files'),
        api_resources=sections.get('datasources.api_resources'))
    # 7) 写 ZIP
    manifest_sections: List[SectionRecord] = []
    payloads: Dict[str, bytes] = {}
    for key, payload in sections.items():
        spec = SECTION_BY_KEY.get(key)
        path = spec.path if spec else f"extensions/{key.replace('.', '_')}.json"
        content = _json_bytes(payload)
        payloads[path] = content
        manifest_sections.append(
            SectionRecord(
                key=key,
                path=path,
                sha256=hashlib.sha256(content).hexdigest(),
                bytes=len(content),
                counts=_section_counts(payload),
                optional=not (spec.required if spec else False),
            )
        )

    manifest = build_manifest(
        source={
            "project_id": int(project_id),
            "project_name": project.name,
            "ontology_id": int(ontology_id),
            "ontology_namespace": ontology.namespace,
            "ontology_version": ontology.version,
            "ontology_status": ontology.status,
        },
        producer={
            "app": "DataGov",
            "exported_at": utc_now_iso(),
            "exported_by": exported_by or "",
        },
        options={
            "credentials_mode": mode,
            "include_files": bool(opts.include_files),
            "include_schemas": bool(opts.include_schemas),
            "include_rows": bool(getattr(opts, "include_rows", True)),
            "include_assets": bool(opts.include_assets),
            "include_bundles": bool(opts.include_bundles),
            "include_business_questions": bool(opts.include_business_questions),
            "include_analytics_semantics": bool(opts.include_analytics_semantics),
        },
        sections=manifest_sections,
        extra={"datasource_count": len(definitions), "datasource_refs": {str(k): v for k, v in id_to_ref.items()},
               "value_encoding": "typed-values/v1", "datasource_readiness": report['datasource_readiness']},
    )

    readme = _build_readme(manifest=manifest, options=opts, mode=mode, file_entries=file_entries)

    work_dir = Path(tempfile.mkdtemp(prefix="dg-ontology-pkg-"))
    zip_path = work_dir / f"{_safe_arc_name(ontology.namespace or 'ontology')}-{ontology_id}.zip"
    total_file_bytes = 0
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            # 原件先落 ZIP，任何丢失/变化都拒绝整个导出，避免清单虚报成功。
            if opts.include_files:
                for entry in file_entries:
                    write_verified_zip_file(archive, entry)
                    total_file_bytes += int(entry["bytes"])
            archive.writestr(MANIFEST_NAME, _json_bytes(manifest))
            archive.writestr(README_NAME, readme.encode("utf-8"))
            for path, content in payloads.items():
                archive.writestr(path, content)
        report["total_file_bytes"] = total_file_bytes
        report["rewrite"] = stats.to_dict()
        report["datasource_refs"] = {str(k): v for k, v in id_to_ref.items()}
        report["credentials_mode"] = mode
        report["needs_refill"] = sorted(
            {path for envelope in envelopes.values() for path in envelope.needs_refill}
        )

        package_name = f"{_safe_arc_name(ontology.namespace or 'ontology')}-{ontology_id}.dgpkg"
        if str(opts.package_password or ""):
            blob = encrypt_package(zip_path.read_bytes(), str(opts.package_password))
            final_path = work_dir / f"{package_name}.enc"
            final_path.write_bytes(blob)
            zip_path.unlink(missing_ok=True)
            return ExportResult(
                path=final_path,
                filename=f"{package_name}.enc",
                encrypted=True,
                bytes=final_path.stat().st_size,
                manifest=manifest,
                report=report,
            )
        final_path = work_dir / package_name
        shutil.move(str(zip_path), str(final_path))
        return ExportResult(
            path=final_path,
            filename=package_name,
            encrypted=False,
            bytes=final_path.stat().st_size,
            manifest=manifest,
            report=report,
        )
    except Exception:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise


def _section_counts(payload: Any) -> Dict[str, int]:
    """给分区算一个可读的条数摘要，便于人工核对包内容。"""
    if isinstance(payload, list):
        return {"items": len(payload)}
    if isinstance(payload, Mapping):
        counts: Dict[str, int] = {}
        for key, value in payload.items():
            if isinstance(value, list):
                counts[str(key)] = len(value)
            elif isinstance(value, Mapping):
                counts[str(key)] = len(value)
        return counts
    return {}


def _build_readme(
    *,
    manifest: Mapping[str, Any],
    options: ExportOptions,
    mode: str,
    file_entries: Sequence[Mapping[str, Any]],
) -> str:
    """面向人的说明。按仓库口径：只讲「这是什么、怎么用」，不暴露内部实现。"""
    source = manifest.get("source") or {}
    lines = [
        "# 本体迁移包",
        "",
        "## 这是什么",
        "",
        "本文件是数据治理平台导出的**本体迁移包**，用于在**内网与外网之间搬运本体**（迁移、拷贝、备份）。",
        "包里只有本体相关内容，**不含知识素材、问数语义、业务问题等治理资产**。",
        "",
        "## 包内有什么",
        "",
        "- **本体模型**：业务域、对象、属性、关系、动作与函数；",
        "- **字段映射**：源表字段到本体属性的映射关系；",
        "- **数据映射**：映射包与映射规则配置；",
        "- **数据源**：数据源的连接配置与表结构；文件型数据源（Excel/CSV 等）连**原件文件**与"
        "**已持久化业务行**一起打包（导入后数据预览/分析/样本验证可直接用）。",
        "- **可选治理资产**：业务问题（含可回答性验证结果）与问数语义（勾选时一并带走）。",
        "",
        "## 怎么用",
        "",
        "1. 在目标环境进入「导入本体迁移包」，选择本文件；",
        "2. 若提示需要口令，输入导出时设置的口令；",
        "3. 确认导入信息后执行，系统会**新建一个项目**并灌入本体、映射与数据源。",
        "",
        "> 导入是「新建项目」，不会覆盖目标环境已有的项目。",
        "",
        "## 本次导出信息",
        "",
        f"- 来源项目：{source.get('project_name') or '-'}",
        f"- 本体命名空间：{source.get('ontology_namespace') or '-'}（版本 {source.get('ontology_version') or '-'}）",
        f"- 导出时间：{(manifest.get('producer') or {}).get('exported_at') or '-'}",
        f"- 契约版本：{manifest.get('contract_version')}（格式 {manifest.get('format_version')}）",
        f"- 数据源数量：{manifest.get('datasource_count', 0)}",
        f"- 文件型数据源原件：{len(file_entries)} 个",
        "",
        "## 关于凭据",
        "",
    ]
    if mode == CREDENTIALS_PLAINTEXT:
        lines.extend(
            [
                "- 本包**包含数据源凭据（明文）**，已用口令加密；请像保管密码一样保管本文件。",
                "- 导入后可直接连通数据源；若目标环境网络不通，请按实际环境调整连接信息。",
            ]
        )
    else:
        lines.extend(
            [
                "- 本包**不包含数据源凭据**，导入后需要在数据源设置里补填密码/密钥。",
                "- 其余连接信息（地址、端口、库名、用户名等）已包含，补填后即可连通。",
            ]
        )
    lines.extend(
        [
            "",
            "## 兼容性",
            "",
            f"- 读取本包需要系统契约版本 ≥ {manifest.get('min_reader_version')}。",
            "- 包内分区可增可减：读方会忽略不认识的分区，不会因为「多了东西」而失败。",
            "",
        ]
    )
    return "\n".join(lines)


__all__ = [
    "DEFAULT_MAX_FILE_BYTES",
    "DEFAULT_MAX_TOTAL_FILE_BYTES",
    "ExportOptions",
    "ExportResult",
    "export_ontology_package",
]
