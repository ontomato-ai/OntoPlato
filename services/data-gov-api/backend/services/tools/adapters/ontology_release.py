"""Harness adapters for ontology version release / rollback / candidate lifecycle.

**行为一致性的实现方式（重要）**：这些工具不重写一遍发布/回退/候选逻辑，而是**直接调用
页面按钮背后的同一条后端链路**（``app.api.ontology.release_candidates`` 的列出/创建候选、
确认/发布、重新校验，``app.api.ontology.version`` 的回退）。工具层只额外做三件事：

1. **二次确认**：缺 ``confirm=true`` 时只做只读预检，返回阻断清单（发布）或影响清单（回退）
   并带 ``requires_confirmation``，让 Agent 去问用户；带 ``confirm=true`` 才真正执行。
2. **补齐路由依赖注入里挂的权限校验**：直接调用路由函数**不会**执行
   ``dependencies=[Depends(require_permission(...))]``，所以必须在这里显式校验
   ``ontology.publish`` / ``ontology.version.confirm`` / ``ontology.model.edit``。
   （列出候选的路由本身没有额外权限依赖，仅要求项目访问权。）
3. **把 HTTP 异常翻译成工具错误**（``AppException`` 全部继承 ``HTTPException``）。

另外，``confirm=true`` **不会**绕过任何门禁：真正的执行仍然走原链路的全部校验，阻断项在
预检与执行两处都会被拦。
"""

from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from sqlalchemy import select

from app.models import OntologyModel, OntologyReleaseCandidate, OntologyVersion, User
from services.tools.adapters.ontology_generation import _project_id, _runtime_user_id

_PUBLISHABLE_ALREADY = "published"
_IN_FLIGHT_CANDIDATE_STATUSES = ("validating", "pending_confirmation", "pending_review", "approved")
_CONFIRMABLE_STATUSES = frozenset({"pending_confirmation", "pending_review", "rejected"})


def _text(value: Any) -> str:
    return str(value or "").strip()


def _http_message(exc: HTTPException) -> str:
    """把 ``AppException`` 的 detail（可能是 dict 契约）翻成一句人话。"""
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        message = _text(detail.get("message"))
        if message:
            required_action = _text(detail.get("required_action"))
            return f"{message}（required_action={required_action}）" if required_action else message
        return _text(detail.get("code")) or str(detail)
    return _text(detail) or str(exc)


async def _context(db, *, payload, conversation):
    """解析 project_id / 运行时用户，并补齐路由依赖注入挂的项目访问校验。

    返回 ``(project_id, user, error)``；``error`` 非空时前两项无意义。
    """
    from app.services.authz.project_access import verify_project_access

    project_id = _project_id(payload, conversation)
    if not project_id:
        return None, None, "缺少项目上下文"
    user_id = _runtime_user_id(payload, conversation)
    if not user_id:
        return None, None, "缺少可信的运行时用户上下文，不能执行版本治理操作"
    user = await db.scalar(select(User).where(User.id == int(user_id)))
    if user is None:
        return None, None, f"运行时用户不存在：{user_id}"
    try:
        await verify_project_access(project_id, user, db)
    except HTTPException as exc:
        return None, None, _http_message(exc)
    return project_id, user, ""


def _ontology_id(payload: dict[str, Any]) -> int | None:
    """本体 ID 只从显式参数或页面上下文里取；缺省交给调用方回退到「项目下的本体」。

    页面上下文两种写法都认：``page_context.ontology_id`` 与工作台实际发的
    ``page_context.runtimeSummary.ontology_id``（2026-09-21 之前只认前者，页面兜底形同失效）。
    """
    value = payload.get("ontology_id")
    if value in (None, "") and isinstance(payload.get("page_context"), dict):
        page_context = payload["page_context"]
        value = page_context.get("ontology_id")
        if value in (None, ""):
            for key in ("runtimeSummary", "runtime_summary"):
                summary = page_context.get(key)
                if isinstance(summary, dict) and summary.get("ontology_id") not in (None, ""):
                    value = summary.get("ontology_id")
                    break
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


async def _resolve_ontology(db, *, project_id: int, payload):
    """与页面同口径地定位本体：给了 ID 就按 ID，否则取项目下的本体。"""
    from services.ontology_repository import OntologyRepository

    return await OntologyRepository(db).get_model(
        project_id=project_id,
        ontology_id=_ontology_id(payload),
    )


async def _missing_permission(db, *, user, project_id: int, codes) -> str:
    """直接调用路由函数不会跑 ``Depends(require_permission(...))``，这里显式补。

    与 ``_ensure_global_ontology_edit`` 同口径：超级管理员直接放行。
    """
    from app.api.ontology._common import _has_project_permission

    if getattr(user, "is_superuser", False):
        return ""
    for code in codes:
        if not await _has_project_permission(db, user, project_id, code):
            return f"缺少项目权限：{code}"
    return ""


async def _publish_precheck(db, *, project_id: int, candidate) -> tuple[list[dict[str, Any]], bool, Any, str]:
    """只读跑与页面「确认并发布」同口径的门禁。

    返回 ``(blockers, needs_confirm, snapshot, note)``。注意这里用**只读口径**复算绑定，
    不调用 ``_ensure_current_validation_binding``（那个会 ``for_update`` 加锁）。
    """
    from app.api.ontology import release_candidates as release_api
    from services.ontology_modeling_scope import OntologyModelingScopeService
    from services.ontology_release_candidate_service import (
        ensure_candidate_validation_binding,
        ensure_publishable_candidate,
    )

    status = _text(getattr(candidate, "status", "")).lower()
    if status == _PUBLISHABLE_ALREADY or (getattr(candidate, "published_at", None) and candidate.ontology_version_id):
        return [], False, None, "already_published"

    blockers: list[dict[str, Any]] = []
    needs_confirm = status in _CONFIRMABLE_STATUSES
    if status == "validating" and candidate.validation_status == "running":
        return [], True, None, "check_on_publish"
    if not needs_confirm and status != "approved":
        blockers.append({
            "code": "candidate_not_confirmable",
            "message": (
                f"候选当前状态「{status or '未知'}」既不能确认也不能发布；"
                "请先在页面上执行发布检查/生成候选，使其进入待确认状态。"
            ),
        })
        return blockers, needs_confirm, None, ""

    snapshot = None
    try:
        snapshot = await release_api._get_active_validation_snapshot(db, candidate=candidate)
    except HTTPException as exc:
        blockers.append({
            "code": "release_validation_required",
            "message": _http_message(exc),
        })

    if snapshot is not None:
        try:
            scope = await OntologyModelingScopeService(db).resolve_project(int(project_id))
            ensure_candidate_validation_binding(
                candidate,
                snapshot,
                validation_snapshot_id=int(snapshot.id),
                validation_snapshot_hash=_text(getattr(snapshot, "snapshot_hash", "")),
                current_scope_hash=scope.scope_hash,
                current_scope_revision=scope.revision,
            )
        except Exception as exc:  # noqa: BLE001 - 契约异常统一转成阻断项
            detail = getattr(exc, "detail", None)
            blockers.append({
                "code": (_text(detail.get("code")) if isinstance(detail, dict) else "")
                or "release_validation_stale",
                "message": (_text(detail.get("message")) if isinstance(detail, dict) else "")
                or str(exc),
            })

    findings = (
        await release_api._snapshot_findings(db, snapshot_id=int(snapshot.id))
        if snapshot is not None
        else []
    )
    if snapshot is not None:
        blockers.extend(await release_api.frozen_release_blockers(db, candidate, snapshot, findings, candidate.waiver_decision_id))

    if not needs_confirm:
        # 已确认的候选：发布门禁必须现在就能过（否则没什么可确认的，直接报出来）
        try:
            ensure_publishable_candidate(candidate)
        except ValueError as exc:
            blockers.append({"code": "candidate_not_publishable", "message": str(exc)})

    existing = await db.scalar(
        select(OntologyVersion).where(
            OntologyVersion.ontology_id == candidate.ontology_id,
            OntologyVersion.version == candidate.version,
        )
    )
    if existing is not None:
        blockers.append({
            "code": "release_version_exists",
            "message": f"版本号 {candidate.version} 已存在，不能重复发布。",
        })

    return blockers, needs_confirm, snapshot, ""


async def adapter_publish_ontology_version(db, *, payload, conversation=None, session_id: str = ""):
    """发布当前工作稿或指定的冻结版本。"""
    from app.api.ontology import release_candidates as release_api

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    if error:
        return {"success": False, "error": error}, "failed", False

    confirmed = payload.get("confirm", payload.get("user_confirmed")) is True
    candidate_id = int(payload.get("candidate_id") or payload.get("release_candidate_id") or 0)
    if candidate_id <= 0:
        ontology = await _resolve_ontology(db, project_id=project_id, payload=payload)
        if ontology is None:
            return {"success": False, "error": "项目内没有可发布的本体。"}, "not_found", False
        permissions = list(release_api.PUBLISH_DRAFT_PERMISSIONS)
        denied = await _missing_permission(db, user=user, project_id=project_id, codes=permissions)
        if denied:
            return {"success": False, "error": denied, "required_permissions": permissions}, "failed", False
        version, description = _text(payload.get("version")), _text(payload.get("description"))
        if not confirmed:
            from services.ontology_version_service import OntologyVersionService
            version = version or await OntologyVersionService(db).suggest_next_version(project_id=project_id, ontology_id=ontology.id)
            check, status, ok = await adapter_manage_ontology_release(
                db, payload={**payload, "ontology_id": ontology.id, "op": "check"}, conversation=conversation, session_id=session_id)
            if not ok:
                return check, status, False
            return {"success": False, "ready": bool(check.get("can_publish")), "requires_confirmation": True,
                    "target": {"ontology_id": ontology.id, "version": version, "description": description},
                    "blockers": check.get("blocking_items") or [],
                    "next_action": "请确认版本号和说明，正式发布时带回相同参数。"}, "invalid_context", False
        if not version or not description:
            return {"success": False, "error": "发布工作稿需要明确的版本号和版本说明。"}, "validation_failed", False
        request_key = uuid5(NAMESPACE_URL, f"ontology-release/{project_id}/{ontology.id}/{user.id}/{session_id}/{version}")
        try:
            request = release_api.PublishWorkingCopyRequest(version=version, description=description,
                                                            request_id=payload.get("request_id") or request_key)
            response = await release_api.publish_working_copy(ontology.id, project_id, request, user, db)
        except HTTPException as exc:
            return {"success": False, "error": _http_message(exc), "details": exc.detail}, "failed", False
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, "validation_failed", False
        release = response.data
        return {"success": True, "published": True, "candidate_id": release["id"], "ontology_id": ontology.id,
                "version": release["version"], "release": release, "refresh_events": ["refresh_ontology"]}, "completed", True

    try:
        candidate = await release_api._get_candidate(db, project_id, candidate_id, lock=confirmed, wait_for_lock=confirmed)
    except HTTPException as exc:
        return {"success": False, "error": _http_message(exc)}, "not_found", False

    active = candidate.status in _CONFIRMABLE_STATUSES | {"approved"} or (
        candidate.status == "validating" and candidate.validation_status == "running")
    if confirmed and active:
        # The locked publish transaction checks the binding, permissions and waivers once.
        blockers, needs_confirm, snapshot, note = [], candidate.status != "approved", None, ""
    else:
        blockers, needs_confirm, snapshot, note = await _publish_precheck(db, project_id=project_id, candidate=candidate)
    version = _text(getattr(candidate, "version", ""))

    if note == "already_published":
        return {
            "success": True,
            "already_published": True,
            "candidate_id": int(candidate.id),
            "ontology_id": int(candidate.ontology_id),
            "version": version,
        }, "completed", True

    if blockers:
        return {
            "success": False,
            "ready": False,
            "error": "发布前检查未通过：存在阻断项，不能发布。",
            "candidate_id": int(candidate.id),
            "version": version,
            "blockers": blockers,
            "blocker_count": len(blockers),
            "next_action": (
                "按 blockers 逐条处理后重新调用。豁免类阻断（release_waiver_required）"
                "需要用户先在页面上记录风险豁免；不可豁免问题必须修复后重新检查。"
            ),
        }, "failed", False

    # 权限：路由的 dependencies 在直接调用时不会执行，必须显式补
    required_permissions = ["ontology.publish"] + (
        ["ontology.version.confirm"] if needs_confirm else []
    )
    denied = await _missing_permission(
        db, user=user, project_id=project_id, codes=required_permissions
    )
    if denied:
        return {
            "success": False,
            "error": denied,
            "required_permissions": required_permissions,
        }, "failed", False

    target = {
        "candidate_id": int(candidate.id),
        "ontology_id": int(candidate.ontology_id),
        "version": version,
        "status": _text(getattr(candidate, "status", "")),
        "quality_status": _text(getattr(candidate, "release_quality_status", "")),
        "will_confirm_first": needs_confirm,
        "validation_snapshot_id": int(snapshot.id) if snapshot is not None else None,
    }

    if not confirmed:
        return {
            "success": False,
            "ready": note != "check_on_publish",
            "validation_pending": note == "check_on_publish",
            "blockers": [],
            "requires_confirmation": True,
            "target": target,
            "error": (
                "发布正式本体版本不可回改，并且会进入下游数据同步链路，需要用户二次确认。"
                f"请向用户说明将发布的版本「{version or '未命名'}」与以上 target，"
                "得到明确确认后再带 user_confirmed=true 发布。"
            ),
        }, "invalid_context", False

    try:
        response = await release_api._publish_frozen_release(
            db, project_id, candidate, user, comment=_text(payload.get("comment")) or None)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": _http_message(exc)}
        return {"success": False, "ready": False, "error": _http_message(exc), "target": target,
                "blockers": [detail], "blocker_count": 1}, "failed", False
    except ValueError as exc:
        return {"success": False, "error": str(exc), "target": target}, "failed", False

    data = getattr(response, "data", None)
    data = data if isinstance(data, dict) else {}
    published_version = _text(data.get("version")) or version
    return {
        "success": True,
        "candidate_id": int(candidate.id),
        "ontology_id": int(candidate.ontology_id),
        "version": published_version,
        "published": True,
        "confirmed_first": needs_confirm,
        "release": data,
        "display": {
            "title": "发布本体版本",
            "summary": (
                f"已确认并发布正式版本 {published_version}。" if needs_confirm
                else f"已发布正式版本 {published_version}。"
            ),
            "block_kind": "tool",
            "presentation_kind": "artifact",
        },
        "refresh_events": ["refresh_ontology"],
    }, "completed", True


async def adapter_rollback_ontology_version(db, *, payload, conversation=None, session_id: str = ""):
    """把本体回退到指定正式版本快照；缺 ``confirm=true`` 时只做影响预检。"""
    del session_id
    from app.api.ontology import version as version_api
    from services.ontology_repository import OntologyRepository
    from services.ontology_version_service import OntologyVersionService

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    if error:
        return {"success": False, "error": error}, "failed", False

    ontology = await OntologyRepository(db).get_model(
        project_id=project_id,
        ontology_id=int(payload.get("ontology_id") or 0) or None,
    )
    if ontology is None:
        return {"success": False, "error": "项目内没有可回退的本体。"}, "not_found", False

    target_version_id = int(payload.get("target_version_id") or 0) or None
    target_version = _text(payload.get("target_version")) or None
    if target_version_id is None and not target_version:
        return {
            "success": False,
            "error": "回退必须明确选择目标正式版本：提供 target_version_id 或 target_version。",
        }, "failed", False

    try:
        target = await OntologyVersionService(db).get_published_release(
            ontology_id=int(ontology.id),
            version_id=target_version_id,
            version=target_version,
        )
    except HTTPException as exc:
        return {"success": False, "error": _http_message(exc)}, "not_found", False

    superseded_ids = [
        int(value)
        for value in (
            await db.execute(
                select(OntologyReleaseCandidate.id).where(
                    OntologyReleaseCandidate.project_id == int(project_id),
                    OntologyReleaseCandidate.ontology_id == int(ontology.id),
                    OntologyReleaseCandidate.status.in_(_IN_FLIGHT_CANDIDATE_STATUSES),
                )
            )
        ).scalars().all()
    ]
    impact = {
        "ontology_id": int(ontology.id),
        "current_version": _text(getattr(ontology, "version", "")),
        "current_status": _text(getattr(ontology, "status", "")),
        "target_version_id": int(target.id),
        "target_version": _text(getattr(target, "version", "")),
        "target_published_at": (
            target.published_at.isoformat() if getattr(target, "published_at", None) else None
        ),
        "superseded_candidate_ids": superseded_ids,
        "after_rollback": (
            "本体回到草稿：要重新固化修订才能按本体造数；"
            "要重新确认并发布才会产生新的正式版本。回退没有自动撤销。"
        ),
    }

    if payload.get("confirm") is not True:
        return {
            "success": False,
            "ready": True,
            "requires_confirmation": True,
            "impact": impact,
            "error": (
                "回退会覆盖当前工作稿、使在途发布候选失效，且没有自动撤销，需要用户二次确认。"
                "请把 impact 如实告诉用户，得到明确确认后再带 confirm=true 重新调用。"
            ),
        }, "invalid_context", False

    denied = await _missing_permission(
        db, user=user, project_id=project_id, codes=["ontology.model.edit"]
    )
    if denied:
        return {
            "success": False,
            "error": denied,
            "required_permissions": ["ontology.model.edit"],
        }, "failed", False

    try:
        response = await version_api.rollback_ontology(
            project_id=project_id,
            ontology_id=int(ontology.id),
            target_version=target_version,
            target_version_id=target_version_id,
            current_user=user,
            db=db,
        )
    except HTTPException as exc:
        return {"success": False, "error": _http_message(exc), "impact": impact}, "failed", False

    data = getattr(response, "data", None)
    data = data if isinstance(data, dict) else {}
    return {
        "success": True,
        "ontology_id": int(ontology.id),
        "rolled_back_to": data.get("rolled_back_to"),
        "rolled_back_from": data.get("rolled_back_from"),
        "rollback_version_id": data.get("rollback_version_id"),
        "status": data.get("status"),
        "impact": impact,
        "display": {
            "title": "回退本体版本",
            "summary": (
                f"已从 {data.get('rolled_back_from') or impact['current_version']} "
                f"回退到 {data.get('rolled_back_to') or impact['target_version']}，本体回到草稿。"
            ),
            "block_kind": "tool",
            "presentation_kind": "artifact",
        },
        "refresh_events": ["refresh_ontology"],
    }, "completed", True


def _blocking_issue_brief(candidate) -> list[dict[str, Any]]:
    """从冻结的质量清单中投影版本发布阻断，保留独立的同步质量门禁。"""
    from services.ontology_release_candidate_service import release_issue_is_publish_advisory

    policy = getattr(candidate, "quality_policy", None)
    policy = policy if isinstance(policy, dict) else {}
    brief: list[dict[str, Any]] = []
    for item in policy.get("blocking_issues") or []:
        if not isinstance(item, dict):
            continue
        if item.get("blocks_version_publish") is False or release_issue_is_publish_advisory(item):
            continue
        brief.append({
            "code": _text(item.get("code")),
            "severity": _text(item.get("severity")),
            "reason": _text(item.get("reason")) or _text(item.get("message")),
        })
    return brief


async def adapter_list_ontology_release_candidates(db, *, payload, conversation=None, session_id: str = ""):
    """列出本体的发布候选与建议的下一个版本号（只读，不写入）。"""
    del session_id
    from app.api.ontology import release_candidates as release_api
    from services.ontology_version_service import OntologyVersionService

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    if error:
        return {"success": False, "error": error}, "failed", False

    ontology = await _resolve_ontology(db, project_id=project_id, payload=payload)
    if ontology is None:
        return {"success": False, "error": "项目内没有可查看的本体。"}, "not_found", False

    try:
        response = await release_api.list_release_candidates(
            project_id=project_id,
            ontology_id=int(ontology.id),
            current_user=user,
            db=db,
        )
    except HTTPException as exc:
        return {"success": False, "error": _http_message(exc)}, "failed", False

    serialized = getattr(response, "data", None)
    rows = serialized if isinstance(serialized, list) else []
    published_versions = {
        _text(value)
        for value in (
            await db.execute(
                select(OntologyVersion.version).where(
                    OntologyVersion.ontology_id == int(ontology.id)
                )
            )
        ).scalars().all()
    }

    candidates: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        version = _text(item.get("version"))
        candidates.append({
            "candidate_id": item.get("id"),
            "version": version,
            "status": _text(item.get("status")),
            "release_quality_status": _text(item.get("release_quality_status")),
            "validation_status": _text(item.get("validation_status")),
            "active_validation_snapshot_id": item.get("active_validation_snapshot_id"),
            "release_version_exists": version in published_versions,
            "description": _text(item.get("description")),
            "created_at": item.get("created_at"),
        })

    suggested = await OntologyVersionService(db).suggest_next_version(
        project_id=project_id,
        ontology_id=int(ontology.id),
    )
    return {
        "success": True,
        "ontology_id": int(ontology.id),
        "count": len(candidates),
        "candidates": candidates,
        "suggested_next_version": suggested,
        "current_ontology_version": _text(getattr(ontology, "version", "")),
        "note": (
            "候选状态与质量结论来自页面同一个接口；"
            "要看某个待提交版本的情况，可用发布管理读入口的 check 查看。"
        ),
    }, "completed", True


async def adapter_create_ontology_release_candidate(db, *, payload, conversation=None, session_id: str = ""):
    """冻结当前工作稿并创建发布候选；版本号缺省时由服务端算（与页面一致）。"""
    del session_id
    from app.api.ontology import release_candidates as release_api

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    if error:
        return {"success": False, "error": error}, "failed", False

    ontology = await _resolve_ontology(db, project_id=project_id, payload=payload)
    if ontology is None:
        return {"success": False, "error": "项目内没有可创建候选的本体。"}, "not_found", False

    denied = await _missing_permission(
        db, user=user, project_id=project_id, codes=["ontology.model.edit"]
    )
    if denied:
        return {
            "success": False,
            "error": denied,
            "required_permissions": ["ontology.model.edit"],
        }, "failed", False

    version = _text(payload.get("version"))
    try:
        response = await release_api.create_release_candidate(
            project_id=project_id,
            ontology_id=int(ontology.id),
            version=version or None,
            description=_text(payload.get("description")) or None,
            current_user=user,
            db=db,
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return {**detail, "success": False, "error": _http_message(exc)}, "failed", False
    except ValueError as exc:
        return {"success": False, "error": str(exc)}, "failed", False

    data = getattr(response, "data", None)
    data = data if isinstance(data, dict) else {}
    # 复用路径（内容哈希相同的候选已存在）返回 BaseResponse.ok，不带校验任务；
    # 新创建返回 BaseResponse.accepted 并带 validation_job_id。
    reused = not _text(data.get("validation_job_id"))
    created_version = _text(data.get("version")) or version
    created = None
    if data.get("id"):
        try:
            created = await release_api._get_candidate(db, project_id, int(data["id"]))
        except HTTPException:
            created = None
    blocking = _blocking_issue_brief(created) if created is not None else []
    return {
        "success": True,
        "reused": reused,
        "candidate_id": data.get("id"),
        "ontology_id": int(ontology.id),
        "version": created_version,
        "status": _text(getattr(created, "status", "")) or _text(data.get("status")),
        "release_quality_status": (
            _text(getattr(created, "release_quality_status", ""))
            or _text(data.get("release_quality_status"))
        ),
        "active_validation_snapshot_id": (
            getattr(created, "active_validation_snapshot_id", None)
            if created is not None
            else data.get("active_validation_snapshot_id")
        ),
        "validation_job_id": data.get("validation_job_id"),
        "blocking_issue_count": len(blocking),
        "blocking_issues": blocking,
        "validation_is_automatic": True,
        "next_action": (
            "校验由平台自动派发，通常几秒后落库；"
            "可用发布管理读入口的 check 查看该版本的结论。"
        ),
        "display": {
            "title": "创建本体发布候选",
            "summary": (
                f"已复用内容相同的待提交版本 {created_version}。" if reused
                else f"已创建待提交版本 {created_version}，发布检查自动进行中。"
            ),
            "block_kind": "tool",
            "presentation_kind": "artifact",
        },
        "refresh_events": ["refresh_ontology"],
    }, "completed", True


async def adapter_refresh_ontology_release_validation(db, *, payload, conversation=None, session_id: str = ""):
    """对发布候选重新执行发布检查；与页面候选行的刷新按钮一致，异步提交。"""
    del session_id
    from app.api.ontology import release_candidates as release_api

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    if error:
        return {"success": False, "error": error}, "failed", False

    candidate_id = int(payload.get("candidate_id") or payload.get("release_candidate_id") or 0)
    if candidate_id <= 0:
        return {"success": False, "error": "缺少 candidate_id（要重新检查的发布候选 ID）"}, "failed", False

    try:
        candidate = await release_api._get_candidate(db, project_id, candidate_id)
    except HTTPException as exc:
        return {"success": False, "error": _http_message(exc)}, "not_found", False

    denied = await _missing_permission(
        db, user=user, project_id=project_id, codes=["ontology.version.confirm"]
    )
    if denied:
        return {
            "success": False,
            "error": denied,
            "required_permissions": ["ontology.version.confirm"],
        }, "failed", False

    status = _text(getattr(candidate, "status", "")).lower()
    if status in {"published", "cancelled", "superseded"}:
        return {
            "success": False,
            "error": (
                f"候选 {candidate_id} 当前状态「{status}」已不在发布链路上，"
                "重新执行发布检查没有意义。"
            ),
            "candidate_id": candidate_id,
        }, "failed", False

    previous_snapshot_id = getattr(candidate, "active_validation_snapshot_id", None)
    try:
        response = await release_api.start_release_candidate_validation(
            project_id=project_id,
            candidate_id=candidate_id,
            current_user=user,
            db=db,
        )
    except HTTPException as exc:
        return {"success": False, "error": _http_message(exc)}, "failed", False

    data = getattr(response, "data", None)
    data = data if isinstance(data, dict) else {}
    job = data.get("validation_job") if isinstance(data.get("validation_job"), dict) else {}
    return {
        "success": True,
        "candidate_id": candidate_id,
        "ontology_id": int(getattr(candidate, "ontology_id", 0) or 0),
        "version": _text(data.get("version")) or _text(getattr(candidate, "version", "")),
        "validation_status": "running",
        "previous_validation_snapshot_id": previous_snapshot_id,
        "validation_job_id": data.get("validation_job_id") or job.get("validation_job_id"),
        "asynchronous": True,
        "next_action": (
            "校验任务已提交，结果异步落库（通常几秒）。"
            "请稍后用列出候选的工具回读 validation_status / release_quality_status / "
            "active_validation_snapshot_id 是否已更新，再决定是否发布。"
        ),
        "display": {
            "title": "重新执行发布检查",
            "summary": f"已提交候选 {candidate_id} 的发布检查任务，结果异步更新。",
            "block_kind": "tool",
            "presentation_kind": "artifact",
        },
        "refresh_events": ["refresh_ontology"],
    }, "accepted", True


async def _candidate_tool_scope(db, payload, conversation):
    """Use the authenticated conversation, never a caller-selected actor or project."""
    from app.api.ontology.release_candidates import _get_candidate

    project_id, user, error = await _context(db, payload={}, conversation=conversation)
    if error:
        return None, None, error
    try:
        if (
            payload.get("project_id") is not None
            and int(payload["project_id"]) != project_id
        ):
            return None, None, "不能跨项目读取发布候选。"
        cid = int(payload.get("candidate_id") or 0)
        if cid <= 0:
            return None, None, "必须指定有效的 candidate_id。"
        candidate = await _get_candidate(db, project_id, cid)
        if (
            payload.get("ontology_id") is not None
            and int(payload["ontology_id"]) != candidate.ontology_id
        ):
            return None, None, "候选不属于指定本体。"
    except (TypeError, ValueError):
        return None, None, "项目、本体和候选 ID 必须是整数。"
    except HTTPException as exc:
        return None, None, _http_message(exc)
    return candidate, user, ""


async def _prepare_candidate_preview(db, payload, conversation):
    from app.services.ontology_data_preview_service import get_ontology_data_preview

    candidate, user, error = await _candidate_tool_scope(db, payload, conversation)
    if error:
        return {"success": False, "error": error}, "failed", False
    denied = await _missing_permission(
        db,
        user=user,
        project_id=candidate.project_id,
        codes=["ontology.version.confirm"],
    )
    if (
        denied
        or candidate.status not in _CONFIRMABLE_STATUSES | {"approved"}
        or candidate.validation_status in {"queued", "running"}
    ):
        return (
            {
                "success": False,
                "error": denied or "候选正在校验或不在可处理状态，请先回读候选。",
            },
            "failed",
            False,
        )
    policy = candidate.quality_policy or {}
    # Same first page, source context and pinned rules as candidate validation.
    # Read only the evidence on retries; no business rows leave the tool.
    kwargs = dict(
        project_id=candidate.project_id,
        ontology_id=candidate.ontology_id,
        rule_version_ids=list(candidate.mapping_rule_version_ids or []),
        limit=int(policy.get("preview_limit") or 20),
        offset=0,
        source_context={},
        llm_runtime_fingerprint=_text(policy.get("llm_runtime_fingerprint")),
        prompt_fingerprint=_text(policy.get("prompt_fingerprint")),
        created_by=user.id,
    )
    preview = await get_ontology_data_preview(db, **kwargs, snapshot_only=True)
    if not (preview.get("snapshot") or {}).get("id"):
        await get_ontology_data_preview(db, **kwargs)
        preview = await get_ontology_data_preview(db, **kwargs, snapshot_only=True)
    snap = preview.get("snapshot") or {}
    if not snap.get("id"):
        return (
            {
                "success": False,
                "candidate_id": candidate.id,
                "error": "未找到匹配当前规则和来源版本的预览证据，不能据此通过发布检查。",
            },
            "failed",
            False,
        )
    return (
        {
            "success": True,
            "candidate_id": candidate.id,
            "preview_snapshot_id": snap["id"],
            "next_action": "对同一候选执行 refresh，等待完成后按 candidate_id 读取 check；预览就绪不等于可发布。",
        },
        "completed",
        True,
    )


async def _identity_rebuild(db, payload, conversation, *, confirm=False, session_id=''):
    from app.api.ontology.identity_migrations import RebuildConsent, accept_rebuild, preview_rebuild
    from services.sample_evidence import digest
    from services.tools.adapters.modeling_decision_input import AskContractError, BoundDecisionExpired, ask_bound_choice

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    ontology_id = _ontology_id(payload)
    if error or not ontology_id:
        return {'success': False, 'error': error or '请提供 ontology_id'}, 'validation_failed', False
    permissions = ['ontology.publish']
    if confirm:
        permissions.append('ontology.version.confirm')
    denied = await _missing_permission(db, user=user, project_id=project_id, codes=permissions)
    if denied:
        return {'success': False, 'error': denied}, 'forbidden', False
    candidate_id = payload.get('candidate_id')
    try:
        preview = (await preview_rebuild(project_id, ontology_id, candidate_id, user, db)).data
        effect = digest([ontology_id, candidate_id, preview])
        if not confirm:
            return {'success': True, **preview, 'effect': effect,
                    'next_action': '核对受影响对象后，使用该 effect 发起 accept_identity_rebuild，等待用户确认。'}, 'completed', True
        if payload.get('expected_effect') != effect:
            return {'success': False, 'code': 'identity_rebuild_scope_changed', 'outcome': 'not_applied',
                    'next_action': '重新执行 identity_rebuild_scope 并核对当前工作稿。'}, 'validation_failed', False
        decision = ask_bound_choice(
            project=project_id, actor=user.id, thread=session_id, operation='identity_rebuild', effect=effect,
            header='身份全量重建', question=f"是否接受以 {preview['version']} 为基线的隔离全量重建？",
            detail='受影响对象：' + '、'.join(preview['entities']) + '。首次同步将在新目标空间全量生成对象和关系。旧空间保留，外部引用需要另行切换。',
            options=[{'value': 'cancel', 'label': '暂不重建'}, {'value': 'rebuild', 'label': '接受隔离全量重建'}],
        )
        if decision != 'rebuild':
            return {'success': True, 'outcome': 'not_applied', 'reason': 'user_cancelled'}, 'completed', True
        consent = RebuildConsent(baseline_id=preview['baseline_id'], revision_hash=preview['revision_hash'],
                                 confirmed=True, candidate_id=candidate_id)
        result = (await accept_rebuild(project_id, ontology_id, consent, user, db)).data
        return {'success': True, 'outcome': 'rebuild_approved', 'approval': result,
                'next_action': '创建并校验新的发布候选。发布成功后，在批准的目标空间首次执行全量同步。'}, 'completed', True
    except BoundDecisionExpired as exc:
        return {'success': False, 'outcome': 'not_applied', 'code': exc.reason, 'error': str(exc),
                'next_action': '重新读取 identity_rebuild_scope 并发起新的确认。'}, 'decision_expired', False
    except (HTTPException, AskContractError) as exc:
        return {'success': False, 'outcome': 'not_applied',
                'error': _http_message(exc) if isinstance(exc, HTTPException) else str(exc),
                'next_action': '核对错误详情。工作稿身份尚未修改时，先预览并保存身份变更。'}, 'validation_failed', False


async def _identity_aliases(db, payload, conversation, *, action, session_id=''):
    from app.api.ontology import identity_migrations as api
    from services.sample_evidence import digest
    from services.tools.adapters.modeling_decision_input import AskContractError, BoundDecisionExpired, ask_bound_choice

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    if error:
        return {'success': False, 'error': error}, 'validation_failed', False
    permissions = ['ontology.publish']
    if action == 'approve':
        permissions.append('ontology.version.confirm')
    denied = await _missing_permission(db, user=user, project_id=project_id, codes=permissions)
    if denied:
        return {'success': False, 'error': denied}, 'forbidden', False
    try:
        if action == 'analyze':
            candidate_id = payload.get('candidate_id')
            if not candidate_id:
                return {'success': False, 'error': '请提供 candidate_id'}, 'validation_failed', False
            result = (await api.request_identity_migration(project_id, candidate_id, user, db)).data
            return {'success': True, **result, 'next_action': '使用返回的 id 作为 migration_id 查询 identity_alias_review。'}, 'completed', True
        migration_id = payload.get('migration_id')
        if not migration_id:
            return {'success': False, 'error': '请提供 migration_id'}, 'validation_failed', False
        job = await api.get_job(db, project_id, migration_id)
        review = api.describe(job)
        effect = digest(review)
        if action == 'review':
            page = (await api.identity_migration_review(
                project_id, migration_id, after=payload.get('after') or 0, limit=50, current_user=user, db=db,
            )).data
            return {'success': True, **page, 'effect': effect}, 'completed', True
        if review['status'] == 'approved':
            return {'success': True, **review, 'outcome': 'aliases_approved'}, 'completed', True
        if review['status'] != 'ready' or payload.get('expected_effect') != effect:
            return {'success': False, 'outcome': 'not_applied', 'code': 'identity_alias_review_required',
                    'next_action': '读取 identity_alias_review，确认分析就绪并使用最新 effect。'}, 'validation_failed', False
        choice = ask_bound_choice(
            project=project_id, actor=user.id, thread=session_id, operation='identity_aliases', effect=effect,
            header='保留历史对象 ID', question='是否确认保留历史对象 ID？',
            detail='选择确认前，须已核对目标库已有 ID 的覆盖情况，并确认迁移期间来源身份输入保持稳定。',
            options=[{'value': 'cancel', 'label': '暂不批准'}, {'value': 'approve', 'label': '已核对，批准保留历史 ID'}],
        )
        if choice != 'approve':
            return {'success': True, 'outcome': 'not_applied', 'reason': 'user_cancelled'}, 'completed', True
        consent = api.ApproveAlias(fingerprint=review['fingerprint'], target_coverage_confirmed=True)
        result = (await api.approve_aliases(project_id, migration_id, consent, user, db)).data
        return {'success': True, **result, 'outcome': 'aliases_approved',
                'next_action': '重新创建并校验发布候选。'}, 'completed', True
    except BoundDecisionExpired as exc:
        return {'success': False, 'outcome': 'not_applied', 'code': exc.reason, 'error': str(exc),
                'next_action': '重新读取 identity_alias_review 并发起确认。'}, 'decision_expired', False
    except (HTTPException, AskContractError) as exc:
        return {'success': False, 'outcome': 'not_applied',
                'error': _http_message(exc) if isinstance(exc, HTTPException) else str(exc)}, 'validation_failed', False


async def _identity_rebuild_sync(db, payload, conversation, *, start=False, prepare=False, session_id=''):
    from services.data_sync_plugin_client import DataSyncPluginError, data_sync_plugin_client
    from services.sample_evidence import digest
    from services.tools.adapters.modeling_decision_input import AskContractError, BoundDecisionExpired, ask_bound_choice

    project_id, user, error = await _context(db, payload=payload, conversation=conversation)
    if error:
        return {'success': False, 'error': error}, 'validation_failed', False
    denied = await _missing_permission(
        db, user=user, project_id=project_id,
        codes=['data_sync.manage'] if prepare else ['data_sync.execute' if start else 'data_sync.view'],
    )
    if denied:
        return {'success': False, 'error': denied}, 'forbidden', False
    batch_id = payload.get('batch_id')
    try:
        if not start and batch_id:
            batch = await data_sync_plugin_client.get_release_batch(project_id=project_id, batch_id=batch_id)
            batch_scope = batch.get('scope_config') or {}
            artifacts = batch.get('artifacts') or []
            rebuild_completed = any(
                isinstance(item, dict) and item.get('artifact_type') == 'identity_rebuild_completed'
                for item in artifacts
            )
            if not batch_scope.get('identity_rebuild_request_key') and not rebuild_completed:
                return {'success': False, 'code': 'not_identity_rebuild_batch',
                        'error': '请使用隔离重建同步返回的 batch_id。'}, 'validation_failed', False
            fields = ('id', 'status', 'plan_checksum', 'progress_percent', 'object_write_total', 'relation_write_total')
            readback = []
            rebuild_readback = []
            for item in batch.get('results') or []:
                if not isinstance(item, dict):
                    continue
                verification = item.get('verification_summary')
                if not isinstance(verification, dict):
                    continue
                checked = verification.get('identity_rebuild_readback')
                if isinstance(checked, dict):
                    rebuild_readback.append({key: checked.get(key) for key in (
                        'object_ids_checked', 'relation_endpoints_checked', 'scope',
                    )})
                relation = verification.get('relation_readback')
                if isinstance(relation, dict) and relation.get('sampled') is True:
                    readback.append({key: relation.get(key) for key in ('checked', 'matched', 'unmatched', 'verified')})
            return {'success': True, **{key: batch.get(key) for key in fields},
                    'relation_readback': readback,
                    'identity_rebuild_readback': rebuild_readback,
                    'rebuild_completed': rebuild_completed,
                    'verification_scope': 'sync_receipt',
                    'next_action': ('按目标库实际对象 ID 和关系端点对账。' if batch.get('status') == 'completed'
                                    else '按当前批次状态追踪，执行失败时先核对已提交数量和批次详情。')}, 'completed', True
        candidate_id = payload.get('candidate_id')
        target_id = payload.get('source_target_id') if prepare else payload.get('target_id')
        candidate = await db.scalar(select(OntologyReleaseCandidate).where(
            OntologyReleaseCandidate.project_id == project_id, OntologyReleaseCandidate.id == candidate_id,
            OntologyReleaseCandidate.status == 'published',
        )) if candidate_id and target_id else None
        from services.identity_rekey import execution_identity_binding
        namespace = None
        if candidate:
            frozen = candidate.publication_plan or {}
            namespace = frozen.get("identity_rebuild_namespace")
            if not namespace:
                _, namespace = await execution_identity_binding(db, project_id, candidate.ontology_id,
                    candidate.semantic_revision_id, candidate.model_snapshot, frozen, candidate.ontology_version_id)
        if not namespace:
            return {'success': False, 'error': '请选择已发布且绑定隔离重建空间的 candidate_id，并指定 target_id。'}, 'validation_failed', False
        if prepare:
            prepared = await data_sync_plugin_client.prepare_rebuild_target(
                project_id=project_id, source_target_id=target_id, candidate_id=candidate_id,
            )
            return {'success': True, 'target_id': prepared['target_id'], 'namespace': prepared.get('namespace'), 'namespace_id': prepared.get('namespace_id'),
                    'next_action': '使用返回的 target_id 和同一 candidate_id 读取 identity_rebuild_sync_scope。'}, 'completed', True
        destination = await data_sync_plugin_client.get_rebuild_target_scope(
            project_id=project_id, target_id=target_id, candidate_id=candidate_id,
        )
        if (destination.get('identity_generation', destination.get('namespace')) != namespace or destination.get('target_id') != target_id
                or not destination.get('destination_fingerprint')):
            return {'success': False, 'code': 'rebuild_scope_changed',
                    'next_action': '重新核对已发布版本和目标范围。'}, 'validation_failed', False
        scope = {'candidate_id': candidate_id, 'target_id': target_id, 'namespace': destination['namespace'], 'identity_generation': namespace, 'scope_type': 'full'}
        effect = digest([project_id, scope, candidate.release_content_hash, destination['destination_fingerprint']])
        if not start:
            return {'success': True, **scope, 'effect': effect,
                    'next_action': '核对版本与目标后，用 start_identity_rebuild_sync 发起会话确认。'}, 'completed', True
        if payload.get('expected_effect') != effect:
            return {'success': False, 'code': 'rebuild_sync_scope_changed',
                    'next_action': '重新执行 identity_rebuild_sync_scope，核对新范围后发起确认。'}, 'validation_failed', False
        choice = ask_bound_choice(
            project=project_id, actor=user.id, thread=session_id, operation='identity_rebuild_sync', effect=effect,
            header='执行隔离全量同步', question=f'是否将候选 {candidate_id} 全量同步到目标 {target_id}？',
            detail=f"目标空间为 {destination['namespace']}。",
            options=[{'value': 'cancel', 'label': '暂不执行'}, {'value': 'start', 'label': '执行全量同步'}],
        )
        if choice != 'start':
            return {'success': True, 'outcome': 'not_applied', 'reason': 'user_cancelled'}, 'completed', True
        batch = await data_sync_plugin_client.create_release_batch(project_id=project_id, payload={
            'name': f'身份隔离重建 {candidate_id}', 'source_type': 'data_sync', 'scope_type': 'full',
            'target_ids': [target_id], 'scope_config': {
                'release_candidate_id': candidate_id, 'namespace': destination.get('publish_namespace') or namespace,
                'identity_initialization_generation': namespace,
                'identity_rebuild_request_key': digest([project_id, namespace, destination['destination_fingerprint']]),
                'identity_rebuild_destination_fingerprint': destination['destination_fingerprint'],
            },
        })
        batch_id = batch['id']
        if batch.get('status') in {'draft', 'queued'}:
            batch = await data_sync_plugin_client.run_release_batch(project_id=project_id, batch_id=batch_id)
        return {'success': True, 'batch_id': batch_id, 'status': batch.get('status'),
                'next_action': '用 identity_rebuild_sync_status 和 batch_id 读取批次回执。'}, 'completed', True
    except BoundDecisionExpired as exc:
        return {'success': False, 'code': exc.reason, 'error': str(exc),
                'next_action': '重新预览同步范围并发起新确认。'}, 'decision_expired', False
    except (DataSyncPluginError, AskContractError, ValueError) as exc:
        code = getattr(exc, 'code', None)
        guidance = {
            'rebuild_target_required': '选择与版本重建范围一致的独立目标，或用 prepare_identity_rebuild_target 准备。',
            'rebuild_target_setup_required': '按目标适配器要求配置独立空间，然后重新预览同步范围。',
            'rebuild_scope_changed': '重新预览同步范围，核对目标后再确认。',
        }
        return {'success': False, 'batch_id': batch_id, 'code': code, 'error': str(exc),
                'next_action': guidance.get(code, '已有批次 ID 时先查该批次，再根据回执决定是否重试。')}, 'validation_failed', False


async def adapter_manage_ontology_release(
    db, *, payload, conversation=None, session_id: str = ""
):
    """本体发布链路统一入口（合并 check/list/create/refresh 四条通道）。"""

    op = str(payload.get("op") or "").strip().lower()
    if op == 'identity_rebuild_scope':
        return await _identity_rebuild(db, payload, conversation)
    if op == 'identity_alias_review':
        return await _identity_aliases(db, payload, conversation, action='review')
    if op in {'identity_rebuild_sync_scope', 'identity_rebuild_sync_status'}:
        keys = ('batch_id',) if op.endswith('_status') else ('candidate_id', 'target_id')
        if any(not payload.get(key) for key in keys):
            return {'success': False, 'error': '请提供 ' + '、'.join(keys)}, 'validation_failed', False
        scoped = {key: payload[key] for key in (*keys, 'project_id', 'current_user_id') if key in payload}
        return await _identity_rebuild_sync(db, scoped, conversation)
    if op == "check" and "candidate_id" in payload:
        candidate, _, error = await _candidate_tool_scope(db, payload, conversation)
        if error:
            return {"success": False, "error": error}, "failed", False
        blockers, _, snap, note = await _publish_precheck(
            db, project_id=candidate.project_id, candidate=candidate
        )
        return (
            {
                "success": True,
                "check_scope": "candidate",
                "candidate_id": candidate.id,
                "version": candidate.version,
                "candidate_status": candidate.status,
                "already_published": note == "already_published",
                "can_publish": not blockers and not note,
                "validation_pending": note == "check_on_publish",
                "validation_snapshot_id": snap.id if snap else None,
                "blocking_count": len(blockers),
                "blocking_items": blockers,
            },
            "completed",
            True,
        )
    if op == "check":
        from services.tools.adapters.ontology import (
            adapter_check_ontology_publish_readiness,
        )

        result, status, ok = await adapter_check_ontology_publish_readiness(
            db, payload=payload, conversation=conversation, session_id=session_id
        )
        result = dict(result)
        if "can_publish" in result:
            result["draft_checks_passed"] = result["can_publish"]
        return (
            {
                **result,
                "check_scope": "draft",
                "candidate_checked": False,
                "scope_note": "当前结论对应工作稿。查看已冻结的版本时请指定 candidate_id。",
            },
            status,
            ok,
        )
    if op == "list":
        return await adapter_list_ontology_release_candidates(
            db, payload=payload, conversation=conversation, session_id=session_id
        )
    return (
        {
            "success": False,
            "error": (
                f"未知发布查询操作 {op}。请从工具契约的 op 列表选择动作。"
                "创建或重新校验候选用 manage_ontology_release_write，正式发布用 publish_ontology_version。"
            ),
        },
        "failed",
        False,
    )


async def adapter_manage_ontology_release_write(
    db, *, payload, conversation=None, session_id: str = ""
):
    """本体发布写面统一入口（合并 create / refresh）。"""

    action = str(payload.get("action") or "").strip().lower()
    inner_payload = payload.get("payload")
    if isinstance(inner_payload, dict):
        inner = dict(inner_payload)
    else:
        inner = {k: v for k, v in payload.items() if k != "action"}
    # Scope and actor always come from the trusted outer call or conversation.
    trusted_project = _project_id(payload, conversation)
    if (action in {"create", "refresh", "prepare_preview"} and inner.get("project_id") is not None
            and trusted_project is not None and str(inner["project_id"]) != str(trusted_project)):
        return {"success": False, "error": "不能跨项目读取或修改发布候选。"}, "failed", False
    for key in ("project_id", "current_user_id"):
        inner.pop(key, None)
        if key in payload:
            inner[key] = payload[key]
    identity_parameters = {
        'accept_identity_rebuild': (('ontology_id', 'expected_effect'), ('candidate_id',)),
        'analyze_identity_aliases': (('candidate_id',), ()),
        'approve_identity_aliases': (('migration_id', 'expected_effect'), ()),
        'prepare_identity_rebuild_target': (('candidate_id', 'source_target_id'), ()),
        'start_identity_rebuild_sync': (('candidate_id', 'target_id', 'expected_effect'), ()),
    }
    if action in identity_parameters:
        required, optional = identity_parameters[action]
        missing = [key for key in required if not inner.get(key)]
        if missing:
            return {'success': False, 'code': 'missing_parameters', 'fields': missing,
                    'error': '缺少当前操作的必填参数。'}, 'validation_failed', False
        # 授权主体和项目来自网关上下文，内层业务参数不能覆盖。
        identity_payload = {key: inner[key] for key in (*required, *optional) if key in inner}
        for key in ('project_id', 'current_user_id'):
            if payload.get(key) is not None:
                identity_payload[key] = payload[key]
        if action == 'accept_identity_rebuild':
            return await _identity_rebuild(db, identity_payload, conversation, confirm=True, session_id=session_id)
        if action == 'prepare_identity_rebuild_target':
            return await _identity_rebuild_sync(db, identity_payload, conversation, prepare=True)
        if action == 'start_identity_rebuild_sync':
            return await _identity_rebuild_sync(db, identity_payload, conversation, start=True, session_id=session_id)
        return await _identity_aliases(db, identity_payload, conversation,
                                       action='analyze' if action == 'analyze_identity_aliases' else 'approve',
                                       session_id=session_id)
    if action == "create":
        return await adapter_create_ontology_release_candidate(
            db, payload=inner, conversation=conversation, session_id=session_id
        )
    if action == "prepare_preview":
        return await _prepare_candidate_preview(db, inner, conversation)
    if action == "refresh":
        return await adapter_refresh_ontology_release_validation(
            db, payload=inner, conversation=conversation, session_id=session_id
        )
    return (
        {
            "success": False,
            "error": (
                f"未知发布写入操作 {action}。请从工具契约的 action 列表选择。正式发布用 publish_ontology_version。"
            ),
        },
        "failed",
        False,
    )
