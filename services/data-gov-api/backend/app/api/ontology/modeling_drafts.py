"""本体建模草稿 REST：声明式草稿的保存 / 读取 / 编译预览 / 落库 / 作废。

口径见 `docs/architecture/2026-10-01-建模草稿与编译器口径.md`。

- 草稿体就是手动建模画布的 payload（`objects` / `domains` / `include_relationships` / `scope_hash`）；
- `preview` 只读：结构诊断（带 path）+ 计划 + 与当前本体的 diff；
- `apply` 才落库，走 `commit_canvas_modeling`——建模范围门禁、本体锁定、写门禁一律照过；
- **默认不做静默裁剪**：有被跳过/被裁掉的项时 apply 会拒绝，除非显式 `allow_skips=true`。
"""

from __future__ import annotations

from typing import Any, Mapping

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.gewu_session import session_draft_key, verify_session_ref
from app.schemas_base import BaseResponse

from ._common import verify_project_access
from services.ontology_modeling_draft import (
    apply_draft,
    compile_draft,
    discard_draft,
    generate_draft_from_tables,
    list_drafts,
    read_draft,
    save_draft,
)

router = APIRouter()


class DraftSaveRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    ontology_id: int = Field(default=0, ge=0)
    # 逻辑键：同一个 draft_key 反复保存视为同一份草稿的修订（revision 递增）
    draft_key: str = Field(default="modeling-draft")
    title: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    # 默认段内合并（分轮补对象不会抹掉前面的）；replace=true 整份重写
    merge: bool = True
    replace: bool = False
    # 乐观并发（CAS）：>0 时要求草稿当前 revision 与它一致，不一致直接拒（409）。
    # 默认 0 = 不校验，既有调用方行为不变（向后兼容）。
    expected_revision: int = Field(default=0, ge=0)


class DraftRefRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    ontology_id: int = Field(default=0, ge=0)
    draft_id: int = Field(default=0, ge=0)
    draft_key: str = ""


class DraftApplyRequest(DraftRefRequest):
    expected_effect: str | None = None
    identity_decision: str | None = None
    identity_decision_ref: str | None = None
    # 显式接受"有属性会被跳过 / 来源表在范围外"的裁剪（默认不接受）
    allow_skips: bool = False


class DraftGenerateRequest(BaseModel):
    """确定性生成草稿：把"该机械直映的表"直接写成草稿对象（零 LLM）。"""

    project_id: int = Field(..., ge=1)
    ontology_id: int = Field(default=0, ge=0)
    draft_key: str = Field(default="modeling-draft")
    title: str = ""
    # 不传表名时先跑前置扫描，按 dispositions 挑表
    table_names: list[str] = Field(default_factory=list)
    datasource_ids: list[int] = Field(default_factory=list)
    dispositions: list[str] = Field(default_factory=lambda: ["mechanical_direct"])
    domain: str = ""
    # 默认带上系统字段（字段全量覆盖）；关掉时被排除的字段会如实回报
    include_system_fields: bool = True
    max_tables: int = Field(default=20, ge=0)


@router.get(
    "/{ontology_id}/modeling-drafts",
    response_model=BaseResponse,
)
async def get_modeling_drafts(
    ontology_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出该本体的建模草稿（不含正文）。"""
    await verify_project_access(project_id, current_user, db)
    drafts = await list_drafts(db, ontology_id=int(ontology_id), project_id=project_id)
    drafts = [d for d in drafts if not session_draft_key(d.get("draft_key")) or d.get("created_by") == current_user.id]
    return BaseResponse.ok(
        message="建模草稿已查询",
        data={"drafts": drafts, "draft_count": len(drafts)},
    )


@router.post(
    "/{ontology_id}/modeling-drafts",
    response_model=BaseResponse,
)
async def save_modeling_draft(
    ontology_id: int,
    request: DraftSaveRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """保存一批建模意图（一次可写一整批；默认按对象/域键段内合并）。

    `expected_revision > 0` 时走**乐观并发**：草稿当前 revision 与它不一致就拒绝落库
    （409，并把服务端当前 revision 一起返回，调用方据此重读合并后再试）。
    典型场景：画布边界面板与「建模决策清单」写同一份 `payload.decisions`
    （该键在后端是整键覆盖），没有 CAS 时后写会把先写的裁决整片抹掉。
    """
    await verify_project_access(request.project_id, current_user, db)
    if session_draft_key(request.draft_key):
        return BaseResponse.fail(code=403, message="不能用手动画布覆盖隔离会话数据")
    data = await save_draft(
        db,
        project_id=request.project_id,
        ontology_id=int(ontology_id or request.ontology_id or 0),
        draft_key=request.draft_key,
        payload=request.payload,
        title=request.title,
        user_id=current_user.id,
        merge=request.merge,
        replace=request.replace,
        expected_revision=int(request.expected_revision or 0),
    )
    if data.get("conflict"):
        # 可修复的冲突：明确告诉调用方"你手上的版本过期了"，并**带上当前草稿**
        # （用 BaseResponse 直接构造而不是 fail()：fail() 会把 data 丢掉，调用方就
        #  拿不到当前 revision 与内容，只能再发一次请求；这里一次给全）
        return BaseResponse(
            code=409,
            message=(
                f"草稿已被其他入口更新（当前 revision {data['draft']['revision']}，"
                f"你提交的是 {request.expected_revision}）：请重读后合并再保存"
            ),
            data=data,
        )
    return BaseResponse.ok(message=f"草稿已保存（revision {data['draft']['revision']}）", data=data)


@router.post(
    "/{ontology_id}/modeling-drafts/generate",
    response_model=BaseResponse,
)
async def generate_modeling_draft(
    ontology_id: int,
    request: DraftGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确定性生成草稿（零 LLM）：把该机械直映的表直接写成草稿对象，段内合并进草稿。"""
    await verify_project_access(request.project_id, current_user, db)
    if session_draft_key(request.draft_key):
        return BaseResponse.fail(code=400, message="此标识保留给隔离会话，不能生成画布草稿")
    data = await generate_draft_from_tables(
        db,
        project_id=request.project_id,
        ontology_id=int(ontology_id or request.ontology_id or 0),
        user_id=current_user.id,
        draft_key=request.draft_key,
        title=request.title,
        table_names=request.table_names,
        datasource_ids=request.datasource_ids,
        dispositions=request.dispositions,
        domain=request.domain,
        include_system_fields=bool(request.include_system_fields),
        max_tables=int(request.max_tables or 0),
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("error") or "生成草稿失败")
    summary = data.get("summary") or {}
    return BaseResponse.ok(
        message=f"已生成 {summary.get('table_count', 0)} 个对象草稿（{summary.get('attribute_count', 0)} 个属性）",
        data=data,
    )


class PrescanRequest(BaseModel):
    """建模前置扫描（只读，零 LLM）：给 UI 的"从哪下手"报告。"""

    project_id: int = Field(..., ge=1)
    datasource_ids: list[int] = Field(default_factory=list)
    max_tables: int = Field(default=0, ge=0)


class ModelingDecisionsRequest(PrescanRequest):
    """建模决策清单（只读）：在扫描判据之上，可选并入**第二个生产者**——画布 AI 建议。"""

    # 并入画布 AI 建议（受控 LLM，走 manual_canvas_advice 的指纹缓存）
    include_advice: bool = False
    # 默认**只读缓存**（不烧模型）：没有缓存就如实回报 available=false，让用户显式点一下再花钱
    force_advice: bool = False


@router.post(
    "/modeling-prescan",
    response_model=BaseResponse,
)
async def modeling_prescan(
    request: PrescanRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """建模前置扫描：排除候选（只提案）、结构异常、可机械直映与需要判断的表。只读。"""
    await verify_project_access(request.project_id, current_user, db)
    from services.modeling_prescan import run_prescan

    data = await run_prescan(
        db,
        project_id=request.project_id,
        datasource_ids=request.datasource_ids,
        max_tables=request.max_tables,
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("error") or "扫描失败")
    summary = data.get("summary") or {}
    return BaseResponse.ok(
        message=(
            f"扫描完成：{summary.get('table_count', 0)} 张表，"
            f"可机械直映 {summary.get('mechanical_ready_count', 0)} 张，"
            f"需判断 {summary.get('needs_ai_count', 0)} 张"
        ),
        data=data,
    )


@router.post(
    "/modeling-decisions",
    response_model=BaseResponse,
)
async def modeling_decisions(
    request: ModelingDecisionsRequest,
    ontology_id: int = 0,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """建模决策清单（读）：扫描判据 + 已定稿的裁决（+ 可选的画布 AI 建议），按 target 合并后返回。

    契约见 `services/modeling_decisions.py`：一份清单、两个生产者（扫描 / 画布 AI 建议）、
    一个裁决面。裁决结果落在草稿 payload 的 `decisions` 键上（**不新增表**），
    定稿的 `core_object` 由草稿侧折成写门禁要的 `object_decisions`。

    **合并顺序 = 优先级**：人的裁决 → 扫描判据 → AI 建议。理由是三者可信度不同源：
    人的裁决是拍板；扫描是确定性的、每次现算；AI 建议可能来自缓存（甚至可能是上一版结构算的），
    所以它只在"扫描没给出结论"的位置补边界（典型就是扫描留空的那 23 张表）。
    三家证据都留在同一条里，冲突由人在面板上裁决——不替人做暗中取舍。

    AI 建议是**可选**的：默认只读指纹缓存（不烧模型）；缓存为空就如实回报 `advice.available=false`，
    由用户显式点「AI 建议」再生成。建议生成失败**不影响**清单本身（扫描结果照样返回）。
    """
    await verify_project_access(request.project_id, current_user, db)
    from services.modeling_decisions import (
        advice_payload_from_result,
        build_decision_list,
        decisions_from_advice,
        merge_decision_lists,
        persisted_decisions_from_draft,
    )
    from services.modeling_prescan import run_prescan
    from services.ontology_modeling_draft import resolve_draft_ontology_id

    scan = await run_prescan(
        db,
        project_id=request.project_id,
        datasource_ids=request.datasource_ids,
        max_tables=request.max_tables,
    )
    if scan.get("success") is False:
        return BaseResponse.fail(code=400, message=scan.get("error") or "扫描失败")

    scan_list = build_decision_list(scan)
    persisted: list[Any] = []
    resolved_ontology_id = await resolve_draft_ontology_id(
        db,
        project_id=int(request.project_id),
        ontology_id=int(ontology_id or 0),
    )
    if resolved_ontology_id:
        draft = await read_draft(db, ontology_id=int(resolved_ontology_id), draft_key="modeling-draft")
        # 已丢弃的草稿不当裁决用（`_find_draft` 不过滤 status，discard 只改状态、正文还在）：
        # 否则用户「丢弃草稿」之后，清单会继续按一份作废稿显示接受/拒绝状态。
        persisted = persisted_decisions_from_draft(draft)

    advice_list: list[dict[str, Any]] = []
    advice_meta: dict[str, Any] = {"included": bool(request.include_advice), "available": False}
    if request.include_advice:
        from services.manual_canvas_advice import advise_manual_canvas

        advice_data = await advise_manual_canvas(
            db,
            project_id=int(request.project_id),
            datasource_ids=[int(item) for item in request.datasource_ids if int(item or 0) > 0],
            force=bool(request.force_advice),
            # 不强制就不生成：缓存优先，避免"看一眼清单"变成一次模型调用
            allow_generate=bool(request.force_advice),
        )
        # ⚠️ 建议正文在返回值的**顶层**（没有 `advice` 这层壳），用显式投影取，别猜形状
        advice = advice_payload_from_result(advice_data)
        if advice:
            advice_list = decisions_from_advice(advice)["decisions"]
        advice_meta = {
            "included": True,
            "available": bool(advice_list),
            "cached": bool(advice_data.get("cached")),
            "generated": bool(request.force_advice) and advice_data.get("success") is not False,
            # 建议失败**不影响**清单：把原因与"下一步"如实带给界面（截断 vs 乱写 JSON 处置不同）
            "error": str(advice_data.get("error") or ""),
            "error_code": str(advice_data.get("error_code") or ""),
            # 建议自己的 summary（分批时带 chunk_count / failed_chunk_count）：**部分失败也要看得见**，
            # 否则"只合进来 13 条"会被误读成模型没给建议，而实际是 4 批里挂了几批
            "summary": advice_data.get("summary") or {},
            "decision_count": len(advice_list),
        }

    # 已裁决的排前面（merge 的边界决策"先到先得"），其次扫描，最后建议（顺序即优先级，见 docstring）
    merged = merge_decision_lists(persisted, scan_list["decisions"], advice_list)
    message = f"决策清单已就绪：{merged['summary']['decision_count']} 条"
    if advice_meta.get("included"):
        message += (
            f"（含 AI 建议 {advice_meta.get('decision_count') or 0} 条）"
            if advice_meta.get("available")
            else "（未取到 AI 建议缓存）"
        )
    return BaseResponse.ok(
        message=message,
        data={
            "engine": merged["engine"],
            "decisions": merged["decisions"],
            "summary": merged["summary"],
            "scan_summary": scan.get("summary") or {},
            "advice": advice_meta,
            "ontology_id": resolved_ontology_id,
        },
    )


@router.post(
    "/{ontology_id}/modeling-drafts/read",
    response_model=BaseResponse,
)
async def read_modeling_draft(
    ontology_id: int,
    request: DraftRefRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读回草稿正文与最近一次编译结论。"""
    await verify_project_access(request.project_id, current_user, db)
    await verify_session_ref(db, request, ontology_id, current_user.id)
    data = await read_draft(
        db,
        ontology_id=int(ontology_id or request.ontology_id or 0),
        draft_id=request.draft_id,
        draft_key=request.draft_key,
        project_id=request.project_id,
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=404, message=data.get("error") or "草稿不存在")
    return BaseResponse.ok(message="草稿已读取", data=data)


@router.post(
    "/{ontology_id}/modeling-drafts/preview",
    response_model=BaseResponse,
)
async def preview_modeling_draft(
    ontology_id: int,
    request: DraftRefRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """编译预览（只读）：诊断 + 将新增/修改什么 + 与当前本体的 diff。"""
    await verify_project_access(request.project_id, current_user, db)
    session = await verify_session_ref(db, request, ontology_id, current_user.id)
    data = await compile_draft(
        db,
        project_id=request.project_id,
        ontology_id=int(ontology_id or request.ontology_id or 0),
        draft_id=request.draft_id,
        draft_key=request.draft_key,
        record_preview=not session,
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=404, message=data.get("error") or "草稿不存在")
    message = (
        "草稿可以落库"
        if data.get("apply_ready")
        else f"草稿还不能落库：{len(data.get('errors') or [])} 处错误、{len(data.get('warnings') or [])} 处会被裁剪"
    )
    return BaseResponse.ok(message=message, data=data)


@router.post(
    "/{ontology_id}/modeling-drafts/apply",
    response_model=BaseResponse,
)
async def apply_modeling_draft(
    ontology_id: int,
    request: DraftApplyRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """编译通过后落库（复用画布确定性写入：范围门禁、本体锁定、写后收尾）。"""
    from ._common import _ensure_global_ontology_edit
    from .identity_edit_confirmation import require_identity_edit

    await verify_project_access(request.project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, request.project_id)
    if await verify_session_ref(db, request, ontology_id, current_user.id):
        return BaseResponse.fail(code=403, message="隔离会话数据不能通过手动画布写入本体")
    data = await apply_draft(
        db,
        project_id=request.project_id,
        ontology_id=int(ontology_id or request.ontology_id or 0),
        user_id=current_user.id,
        draft_id=request.draft_id,
        draft_key=request.draft_key,
        allow_skips=bool(request.allow_skips),
        expected_effect=request.expected_effect,
        confirm_identity=lambda feedback: require_identity_edit(feedback, request.project_id, current_user.id, request),
    )
    if data.get("success") is False:
        # 编译/门禁拒绝是"可修复的拒绝"：把 errors 一并返回，frontend / AI 都按 path 改草稿
        return BaseResponse.fail(code=400, message=data.get("error") or "草稿落库失败")
    return BaseResponse.ok(message=data.get("message") or "已按草稿写入本体", data=data)


@router.post(
    "/{ontology_id}/modeling-drafts/discard",
    response_model=BaseResponse,
)
async def discard_modeling_draft(
    ontology_id: int,
    request: DraftRefRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """作废草稿（只改状态，不删行：留痕）。"""
    await verify_project_access(request.project_id, current_user, db)
    await verify_session_ref(db, request, ontology_id, current_user.id)
    data = await discard_draft(
        db,
        ontology_id=int(ontology_id or request.ontology_id or 0),
        draft_id=int(request.draft_id or 0),
        draft_key=request.draft_key,
        project_id=request.project_id,
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=404, message=data.get("error") or "草稿不存在")
    return BaseResponse.ok(message="草稿已作废", data=data)
