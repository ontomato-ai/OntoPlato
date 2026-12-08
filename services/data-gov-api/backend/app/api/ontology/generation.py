"""Ontology revision-bound synthetic data generation routes."""

from __future__ import annotations

import csv
from copy import deepcopy
import hashlib
import io
import json
import re
from typing import Any, Literal
from uuid import uuid4
import zipfile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, NotFoundException
from app.models import (
    OntologyGenerationRun,
    OntologyMappingBundle,
    OntologyModel,
    OntologyRevision,
    OntologyVersion,
    User,
)
from app.schemas_base import BaseResponse
from app.time_utils import utc_now
from services.ontology_generation_service import generate_preview
from services.ontology_revision_service import content_hash

from ._common import verify_project_access


router = APIRouter()


_PREVIEW_ROW_LIMIT = 100
_PLAN_SNAPSHOT_RESERVED_KEYS = {
    "generator_contract_version",
    "generation_plan",
    "plan_hash",
    "preview",
    "writeback",
    "writeback_preview",
}


class GenerationRunCreate(BaseModel):
    ontology_revision_id: int = Field(..., gt=0)
    ontology_release_id: int | None = Field(default=None, gt=0)
    mapping_bundle_id: int | None = Field(default=None, gt=0)
    # 生成计划：主对象（roots）+ 关系延伸（fanout）+ 生成范围（scope）+ 属性级策略。
    plan: dict[str, Any] = Field(default_factory=dict)
    # 兼容「每对象行数」写法：等价于把这些对象全部作为规模锚点，并据此限定生成范围。
    # 前端尚未迁移时用它即可，语义与 plan 完全一致（不引入第二套生成逻辑）。
    mode: str | None = None
    seed: int | None = None
    requested_counts: dict[str, int] = Field(default_factory=dict)
    plan_snapshot: dict[str, Any] = Field(default_factory=dict)


def _normalized_generation_plan(request: "GenerationRunCreate") -> dict[str, Any]:
    """把请求归一化成统一的生成计划（roots + fanout + scope）。"""
    plan = dict(request.plan or {})
    counts = {
        str(key): int(value)
        for key, value in (request.requested_counts or {}).items()
        if str(key) != "default"
    }
    if counts:
        if not plan.get("roots"):
            plan["roots"] = [
                {"entity_key": key, "count": value} for key, value in counts.items()
            ]
        plan.setdefault("scope", {"entity_keys": sorted(counts)})
    if request.mode:
        plan.setdefault("mode", request.mode)
    if request.seed is not None:
        plan.setdefault("seed", request.seed)
    snapshot = request.plan_snapshot if isinstance(request.plan_snapshot, dict) else {}
    for key, value in snapshot.items():
        plan.setdefault(key, value)
    return plan


async def _revision_scope(db: AsyncSession, project_id: int, ontology_id: int, revision_id: int) -> OntologyRevision:
    revision = await db.scalar(
        select(OntologyRevision).where(
            OntologyRevision.id == revision_id,
            OntologyRevision.project_id == project_id,
            OntologyRevision.ontology_id == ontology_id,
        )
    )
    if revision is None:
        raise NotFoundException("OntologyRevision", revision_id)
    return revision


async def _release_scope(db: AsyncSession, project_id: int, ontology_id: int, release_id: int | None) -> OntologyVersion | None:
    if release_id is None:
        return None
    release = await db.scalar(
        select(OntologyVersion)
        .join(OntologyModel, OntologyModel.id == OntologyVersion.ontology_id)
        .where(
            OntologyVersion.id == release_id,
            OntologyVersion.ontology_id == ontology_id,
            OntologyModel.project_id == project_id,
        )
    )
    if release is None:
        raise NotFoundException("OntologyVersion", release_id)
    return release


async def _mapping_bundle_scope(
    db: AsyncSession,
    project_id: int,
    ontology_id: int,
    mapping_bundle_id: int | None,
) -> OntologyMappingBundle | None:
    if mapping_bundle_id is None:
        return None
    bundle = await db.scalar(
        select(OntologyMappingBundle).where(
            OntologyMappingBundle.id == mapping_bundle_id,
            OntologyMappingBundle.project_id == project_id,
            OntologyMappingBundle.ontology_id == ontology_id,
        )
    )
    if bundle is None:
        raise NotFoundException("OntologyMappingBundle", mapping_bundle_id)
    return bundle


async def _generation_run_scope(
    db: AsyncSession,
    project_id: int,
    ontology_id: int,
    run_id: str,
    *,
    for_update: bool = False,
) -> OntologyGenerationRun:
    statement = select(OntologyGenerationRun).where(
        OntologyGenerationRun.run_id == run_id,
        OntologyGenerationRun.project_id == project_id,
        OntologyGenerationRun.ontology_id == ontology_id,
    )
    if for_update:
        statement = statement.with_for_update()
    run = await db.scalar(statement)
    if run is None:
        raise NotFoundException("OntologyGenerationRun", run_id)
    return run


def _plan_snapshot_without_preview(plan_snapshot: dict[str, Any] | None) -> dict[str, Any]:
    return {
        str(key): value
        for key, value in (plan_snapshot or {}).items()
        if key not in _PLAN_SNAPSHOT_RESERVED_KEYS
    }


def _hash_payload(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        jsonable_encoder(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _limited_preview(preview: dict[str, Any] | None, *, row_limit: int = _PREVIEW_ROW_LIMIT) -> dict[str, Any]:
    result = deepcopy(preview or {})
    tables = []
    for raw_table in result.get("tables") or []:
        if not isinstance(raw_table, dict):
            continue
        table = dict(raw_table)
        rows = list(raw_table.get("rows") or [])
        table["rows"] = rows[:row_limit]
        table["total_row_count"] = len(rows)
        table["preview_truncated"] = len(rows) > row_limit
        tables.append(table)
    result["tables"] = tables
    result["preview_row_limit"] = row_limit
    return result


def _run_payload(run: OntologyGenerationRun) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "project_id": run.project_id,
        "ontology_id": run.ontology_id,
        "ontology_revision_id": run.ontology_revision_id,
        "ontology_release_id": run.ontology_release_id,
        "mapping_bundle_id": run.mapping_bundle_id,
        "ontology_snapshot_hash": run.ontology_snapshot_hash,
        "mode": run.mode,
        "seed": run.seed,
        "requested_counts": run.requested_counts or {},
        "plan_snapshot": _plan_snapshot_without_preview(run.plan_snapshot),
        "status": run.status,
        "output_datasource_id": run.output_datasource_id,
        "validation_summary": run.validation_summary or {},
        "error_details": run.error_details or {},
        "created_at": run.created_at,
        "completed_at": run.completed_at,
    }


def _run_response_payload(run: OntologyGenerationRun) -> dict[str, Any]:
    return {
        **_run_payload(run),
        "preview": _limited_preview((run.plan_snapshot or {}).get("preview")),
    }


def _download_metadata(run: OntologyGenerationRun, preview: dict[str, Any]) -> dict[str, Any]:
    plan_snapshot = _plan_snapshot_without_preview(run.plan_snapshot)
    return {
        "run_id": run.run_id,
        "project_id": run.project_id,
        "ontology_id": run.ontology_id,
        "ontology_revision_id": run.ontology_revision_id,
        "ontology_release_id": run.ontology_release_id,
        "mapping_bundle_id": run.mapping_bundle_id,
        "ontology_snapshot_hash": run.ontology_snapshot_hash,
        "generator_contract_version": preview.get("generator_contract_version")
        or plan_snapshot.get("generator_contract_version"),
        "plan_hash": plan_snapshot.get("plan_hash"),
        "generation_plan": plan_snapshot.get("generation_plan") or {},
        "mode": run.mode,
        "seed": run.seed,
        "requested_counts": run.requested_counts or {},
        "status": run.status,
        "validation_summary": run.validation_summary or {},
        "created_at": run.created_at,
        "completed_at": run.completed_at,
    }


def _saved_preview(run: OntologyGenerationRun) -> dict[str, Any]:
    preview = (run.plan_snapshot or {}).get("preview")
    if not isinstance(preview, dict) or not isinstance(preview.get("tables"), list):
        raise BadRequestException("生成任务缺少已保存的预览结果")
    return preview


def _safe_filename_component(value: Any, fallback: str) -> str:
    text = str(value or "").replace("/", "_").replace("\\", "_").strip()
    text = re.sub(r"\s+", "_", text)
    text = re.sub(r"[^\w.-]", "_", text, flags=re.UNICODE).strip("._")
    return (text or fallback)[:100]


def _ordered_csv_headers(table: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    headers: list[str] = []
    seen: set[str] = set()
    for column in table.get("columns") or []:
        if not isinstance(column, dict):
            continue
        name = str(column.get("name") or column.get("field_name") or "").strip()
        if name and name not in seen:
            headers.append(name)
            seen.add(name)
    for row in rows:
        for key in row:
            name = str(key)
            if name not in seen:
                headers.append(name)
                seen.add(name)
    return headers


def _csv_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(jsonable_encoder(value), ensure_ascii=False, separators=(",", ":"))
    return value


def _build_json_download(run: OntologyGenerationRun, preview: dict[str, Any]) -> bytes:
    payload = {
        "metadata": _download_metadata(run, preview),
        "validation": preview.get("validation") or {},
        "tables": preview.get("tables") or [],
    }
    return json.dumps(
        jsonable_encoder(payload),
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")


def _build_csv_zip_download(run: OntologyGenerationRun, preview: dict[str, Any]) -> bytes:
    output = io.BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        metadata = {
            "metadata": _download_metadata(run, preview),
            "validation": preview.get("validation") or {},
            "tables": [
                {
                    "table_name": table.get("table_name") or table.get("name"),
                    "row_count": len(table.get("rows") or []),
                    "columns": table.get("columns") or [],
                }
                for table in preview.get("tables") or []
                if isinstance(table, dict)
            ],
        }
        archive.writestr(
            "metadata.json",
            json.dumps(jsonable_encoder(metadata), ensure_ascii=False, indent=2).encode("utf-8"),
        )
        for index, table in enumerate(preview.get("tables") or [], start=1):
            if not isinstance(table, dict):
                continue
            rows = [dict(row) for row in table.get("rows") or [] if isinstance(row, dict)]
            base_name = _safe_filename_component(
                table.get("table_name") or table.get("name"),
                f"table_{index}",
            )
            file_name = f"{base_name}.csv"
            suffix = 2
            while file_name.casefold() in used_names:
                file_name = f"{base_name}_{suffix}.csv"
                suffix += 1
            used_names.add(file_name.casefold())
            text_buffer = io.StringIO(newline="")
            headers = _ordered_csv_headers(table, rows)
            writer = csv.DictWriter(text_buffer, fieldnames=headers, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({key: _csv_cell(row.get(key)) for key in headers})
            archive.writestr(file_name, b"\xef\xbb\xbf" + text_buffer.getvalue().encode("utf-8"))
    return output.getvalue()


@router.get("/{ontology_id}/generation-context")
async def get_generation_context(
    project_id: int,
    ontology_id: int,
    ontology_revision_id: int,
    scope_entity_keys: str = "",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """只读地给出「这一步能怎么生成」：主对象候选、延伸关系、规模预估。

    这是对话框的唯一事实来源；页面不自己推断主对象，避免页面和 Harness
    各算一套、结果对不上。
    """
    await verify_project_access(project_id, current_user, db)
    revision = await _revision_scope(db, project_id, ontology_id, ontology_revision_id)
    from services.ontology_generation_service import (
        recommend_root_candidates,
        summarize_semantic_coverage,
    )

    scope = [item.strip() for item in str(scope_entity_keys or "").split(",") if item.strip()]
    # 只回主对象候选与可调关系；对象与属性的展示清单由页面从本体修订快照读取，
    # 避免这里再算一份结构、两边口径漂移。
    return BaseResponse.ok(
        message="样例数据生成上下文已查询",
        data={
            "ontology_id": ontology_id,
            "ontology_revision_id": revision.id,
            "content_hash": revision.content_hash,
            "root_candidates": recommend_root_candidates(
                revision.snapshot or {}, scope_entity_keys=scope or None
            ),
            # 取值语义覆盖：页面据此提示「哪些属性只有通用值、要不要走语义增强」。
            "semantic_coverage": summarize_semantic_coverage(
                revision.snapshot or {}, scope_entity_keys=scope or None
            ),
        },
    )


class GenerationPlanEstimateRequest(BaseModel):
    ontology_revision_id: int
    plan: dict[str, Any] = Field(default_factory=dict)


@router.post("/{ontology_id}/generation-plan/estimate")
async def estimate_generation_plan(
    project_id: int,
    ontology_id: int,
    request: GenerationPlanEstimateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按当前设置预估规模；不写任何数据，也不创建生成任务。

    与真正生成调用同一个估算器，页面不需要、也不允许另算一套。
    """
    await verify_project_access(project_id, current_user, db)
    revision = await _revision_scope(db, project_id, ontology_id, request.ontology_revision_id)
    from services.ontology_generation_service import estimate_generation

    try:
        # 直接交给估算器（它内部会归一化一次）；重复归一化会把 roots 的
        # 列表形态变成映射形态，反而通不过校验。
        estimate = estimate_generation(revision.snapshot or {}, request.plan)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(
        message="规模预估已完成",
        data={
            "total_estimate": estimate["total_estimate"],
            "expected_counts": estimate["expected_counts"],
            "layers": estimate["layers"],
        },
    )


@router.post("/{ontology_id}/generation-runs", dependencies=[Depends(require_permission("ontology.model.edit"))])
async def create_generation_run(
    project_id: int,
    ontology_id: int,
    request: GenerationRunCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    revision = await _revision_scope(db, project_id, ontology_id, request.ontology_revision_id)
    release = await _release_scope(db, project_id, ontology_id, request.ontology_release_id)
    if release is not None and release.semantic_revision_id != revision.id:
        raise BadRequestException("ontology_release_id 与 ontology_revision_id 不一致")
    if request.mapping_bundle_id is not None and release is not None and release.mapping_bundle_id != request.mapping_bundle_id:
        raise BadRequestException("mapping_bundle_id 与 ontology_release_id 绑定的映射包不一致")
    mapping_bundle_id = request.mapping_bundle_id or (release.mapping_bundle_id if release is not None else None)
    mapping_bundle = await _mapping_bundle_scope(db, project_id, ontology_id, mapping_bundle_id)
    if mapping_bundle is not None and mapping_bundle.semantic_revision_id != revision.id:
        raise BadRequestException("mapping_bundle_id 与 ontology_revision_id 不一致")
    plan = _normalized_generation_plan(request)
    try:
        preview = generate_preview(revision.snapshot or {}, plan=plan)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    # 关系数据集（2026-09-17 用户拍板 A）：连接表驱动的两跳关系按连接表真实行产出边，
    # 连接表不需要建成对象；无可用行时如实标注（不影响发布），不是错误。
    try:
        from services.ontology_generation_service import _classes, _entity_key
        from services.relationship_edge_dataset import build_relationship_edge_datasets

        snapshot_payload = revision.snapshot or {}
        preview["relations"] = await build_relationship_edge_datasets(
            db,
            project_id=project_id,
            namespace=str(snapshot_payload.get("namespace") or ""),
            snapshot=snapshot_payload,
            entities={_entity_key(entity): entity for entity in _classes(snapshot_payload)},
        )
    except Exception:
        preview["relations"] = []
    snapshot_hash = content_hash(revision.snapshot or {})
    user_plan_snapshot = {
        str(key): value
        for key, value in plan.items()
        if key not in _PLAN_SNAPSHOT_RESERVED_KEYS
    }
    generation_plan = {
        "ontology_revision_id": revision.id,
        "ontology_snapshot_hash": snapshot_hash,
        "ontology_release_id": request.ontology_release_id,
        "mapping_bundle_id": mapping_bundle_id,
        "mode": preview.get("mode"),
        "seed": preview.get("seed"),
        "roots": preview.get("roots") or {},
        "expected_counts": preview.get("expected_counts") or {},
        "parameters": user_plan_snapshot,
    }
    generator_contract_version = preview.get("generator_contract_version")
    saved_plan_snapshot = {
        **user_plan_snapshot,
        "generator_contract_version": generator_contract_version,
        "generation_plan": generation_plan,
        "plan_hash": _hash_payload({
            "generator_contract_version": generator_contract_version,
            **generation_plan,
        }),
        "preview": preview,
    }
    run = OntologyGenerationRun(
        run_id=f"ogr_{uuid4().hex}",
        project_id=project_id,
        ontology_id=ontology_id,
        ontology_revision_id=revision.id,
        ontology_release_id=request.ontology_release_id,
        mapping_bundle_id=mapping_bundle_id,
        ontology_snapshot_hash=snapshot_hash,
        mode=str(preview.get("mode") or "business_sample"),
        seed=int(preview.get("seed") or 0),
        requested_counts=preview.get("expected_counts") or {},
        plan_snapshot=saved_plan_snapshot,
        status="preview",
        validation_summary=preview.get("validation") or {},
        created_by=current_user.id,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return BaseResponse.ok(message="样例数据预览已生成", data=_run_response_payload(run))


@router.get("/{ontology_id}/generation-runs/{run_id}")
async def get_generation_run(
    project_id: int,
    ontology_id: int,
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    run = await _generation_run_scope(db, project_id, ontology_id, run_id)
    return BaseResponse.ok(message="样例数据生成任务已查询", data=_run_response_payload(run))


@router.get("/{ontology_id}/generation-runs/{run_id}/download")
async def download_generation_run(
    project_id: int,
    ontology_id: int,
    run_id: str,
    format: Literal["json", "csv"] = "json",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    run = await _generation_run_scope(db, project_id, ontology_id, run_id)
    preview = _saved_preview(run)
    base_name = f"ontology-synthetic-{_safe_filename_component(run.run_id, 'generation-run')}"
    if format == "json":
        return Response(
            content=_build_json_download(run, preview),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{base_name}.json"'},
        )
    return Response(
        content=_build_csv_zip_download(run, preview),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{base_name}.zip"'},
    )
