"""Publish Harness workspace deliverables through the governed artifact protocol."""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import re
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models import ArtifactBundle, ArtifactItem
from app.time_utils import local_now
from services.ai_runtime.workspace_paths import resolve_workspace_root
from services.object_storage import object_storage_service


ARTIFACT_PROTOCOL = "governed_artifact_v1"
DELIVERABLES_ROOT = "/artifacts/deliverables"
WORKSPACE_DELIVERABLE_BUNDLE_TYPE = "workspace_deliverable"
# 结构归一化导入的工作簿（用户 2026-09-30 拍板）：它是 AI 工作台上传文件经平台归一化后的
# 产物，必须登记进资料库并允许用户下载；命名要让用户一眼看出「来自哪个原始文件、落到哪个数据源」。
NORMALIZED_WORKBOOK_BUNDLE_TYPE = "normalized_workbook"
NORMALIZED_WORKBOOK_OBJECT_CATEGORY = "ai-runtime/normalized-workbooks"
MAX_WORKSPACE_ARTIFACT_BYTES = 100 * 1024 * 1024

_ARTIFACT_TYPE_BY_SUFFIX = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".json": "json",
    ".csv": "csv",
    ".tsv": "tsv",
    ".sql": "sql",
    ".txt": "text",
    ".html": "html",
    ".htm": "html",
    ".xlsx": "xlsx",
    ".xls": "xls",
    ".pdf": "pdf",
    ".docx": "docx",
    ".pptx": "pptx",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".svg": "svg",
}

# ``mimetypes.guess_type`` 依赖宿主环境的 mime.types；Python 3.11 的
# ``mimetypes.types_map`` 没有 ``.xlsx``，在精简容器里会返回 ``(None, None)``，
# 导致产物被存成 ``application/octet-stream``。这里对常见交付格式显式兜底。
_EXPLICIT_MIME_BY_SUFFIX = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pdf": "application/pdf",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".sql": "application/sql",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def _guess_content_type(file_name: str) -> str:
    suffix = Path(file_name).suffix.lower()
    explicit = _EXPLICIT_MIME_BY_SUFFIX.get(suffix)
    if explicit:
        return explicit
    return mimetypes.guess_type(file_name)[0] or "application/octet-stream"


def _normalize_deliverable_path(file_path: str) -> str:
    normalized = str(file_path or "").strip().replace("\\", "/").lstrip("/")
    if "\x00" in normalized:
        raise ValueError("交付物路径包含非法字符")
    if not normalized.startswith("artifacts/deliverables/"):
        raise ValueError("只能发布 artifacts/deliverables 目录中的文件")
    relative = normalized[len("artifacts/deliverables/") :]
    path = PurePosixPath(relative)
    if not relative or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("只能发布 artifacts/deliverables 目录中的文件")
    return f"artifacts/deliverables/{path.as_posix()}"


def _workspace_root(
    project_id: int, supplied_root: Any = None, conversation_id: str = ""
) -> Path:
    """解析产物所在的**会话私有**工作区（用户 2026-09-25：文件分项目 + 分会话）。

    没有 conversation_id 时退回项目共享根（非 AI 场景的历史产物），
    带会话时必须与会话根一致——旧会话的根不允许被新会话复用。
    """

    return resolve_workspace_root(
        project_id,
        str(conversation_id or "").strip() or None,
        supplied_root=supplied_root,
    )


def _artifact_type(value: Any, file_name: str) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        raw = _ARTIFACT_TYPE_BY_SUFFIX.get(Path(file_name).suffix.lower(), "workspace_file")
    raw = re.sub(r"[^a-z0-9_-]+", "_", raw).strip("_-")
    return (raw or "workspace_file")[:50]


def _display_text(value: Any, fallback: str, max_length: int) -> str:
    text = str(value or "").strip()
    return (text or fallback)[:max_length]


def _logical_run_id(
    project_id: int, workspace_path: str, artifact_type: str, conversation_id: str = ""
) -> str:
    # 会话进身份键（用户 2026-09-25）：两个会话写同名文件不再互相去重/覆盖版本。
    identity = (
        f"{int(project_id)}|{str(conversation_id or '').strip()}|{workspace_path}|{artifact_type}"
    ).encode("utf-8")
    return f"workspace-deliverable-{hashlib.sha256(identity).hexdigest()[:40]}"


def _artifact_urls(item_id: int) -> tuple[str, str]:
    prefix = str(settings.API_V1_PREFIX or "/api/v1").rstrip("/")
    return (
        f"{prefix}/ai/conversations/artifacts/{item_id}/preview?resolution=exact&render=true",
        f"{prefix}/ai/conversations/artifacts/{item_id}/download?resolution=exact",
    )


def build_normalized_workbook_names(
    *,
    source_file_name: str = "",
    datasource_name: str = "",
    normalized_file_name: str = "",
    now: Any = None,
) -> dict[str, str]:
    """归一化工作簿产物的用户可见命名（纯函数，便于单测）。

    - ``file_name``：下载到本地的名字 = ``<原始文件基名>_归一化_<YYYYMMDD-HHMMSS><扩展名>``；
    - ``title``：资料库展示名 = ``归一化工作簿 · <原始文件名> → <数据源名> · <时间戳>``；
    原始文件名缺失时退化为归一化文件名，保证任何情况下都能下载且能看出这是归一化版本。

    时间戳精确到**秒**：每次导入都新开产物（用户拍板），若只到分钟，同一分钟内连续两次导入会在
    资料库里出现两条同名条目，用户无法区分（2026-09-30 真机验证发现）。
    """
    stamp = (now or local_now()).strftime("%Y%m%d-%H%M%S")
    normalized = str(normalized_file_name or "").strip() or "归一化工作簿.xlsx"
    normalized_path = PurePosixPath(normalized.replace("\\", "/"))
    normalized_base = normalized_path.name or "归一化工作簿.xlsx"
    suffix = PurePosixPath(normalized_base).suffix or ".xlsx"
    source = str(source_file_name or "").strip()
    source_base = PurePosixPath(source.replace("\\", "/")).name if source else ""
    source_stem = PurePosixPath(source_base).stem if source_base else PurePosixPath(normalized_base).stem
    if not source_stem:
        source_stem = "未命名来源"
    file_name = f"{source_stem}_归一化_{stamp}{suffix}"
    target_label = str(datasource_name or "").strip() or "未命名数据源"
    source_label = source_base or normalized_base
    title = _display_text(
        f"归一化工作簿 · {source_label} → {target_label} · {stamp}", file_name, 240
    )
    return {
        "file_name": _display_text(file_name, normalized_base, 200),
        "title": title,
        "source_label": source_label,
        "target_label": target_label,
        "timestamp": stamp,
    }


def build_normalized_workbook_summary(
    *,
    source_file_name: str = "",
    datasource_name: str = "",
    source_sheets: Any = None,
    target_sheets: Any = None,
    normalization_rule: str = "",
    job_id: str = "",
    job_status: str = "",
) -> str:
    """归一化产物摘要：交代来源、去向与无损校验账（纯函数）。"""
    parts = [
        f"由上传文件「{str(source_file_name or '').strip() or '未记录来源'}」归一化而来，"
        f"按模板声明导入数据源「{str(datasource_name or '').strip() or '未命名数据源'}」。"
    ]
    source_count = len(source_sheets) if isinstance(source_sheets, (list, tuple)) else source_sheets
    target_count = len(target_sheets) if isinstance(target_sheets, (list, tuple)) else target_sheets
    if source_count or target_count:
        parts.append(f"无损校验：源 {source_count or '?'} 个 Sheet → 目标 {target_count or '?'} 个 Sheet。")
    if normalization_rule:
        parts.append(f"校验规则：{normalization_rule}。")
    if job_id:
        parts.append(f"接入作业：{job_id}{f'（{job_status}）' if job_status else ''}。")
    return _display_text(" ".join(parts), "归一化工作簿产物。", 2000)


async def register_normalized_workbook_artifact(
    db: AsyncSession,
    *,
    project_id: int,
    file_path: str,
    source_file_name: str = "",
    datasource_id: int | None = None,
    datasource_name: str = "",
    source_object_key: str = "",
    normalization_rule: str = "",
    source_sheets: Any = None,
    target_sheets: Any = None,
    job_id: str = "",
    job_status: str = "",
    user_id: int | None = None,
    conversation_id: str = "",
    source_message_id: str = "",
    content: bytes | None = None,
) -> dict[str, Any]:
    """把归一化工作簿登记为资料库产物（每次导入都新开一个产物，带时间戳区分）。

    与 ``publish_workspace_artifact`` 的差别：
    - 不要求文件在 ``artifacts/deliverables/``（归一化工作簿在会话工作区 outputs/ 或项目存储）；
    - **不做同名去重/版本合并**——用户 2026-09-30 拍板「每次导入都新开一个产物，用时间戳区分」，
      便于在资料库里对比不同次归一化的结果；
    - bundle_type 固定为 ``normalized_workbook``，metadata 里写清来源/目标/校验账，供资料库展示与溯源。
    """
    pid = int(project_id)
    if pid <= 0:
        raise ValueError("项目 ID 无效")
    raw = content
    if raw is None:
        from pathlib import Path as _Path

        candidate = _Path(str(file_path))
        if not candidate.is_file():
            raise ValueError(f"归一化工作簿不存在: {file_path}")
        size = candidate.stat().st_size
        if size > MAX_WORKSPACE_ARTIFACT_BYTES:
            raise ValueError(
                f"归一化工作簿超过大小限制（最多 {MAX_WORKSPACE_ARTIFACT_BYTES // (1024 * 1024)} MB）"
            )
        raw = await asyncio.to_thread(candidate.read_bytes)
    if not raw:
        raise ValueError("归一化工作簿内容为空，跳过产物登记")

    now = local_now()
    naming = build_normalized_workbook_names(
        source_file_name=source_file_name,
        datasource_name=datasource_name,
        normalized_file_name=str(file_path),
        now=now,
    )
    display_summary = build_normalized_workbook_summary(
        source_file_name=source_file_name,
        datasource_name=datasource_name,
        source_sheets=source_sheets,
        target_sheets=target_sheets,
        normalization_rule=normalization_rule,
        job_id=job_id,
        job_status=job_status,
    )
    bundle_id = f"artgrp_{uuid.uuid4().hex[:16]}"
    content_hash = hashlib.sha256(raw).hexdigest()
    content_type = _guess_content_type(naming["file_name"])
    uploaded = await object_storage_service.upload_bytes(
        content=raw,
        project_id=pid,
        category=f"{NORMALIZED_WORKBOOK_OBJECT_CATEGORY}/{bundle_id}",
        filename=naming["file_name"],
        content_type=content_type,
    )
    metadata = {
        "artifact_protocol": ARTIFACT_PROTOCOL,
        "artifact_kind": "normalized_workbook",
        "delivery_root": DELIVERABLES_ROOT,
        "workspace_path": f"/{str(file_path).replace(chr(92), '/').lstrip('/')}",
        "file_name": naming["file_name"],
        "title": naming["title"],
        "summary": display_summary,
        "content_hash": content_hash,
        "conversation_id": str(conversation_id or "").strip() or None,
        "source_message_id": str(source_message_id or "").strip() or None,
        "source_file_name": str(source_file_name or "").strip() or None,
        "source_object_key": str(source_object_key or "").strip() or None,
        "datasource_id": int(datasource_id) if datasource_id else None,
        "datasource_name": str(datasource_name or "").strip() or None,
        "normalization_rule": str(normalization_rule or "").strip() or None,
        "registered_at": now.isoformat(),
    }
    bundle = ArtifactBundle(
        bundle_id=bundle_id,
        project_id=pid,
        data_source_id=int(datasource_id) if datasource_id else None,
        # analysis_run_id 非空约束：每次导入自成一个"运行"（不做跨次合并，用户拍板每次新开产物）
        analysis_run_id=f"normalized-workbook-{bundle_id}",
        bundle_type=NORMALIZED_WORKBOOK_BUNDLE_TYPE,
        schema_version="v1",
        status="completed",
        review_required=False,
        risk_level="low",
        summary={**metadata, "artifact_group_id": bundle_id, "revision": 1},
        revision=1,
        created_by=user_id,
        updated_by=user_id,
        conversation_id=str(conversation_id or "").strip() or None,
        source_message_id=str(source_message_id or "").strip() or None,
        created_at=now,
        updated_at=now,
    )
    db.add(bundle)
    await db.flush()
    item = ArtifactItem(
        bundle_id=bundle.id,
        artifact_type="xlsx" if naming["file_name"].lower().endswith("xlsx") else "file",
        artifact_version="v1",
        storage_uri=uploaded["url"],
        content_hash=content_hash,
        content_size=len(raw),
        mime_type=content_type,
        inline_summary={**metadata, "artifact_group_id": bundle_id},
        is_latest=True,
        created_at=now,
    )
    db.add(item)
    await db.flush()
    preview_url, download_url = _artifact_urls(int(item.id))
    return {
        "artifact_id": str(item.id),
        "artifact_group_id": bundle_id,
        "artifact_type": item.artifact_type,
        "title": naming["title"],
        "summary": display_summary,
        "file_name": naming["file_name"],
        "content_size": len(raw),
        "content_hash": content_hash,
        "bundle_type": NORMALIZED_WORKBOOK_BUNDLE_TYPE,
        "revision": 1,
        "project_id": pid,
        "datasource_id": int(datasource_id) if datasource_id else None,
        "source_file_name": str(source_file_name or "").strip() or None,
        "preview_url": preview_url,
        "download_url": download_url,
    }



def _artifact_ref(item: ArtifactItem, bundle: ArtifactBundle) -> dict[str, Any]:
    inline = item.inline_summary if isinstance(item.inline_summary, dict) else {}
    file_name = str(inline.get("file_name") or f"artifact-{item.id}")
    preview_url, download_url = _artifact_urls(int(item.id))
    return {
        "artifact_id": str(item.id),
        "artifact_group_id": str(bundle.bundle_id),
        "artifact_type": item.artifact_type,
        "title": inline.get("title") or file_name,
        "summary": inline.get("summary") or "",
        "group_title": inline.get("group_title") or inline.get("title") or file_name,
        "group_summary": inline.get("group_summary") or inline.get("summary") or "",
        "file_name": file_name,
        "mime_type": item.mime_type or "application/octet-stream",
        "content_size": item.content_size,
        "content_hash": item.content_hash,
        "workspace_path": inline.get("workspace_path") or f"{DELIVERABLES_ROOT}/{file_name}",
        "delivery_root": DELIVERABLES_ROOT,
        "artifact_protocol": inline.get("artifact_protocol") or ARTIFACT_PROTOCOL,
        "revision": int(bundle.revision or 1),
        "project_id": int(bundle.project_id),
        "preview_url": preview_url,
        "download_url": download_url,
    }


async def publish_workspace_artifact(
    db: AsyncSession,
    *,
    project_id: int,
    file_path: str,
    title: str = "",
    summary: str = "",
    artifact_type: str = "",
    user_id: int | None = None,
    conversation_id: str = "",
    source_message_id: str = "",
    idempotency_key: str = "",
    workspace_root: Any = None,
) -> dict[str, Any]:
    """Publish one existing deliverable file and return a governed artifact ref."""

    pid = int(project_id)
    if pid <= 0:
        raise ValueError("项目 ID 无效")
    normalized_path = _normalize_deliverable_path(file_path)
    scoped_conversation_id = str(conversation_id or "").strip()
    root = _workspace_root(pid, workspace_root, scoped_conversation_id)
    raw_target = root / normalized_path
    if raw_target.is_symlink():
        raise ValueError("交付物路径不允许使用符号链接")
    target = raw_target.resolve()
    deliverables_dir = (root / "artifacts" / "deliverables").resolve()
    try:
        target.relative_to(deliverables_dir)
    except ValueError as exc:
        raise ValueError("只能发布 artifacts/deliverables 目录中的文件") from exc
    if target.is_symlink() or not target.is_file():
        raise ValueError(f"交付物文件不存在: /{normalized_path}")

    file_size = target.stat().st_size
    if file_size > MAX_WORKSPACE_ARTIFACT_BYTES:
        raise ValueError(
            f"交付物超过大小限制（最多 {MAX_WORKSPACE_ARTIFACT_BYTES // (1024 * 1024)} MB）"
        )
    content = await asyncio.to_thread(target.read_bytes)
    content_hash = hashlib.sha256(content).hexdigest()
    file_name = target.name
    resolved_type = _artifact_type(artifact_type, file_name)
    logical_run_id = _logical_run_id(pid, normalized_path, resolved_type, scoped_conversation_id)
    display_title = _display_text(title, file_name, 240)
    display_summary = _display_text(summary, "Harness 生成的项目交付物。", 2000)
    requested_idempotency_key = str(idempotency_key or "").strip()[:200]
    content_type = _guess_content_type(file_name)
    now = local_now()

    previous_bundles = (
        await db.execute(
            select(ArtifactBundle)
            .options(selectinload(ArtifactBundle.items))
            .where(
                ArtifactBundle.project_id == pid,
                ArtifactBundle.bundle_type == WORKSPACE_DELIVERABLE_BUNDLE_TYPE,
                ArtifactBundle.analysis_run_id == logical_run_id,
                ArtifactBundle.status == "completed",
            )
            .order_by(ArtifactBundle.revision.desc(), ArtifactBundle.id.desc())
        )
    ).scalars().all()
    latest_bundle = previous_bundles[0] if previous_bundles else None
    if latest_bundle is not None:
        latest_item = next(
            (
                item
                for item in latest_bundle.items
                if item.artifact_type == resolved_type and item.is_latest
            ),
            None,
        )
        latest_summary = (
            latest_bundle.summary
            if isinstance(latest_bundle.summary, dict)
            else {}
        )
        latest_idempotency_key = str(
            latest_summary.get("idempotency_key") or ""
        ).strip()
        if (
            requested_idempotency_key
            and latest_idempotency_key == requested_idempotency_key
            and latest_item is not None
            and latest_item.content_hash != content_hash
        ):
            raise ValueError("相同幂等键不能发布不同内容")
        if latest_item is not None and latest_item.content_hash == content_hash:
            return {
                **_artifact_ref(latest_item, latest_bundle),
                "deduplicated": True,
                "published": False,
            }

    for bundle in previous_bundles:
        for item in bundle.items:
            if item.artifact_type == resolved_type and item.is_latest:
                item.is_latest = False

    revision = max((int(bundle.revision or 1) for bundle in previous_bundles), default=0) + 1
    bundle_id = f"artgrp_{uuid.uuid4().hex[:16]}"
    uploaded = await object_storage_service.upload_bytes(
        content=content,
        project_id=pid,
        category=f"ai-runtime/deliverables/{bundle_id}",
        filename=file_name,
        content_type=content_type,
    )
    metadata = {
        "artifact_protocol": ARTIFACT_PROTOCOL,
        "delivery_root": DELIVERABLES_ROOT,
        "workspace_path": f"/{normalized_path}",
        "file_name": file_name,
        "title": display_title,
        "summary": display_summary,
        "content_hash": content_hash,
        "idempotency_key": requested_idempotency_key or None,
        "conversation_id": str(conversation_id or "").strip() or None,
        "source_message_id": str(source_message_id or "").strip() or None,
    }
    bundle = ArtifactBundle(
        bundle_id=bundle_id,
        project_id=pid,
        data_source_id=None,
        analysis_run_id=logical_run_id,
        bundle_type=WORKSPACE_DELIVERABLE_BUNDLE_TYPE,
        schema_version="v1",
        status="completed",
        review_required=False,
        risk_level="low",
        summary={
            **metadata,
            "artifact_group_id": bundle_id,
            "revision": revision,
        },
        revision=revision,
        created_by=user_id,
        updated_by=user_id,
        conversation_id=str(conversation_id or "").strip() or None,
        source_message_id=str(source_message_id or "").strip() or None,
        created_at=now,
        updated_at=now,
    )
    db.add(bundle)
    await db.flush()
    item = ArtifactItem(
        bundle_id=bundle.id,
        artifact_type=resolved_type,
        artifact_version=f"v{revision}",
        storage_uri=uploaded["url"],
        content_hash=content_hash,
        content_size=file_size,
        mime_type=content_type,
        inline_summary={
            **metadata,
            "artifact_group_id": bundle_id,
        },
        is_latest=True,
        created_at=now,
    )
    db.add(item)
    await db.flush()
    return {
        **_artifact_ref(item, bundle),
        "deduplicated": False,
        "published": True,
    }


__all__ = [
    "ARTIFACT_PROTOCOL",
    "DELIVERABLES_ROOT",
    "MAX_WORKSPACE_ARTIFACT_BYTES",
    "WORKSPACE_DELIVERABLE_BUNDLE_TYPE",
    "publish_workspace_artifact",
]
