"""文件接入确定性流水线服务（Phase 1）。

固定步骤拓扑（不再经过 Harness 编排）：

1. parse_workbook        有界流式解析工作簿，生成每个 Sheet 的采样快照与分类材料
2. classify_sheets       Sheet 角色分类（业务数据/辅助说明），检测表头位置；歧义时暂停确认
3. write_structure       按确认布局写入表结构（复用 analyze_structure 确定性执行器）
4. materialize_rows      提交后台全量文件行物化任务；问题行自动排除并如实报告
5. translate_semantics   回读表/字段业务语义名称，记录翻译覆盖情况
6. analyze_relationships 值重叠线索扫描 + 语义分析 + 受控样本核验；候选待用户确认，不自动写入
7. identify_primary_keys 身份键候选识别；用户确认后写入业务键配置
8. finalize_verify       回读 Schema 与物化状态，校验接入契约字段完整性（消灭「缺少字段」类假完成）

模板化（template）模式用确定性步骤序列，无 AI、无决策暂停：
parse_workbook → validate_template_format → write_structure_template → materialize_rows
→ scan_relationship_clues → finalize_verify。其中 scan_relationship_clues 只跑
确定性值重叠扫描（不启用语义召回），保证多表项目在建模前就有可回读的关系线索。

决策协议（复用 Harness ask 契约 + HumanReviewTask）：
- 步骤需要用户确定时抛 :class:`OnboardingDecisionPause`，runner 把决策落为
  HumanReviewTask（review_type=file_onboarding_<kind>），job 暂停为
  awaiting_decision；
- 回答经 ``normalize_ask_answer`` 校验后写入 result_payload，runner 从断点
  （job.step_index 不变）重新执行当前步骤并消费答案；
- 关闭页面不丢决策：决策记录与 job 均可回读，任意项目成员可回答。

执行模型：API 层通过 FastAPI BackgroundTasks 调用 :func:`run_onboarding_job`；
runner 自开会话、每步落库，进程重启后可从 job 行恢复（重试/回答都会重新拉起）。
"""
from __future__ import annotations

import asyncio
import copy
import itertools
import json
import logging
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models import DataSource, HumanReviewTask, TableSchema
from app.models.file_onboarding import FileOnboardingJob
from app.time_utils import utc_now, utc_now_iso

logger = logging.getLogger(__name__)

# ── 状态常量 ─────────────────────────────────────────────────────────────
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_AWAITING_DECISION = "awaiting_decision"
STATUS_PAUSED = "paused"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

ACTIVE_STATUSES = {STATUS_QUEUED, STATUS_RUNNING, STATUS_AWAITING_DECISION, STATUS_PAUSED}

STEP_PENDING = "pending"
STEP_RUNNING = "running"
STEP_COMPLETED = "completed"
STEP_FAILED = "failed"
STEP_AWAITING = "awaiting_decision"

# 决策类型：对应 HumanReviewTask.review_type = file_onboarding_<kind>
# 行准入（row_admission）决策类型已于 2026-10-14（S6）删除：合格行照常入库，
# 问题行一律自动排除并如实报告，不再产生用户确认。
DECISION_SHEET_LAYOUT = "sheet_layout"
DECISION_INGESTION_PLAN = "ingestion_plan"
DECISION_PRIMARY_KEY = "primary_key_confirm"
DECISION_RELATIONSHIP = "relationship_confirm"

# 文件型数据源类型（与数据接入的文件源口径一致）
FILE_DATASOURCE_TYPES = {"excel", "csv", "json", "parquet", "tsv", "sql"}

# 单字段主键候选名称模式：独立 id/uuid/guid/pk，或 _id/_no/_code/_key/_uuid 下划线后缀，
# 或 CamelCase 的 ID/No/Code/Key/Uuid 后缀（如 DialogueID / CustomerCode）。
# 只用名称模式做候选过滤，全量唯一非空才是真正身份依据；英文单词 said/paid/rapid 这类
# 误命中会被唯一性检查自然淘汰。
IDENTITY_NAME_PATTERN = re.compile(
    r"^(id|uuid|guid|pk)$|(_|[a-z])(id|no|code|key|uuid)$",
    re.IGNORECASE,
)

# 结构写入契约必填字段：与 analyze_structure 的返回契约一致，
# 缺失时按失败处理，避免 Harness 会话中反复出现的「执行结果不完整」类假完成
STRUCTURE_CONTRACT_FIELDS = (
    "tables_total",
    "tables",
    "storage_mode",
    "schema_recognition_report",
)


def _steps_with_running_reset(
    steps: List[Dict[str, Any]] | None,
    *,
    final_status: str,
    error: str | None = None,
) -> List[Dict[str, Any]]:
    """把「正在执行」的步骤重置为终态，避免暂停/取消后前端步骤一直转圈。

    running 步骤在暂停时改为 pending（等待恢复），取消时改为 failed（已取消）。
    """
    normalized: List[Dict[str, Any]] = []
    for step in list(steps or []):
        if not isinstance(step, dict):
            normalized.append(step)
            continue
        item = dict(step)
        if item.get("status") == STEP_RUNNING:
            item["status"] = final_status
            if error:
                item["error"] = error
        normalized.append(item)
    return normalized


STEP_DEFINITIONS: List[Dict[str, str]] = [
    {"key": "parse_workbook", "label": "解析工作簿",
     "description": "有界流式读取文件，生成每个 Sheet 的采样快照与角色分类材料"},
    {"key": "build_ingestion_plan", "label": "接入计划",
     "description": "AI 预分析生成 Sheet/字段/主键接入计划，供用户可视化确认或微调；可一键采用 AI 草稿"},
    {"key": "classify_sheets", "label": "Sheet 分类",
     "description": "按确认的接入计划落 Sheet 角色与表头布局；无计划时回退自动分类"},
    {"key": "write_structure", "label": "结构写入",
     "description": "按确认的布局写入表结构（表头行、数据起始行、来源字段）"},
    {"key": "materialize_rows", "label": "数据行入库",
     "description": "提交后台全量文件行入库任务；问题行自动排除并在结果里列出"},
    {"key": "translate_semantics", "label": "语义翻译",
     "description": "回读表/字段的业务语义名称，记录翻译覆盖情况"},
    {"key": "analyze_relationships", "label": "关系识别",
     "description": "值重叠线索扫描 + 语义分析 + 受控样本核验；候选待用户确认"},
    {"key": "identify_primary_keys", "label": "主键识别",
     "description": "身份键候选识别；确认后写入业务键配置，不自动应用"},
    {"key": "finalize_verify", "label": "完成校验",
     "description": "回读 Schema 与数据状态，校验接入契约字段完整性"},
]

STEP_KEYS = [item["key"] for item in STEP_DEFINITIONS]

# 接入模式：ai_assisted（AI 辅助，默认）/ template（模板化确定性，无 AI、无决策暂停）
MODE_AI_ASSISTED = "ai_assisted"
MODE_TEMPLATE = "template"

# 模板化确定性接入的固定步骤（无 AI 步骤、无决策暂停）：
# 解析工作簿 → 格式校验 → 确定性写结构（含主外键）→ 行物化 → 完成校验
TEMPLATE_STEP_DEFINITIONS: List[Dict[str, str]] = [
    {"key": "parse_workbook", "label": "解析工作簿",
     "description": "有界流式读取模板文件，生成每个 Sheet 的采样快照"},
    {"key": "validate_template_format", "label": "格式校验",
     "description": "校验表头、字段名、类型行与主键/外键引用；格式错误直接失败并回显问题"},
    {"key": "write_structure_template", "label": "结构写入",
     "description": "按模板确定性布局写入表结构（含主键/外键），无 AI 语义翻译"},
    {"key": "materialize_rows", "label": "数据行入库",
     "description": "提交后台全量文件行入库任务；问题行自动排除并在结果里列出"},
    {"key": "scan_relationship_clues", "label": "表间关系线索扫描",
     "description": "对项目内结构化表做有界采样，落库确定性值重叠关系线索；不启用语义召回、不写本体关系"},
    {"key": "finalize_verify", "label": "完成校验",
     "description": "回读 Schema 与数据状态，校验接入契约字段完整性"},
]
TEMPLATE_STEP_KEYS = [item["key"] for item in TEMPLATE_STEP_DEFINITIONS]
# 步骤键 → 展示名/说明：runner 在步骤拓扑变更后恢复旧 job 时按此重建槽位，
# 避免用上一版拓扑的 key/label 渲染当前步骤（显示错位）。
STEP_LABELS = {
    item["key"]: item["label"]
    for item in [*STEP_DEFINITIONS, *TEMPLATE_STEP_DEFINITIONS]
}
STEP_DESCRIPTIONS = {
    item["key"]: item["description"]
    for item in [*STEP_DEFINITIONS, *TEMPLATE_STEP_DEFINITIONS]
}
AUXILIARY_ROLE_LABELS = {
    "field_dictionary": "字段字典",
    "table_catalog": "表目录",
    "relationship_evidence": "关系说明",
    "question_evidence": "问题说明",
}


class OnboardingDecisionPause(Exception):
    """步骤需要用户确定：携带 ask 契约问题列表与依据快照。"""

    def __init__(
        self,
        *,
        kind: str,
        questions: List[Dict[str, Any]],
        evidence: Dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"onboarding decision required: {kind}")
        self.kind = kind
        self.questions = questions
        self.evidence = dict(evidence or {})


class OnboardingError(Exception):
    """流水线可重试错误：步骤失败、job 进入 failed，可整体重试当前步骤。"""


def _now_iso() -> str:
    return utc_now_iso()


# ── 阶段进度（phase / current / total）────────────────────────────────────
# 为什么要做：模板接入的「解析工作簿」「写入表结构」在多表文件上会持续几十秒到数分钟，
# 前端此前只能看到「步骤 running」，不知道进行到第几个 Sheet/表。这里把细粒度阶段
# 进度写进 job.steps[i].progress，GET /jobs/{id} 一并返回（serialize_onboarding_job
# 还会把当前步骤的 phase/current/total 提到顶层），前端无需新接口即可显示
# 「解析到第 N/100 张表」。
_PROGRESS_STEPS = frozenset({"parse_workbook", "write_structure_template", "write_structure"})

_PHASE_LABELS = {
    "read_workbook": "读取工作簿",
    "read_snapshots": "生成 Sheet 快照",
    "build_layout_plan": "解析模板布局",
    "persist_structure": "写入表结构与字段",
}


async def _write_step_progress(
    job_id: str,
    step_key: str,
    payload: Dict[str, Any],
) -> None:
    """把阶段进度写进 job.steps[i].progress（独立会话，终态优先）。

    为什么用独立会话：runner 在步骤执行期间不持有未提交事务（每步开始前已 commit），
    若为了进度用主 db 会话中途 commit，会把该步骤已产出的 checkpoint/result 提前落库，
    改变断点恢复语义。独立会话只 UPDATE steps 列；步骤结束时 runner 用终态 steps
    整体覆盖，因此"终态优先"，进度字段不会污染终态。
    """
    try:
        async with AsyncSessionLocal() as progress_db:
            row = (
                await progress_db.execute(
                    select(FileOnboardingJob).where(FileOnboardingJob.job_id == job_id)
                )
            ).scalar_one_or_none()
            if row is None:
                return
            steps = copy.deepcopy(row.steps or [])
            for item in steps:
                if isinstance(item, dict) and str(item.get("key") or "") == step_key:
                    item["progress"] = _json_safe(payload)
                    break
            else:
                return
            row.steps = steps
            await progress_db.commit()
    except Exception:  # 进度写失败绝不能影响主流程
        logger.warning(
            "file onboarding progress write failed job=%s step=%s",
            job_id,
            step_key,
            exc_info=True,
        )


def _make_progress_reporter(job_id: str, step_key: str):
    """构造带节流的 async 进度上报器：阶段变化立即写，同阶段最多 1.5s 写一次。"""
    state: Dict[str, Any] = {"last_write": 0.0, "last_phase": None}

    async def report(payload: Dict[str, Any]) -> None:
        phase = str(payload.get("phase") or "")
        now = time.monotonic()
        if phase == state["last_phase"] and now - float(state["last_write"] or 0.0) < 1.5:
            return
        state["last_phase"] = phase
        state["last_write"] = now
        await _write_step_progress(job_id, step_key, payload)

    return report


# ── 工作簿/表格文件读取（自带快照读取：structure_semantic_material 的公开材料不含
#    preview_rows，布局检测需要原始采样行；后续该模块暴露快照 API 后再收敛） ──
def _read_workbook_snapshots(
    file_path: str,
    *,
    sample_limit: int = 2000,
    csv_sheet_name: str | None = None,
    include_material: bool = True,
    on_progress: Any = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Return (snapshots, material) for an Excel workbook / CSV/TSV / SQL dump with bounded reads.

    ``include_material=False`` 时跳过结构语义材料分类（``load_excel_semantic_material``，
    大文件可能耗时数十秒），只做有界流式读取补出 ``preview_rows``。模板确定性接入的
    格式预检/布局解析不需要 Sheet 角色分类，走该快路径。

    ``on_progress(phase, current, total, sheet_name)``：逐 Sheet 进度回调（同步函数，
    由调用方决定如何落地；模板接入在 runner 里跨线程投递到异步进度写库）。
    """
    from pathlib import Path

    from services.structure_semantic_material import (
        load_excel_semantic_material,
        read_csv_snapshots,
        read_sql_snapshots,
    )

    def _report(phase: str, current: int, total: int, sheet_name: Any = None) -> None:
        if on_progress is None:
            return
        try:
            on_progress(phase, int(current), int(total), str(sheet_name or ""))
        except Exception:  # 进度回调失败不影响解析
            logger.debug("workbook progress callback failed", exc_info=True)

    def _material_callback(index: int, total: int, sheet_name: Any = None) -> None:
        # 语义材料读取阶段逐 Sheet 上报：模板接入里这一步占解析耗时的大头
        _report("read_workbook", index, total, sheet_name)

    path = Path(file_path)
    suffix = path.suffix.casefold()
    material: Dict[str, Any] = {"sheets": []}
    if suffix == ".sql":
        # SQL dump：每张表一个 Sheet，直接读成有界快照
        snapshots = read_sql_snapshots(path, sample_limit)
        if include_material:
            material = load_excel_semantic_material(
                str(path), max_rows=sample_limit, on_sheet=_material_callback
            )
        _report("read_snapshots", len(snapshots), len(snapshots))
    elif suffix in {".csv", ".tsv"}:
        # CSV/TSV 是单表文件：整文件即一个 Sheet，直接读成有界快照
        snapshots = read_csv_snapshots(path, sample_limit, sheet_name=csv_sheet_name)
        if include_material:
            material = load_excel_semantic_material(
                str(path),
                max_rows=sample_limit,
                csv_sheet_name=csv_sheet_name,
                on_sheet=_material_callback,
            )
        _report("read_snapshots", len(snapshots), len(snapshots))
    elif suffix in {".xlsx", ".xlsm", ".xls"}:
        if include_material:
            material = load_excel_semantic_material(
                str(path), max_rows=sample_limit, on_sheet=_material_callback
            )
        # material 不含 preview_rows；这里只做一次有界流式读取补出快照行
        snapshots: List[Dict[str, Any]] = []
        if suffix == ".xls":
            import pandas as pd

            workbook = pd.ExcelFile(path)
            try:
                total = len(workbook.sheet_names)
                for index, sheet_name in enumerate(workbook.sheet_names, start=1):
                    frame = pd.read_excel(path, sheet_name=sheet_name, header=None, nrows=sample_limit)
                    snapshots.append({
                        "sheet_name": sheet_name,
                        "preview_rows": [
                            [None if pd.isna(value) else value for value in row]
                            for row in frame.values.tolist()
                        ],
                    })
                    _report("read_snapshots", index, total, sheet_name)
            finally:
                close = getattr(workbook, "close", None)
                if callable(close):
                    close()
        else:
            from services.connectors.smart_excel import load_streaming_xlsx_workbook

            workbook = load_streaming_xlsx_workbook(str(path), data_only=True)
            try:
                total = len(workbook.sheetnames)
                for index, worksheet in enumerate(workbook.worksheets, start=1):
                    snapshots.append({
                        "sheet_name": worksheet.title,
                        "preview_rows": [
                            list(row)
                            for row in worksheet.iter_rows(
                                min_row=1, max_row=sample_limit, values_only=True
                            )
                        ],
                    })
                    _report("read_snapshots", index, total, worksheet.title)
            finally:
                workbook.close()
    else:
        raise OnboardingError(
            f"不支持的文件格式：{path.suffix or '未知'}，仅支持 Excel 工作簿、CSV 与 SQL dump 文件"
        )

    sheets_by_name = {
        str(item.get("sheet_name") or "").strip(): item
        for item in material.get("sheets") or []
    }
    if include_material:
        for snapshot in snapshots:
            sheet_material = sheets_by_name.get(str(snapshot.get("sheet_name") or "")) or {}
            snapshot["role"] = str(sheet_material.get("role") or "business_data")
            snapshot["include_as_table"] = bool(sheet_material.get("include_as_table", True))
    return snapshots, material


def _json_safe_cell(value: Any) -> Any:
    """把 Excel 采样值规整为 JSON 可序列化形态（日期/时间单元格转 ISO 文本）。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_json_safe_cell(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe_cell(item) for key, item in value.items()}
    return str(value)


def _json_safe(value: Any) -> Any:
    """防御性 JSON 规整：checkpoint/result/steps 落库前统一清洗。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return str(value)


# 接入计划 checkpoint 里 preview 单元格的字符截断上限（与 _snapshot_for_layout
# 对齐）。值达到该上限说明原始值更长，_infer_column_type 据此把长自由文本
# （对话原文/说明/备注）提示为 text，而不是被截断样本误判为 varchar。
_PREVIEW_CELL_CHAR_LIMIT = 200

# 预览快照的列数安全阀。**它不是"接入计划只取前 N 列"的理由**：历史实现写的是
# `row[:20]`，于是宽表的字段清单被悄悄截到 20 列——真机「固网终端测试数据-脱敏版.xlsx」
# 里 4 张宽表（33/49/57/49 列）合计会丢 **86 列**，而"一键采用 AI 草稿"正是默认动作。
# 这里放到足够宽（512）只挡病态宽表，正常宽表的字段清单保持完整。
_PREVIEW_COLUMN_LIMIT = 512


def _snapshot_for_layout(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Compact snapshot kept in checkpoint for layout detection / decisions."""
    rows = [list(row or []) for row in (snapshot.get("preview_rows") or [])]

    def _cell_text(cell: Any) -> str:
        # 空单元格必须序列化成**空串**：历史实现 `str(None)` 得到字面量 "None"，
        # 于是 9 列的表在接入计划里凭空多出 11 个名为 `None`/`None_2`… 的幽灵字段。
        safe = _json_safe_cell(cell)
        return "" if safe is None else str(safe)[:_PREVIEW_CELL_CHAR_LIMIT]

    return {
        "sheet_name": str(snapshot.get("sheet_name") or "").strip(),
        "role": str(snapshot.get("role") or "business_data"),
        "include_as_table": bool(snapshot.get("include_as_table", True)),
        "sampled_row_count": len(rows),
        # 表头检测窗口 80 行足够；单元格规整为 JSON 安全值并限制长度，
        # 避免日期单元格等原生类型破坏 checkpoint 序列化
        "preview_rows": [
            [_cell_text(cell) for cell in row[:_PREVIEW_COLUMN_LIMIT]]
            for row in rows[:80]
        ],
    }


def _preview_text(rows: List[List[Any]], limit: int = 8) -> str:
    lines = []
    for index, row in enumerate(rows[:limit]):
        cells = ["" if value is None else str(value) for value in row]
        cells = [cell if len(cell) <= 24 else f"{cell[:24]}…" for cell in cells]
        lines.append(f"第{index + 1}行: {' | '.join(cells[:10])}")
    return "\n".join(lines) or "（空 Sheet）"


# 运行中/排队任务无更新的最长时间（秒）：超过视为进程重启遗留的孤儿任务，重新拉起
STALE_JOB_SECONDS = 5 * 60

# 说明/README 类文档 Sheet 名称模式（不落业务表，作为语义材料）
DOCUMENT_SHEET_NAME_RE = re.compile(
    r"(readme|说明|简介|概述|目录|文档|指南|介绍|索引|帮助|help|guide|doc|备注|字典说明|字段说明|表说明|口径)",
    re.IGNORECASE,
)
# 无用 Sheet 名称模式：备份/临时/测试/草稿等，不落表也不参与语义材料
USELESS_SHEET_NAME_RE = re.compile(
    r"(备份|副本|临时|中间|草稿|测试|旧版|旧数据|废弃|待删|无用|删除|bak|backup|copy|temp|tmp|test|draft|deprecated|trash|scratch)",
    re.IGNORECASE,
)
_SENTENCE_HINT_RE = re.compile(r"[\u4e00-\u9fff]|[\s，。；、：?!,.;:：]")
_NUMERIC_CELL_RE = re.compile(r"^-?\d+(\.\d+)?%?$")


def _sheet_looks_document(rows: List[List[Any]]) -> bool:
    """按内容特征判断 Sheet 是否为说明文档而非业务数据表。

    保守阈值：列数 ≤2、几乎无数值单元格、且绝大多数非空单元格呈现
    句子化长文本（README/说明文档特征），避免误伤两列码表与字典表。
    """
    cells: List[str] = []
    columns = 0
    for row in rows or []:
        content = [
            str(cell).strip()
            for cell in row
            if cell is not None and str(cell).strip()
        ]
        columns = max(columns, len(content))
        cells.extend(content)
    if not cells:
        return False
    total = len(cells)
    long_text = sum(1 for cell in cells if len(cell) >= 20 and _SENTENCE_HINT_RE.search(cell))
    numeric = sum(1 for cell in cells if _NUMERIC_CELL_RE.match(cell))
    return (
        columns <= 2
        and numeric <= 1
        and long_text >= max(1, int(total * 0.7))
    )

# ── 通用工具 ─────────────────────────────────────────────────────────────
async def _load_job(db: AsyncSession, job_id: str) -> FileOnboardingJob | None:
    result = await db.execute(
        select(FileOnboardingJob).where(FileOnboardingJob.job_id == str(job_id))
    )
    return result.scalar_one_or_none()


async def _load_datasource(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> DataSource:
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == int(datasource_id),
            DataSource.project_id == int(project_id),
        )
    )
    datasource = result.scalar_one_or_none()
    if datasource is None:
        raise OnboardingError("数据源不存在或不属于当前项目")
    return datasource


async def _job_label(db: AsyncSession, job: FileOnboardingJob) -> str:
    """数据源展示名，用于日志与接入任务标题（job 模型无 label 字段）。

    回归 2026-09-11：曾有多处引用 job.label，但 FileOnboardingJob 没有 label 列，
    导致 finalize_verify 步骤 AttributeError。统一走本函数读取数据源名。
    """
    name = await db.scalar(
        select(DataSource.name).where(DataSource.id == int(job.datasource_id))
    )
    return str(name or "").strip()


def _resolved_file_path(datasource: DataSource) -> str:
    from pathlib import Path

    from services.file_storage import file_storage

    config = dict(datasource.config or {})
    configured = str(config.get("file_path") or config.get("object_key") or "").strip()
    if not configured:
        raise OnboardingError("数据源缺少文件路径配置，无法解析文件")
    path = Path(configured)
    if not path.is_absolute():
        path = file_storage.base_path / path
    if not path.is_file():
        raise OnboardingError(f"数据源文件不存在：{path}")
    return str(path)


def _governed_relationship_prompt(project_id: int) -> str:
    """从 Prompt 资产加载数据源关系语义分析的受治理提示词（与 Harness 同源）。"""
    from services.ai_runtime.asset_registry import AssetRegistry

    snapshot = AssetRegistry().snapshot_for_run(int(project_id))
    payload = snapshot.prompt_snapshot.load_payload("data_access.source_relationship_semantics")
    prompt = str(payload.get("system_prompt_template") or "").strip()
    if not prompt:
        raise OnboardingError("缺少数据源关系语义分析受治理提示词（data_access.source_relationship_semantics）")
    return prompt


async def _project_datasource_ids(db: AsyncSession, project_id: int) -> List[int]:
    """项目内全部数据源 ID（文件型与非文件型），用于跨数据源关系分析范围。"""
    result = await db.execute(
        select(DataSource.id).where(DataSource.project_id == int(project_id))
    )
    return [int(item) for item in result.scalars().all()]


async def _remove_existing_tables_for_sheets(
    db: AsyncSession,
    *,
    datasource_id: int,
    sheet_names: List[str],
) -> int:
    """清理历史上误建为业务表的无用 Sheet（表结构 + 物化行）。"""
    from sqlalchemy import delete as sa_delete

    from app.models import DatasourceRow

    lowered = {str(name or "").casefold() for name in sheet_names if str(name or "").strip()}
    if not lowered:
        return 0
    existing = (
        await db.execute(
            select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
        )
    ).scalars().all()
    removed = 0
    for table in existing:
        matches = (
            str(table.table_ref or "").casefold() in lowered
            or str(table.table_name or "").casefold() in lowered
        )
        if not matches:
            for column in table.columns or []:
                source_ref = column.get("source_ref") if isinstance(column, dict) else None
                if (
                    isinstance(source_ref, dict)
                    and str(source_ref.get("sheet_name") or "").casefold() in lowered
                ):
                    matches = True
                    break
        if not matches:
            continue
        await db.execute(
            sa_delete(DatasourceRow).where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == table.table_name,
            )
        )
        await db.delete(table)
        removed += 1
    await db.flush()
    return removed


_IDENTITY_FIELD_RE = IDENTITY_NAME_PATTERN
COMPOSITE_SEPARATOR = "\u0001"
# 事实/复核模型的表名与字段名列宽（见 20260838 迁移），超长的标识不能写库，
# 确定性拦截并计入摘要，而不是让数据库报错中断任务
FACT_NAME_LIMIT = 1024


def _compact_identifier(text: Any, limit: int = 24) -> str:
    """长标识（表名/字段名）压缩展示：保留首尾，中间省略，保证可辨识。

    只用于决策问题文案与选项标签；完整名称始终保留在契约值/依据中，
    不改变任何持久化标识。
    """
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    head = (limit - 3) * 3 // 4
    tail = (limit - 3) - head
    if tail <= 0:
        return text[:limit] + "…"
    return f"{text[:head]}…{text[-tail:]}"


def _endpoint_names_exceed_fact_limit(candidate: Dict[str, Any]) -> bool:
    """来源事实写库前的列宽校验：任一端点表名/字段名超过列宽即返回 True。"""
    for role in ("source", "target"):
        endpoint = candidate.get(role) if isinstance(candidate.get(role), dict) else {}
        for key in ("table_name", "field_name"):
            if len(str(endpoint.get(key) or "")) > FACT_NAME_LIMIT:
                return True
    return False


def _composite_key_fields(columns: List[Any]) -> List[str]:
    """组合键候选字段：身份模式字段优先；非身份字段仅保留非数值型，
    避免度量值（数量/级别等）巧合重叠产生噪声组合键，每表最多 5 个。"""
    def _is_numeric_type(column: Dict[str, Any]) -> bool:
        type_text = str(
            column.get("type") or column.get("data_type") or ""
        ).strip().lower()
        if not type_text:
            return False
        return (
            type_text
            in {"number", "real", "integer", "int", "bigint", "smallint",
                "tinyint", "decimal", "numeric", "float", "double"}
            or type_text.startswith(("int", "uint", "float", "double", "decimal", "numeric"))
        )

    fields: List[str] = []
    for column in columns:
        if not isinstance(column, dict):
            continue
        if column.get("synthetic") is True:
            continue  # 平台合成身份/连接字段不参与组合键探测
        name = str(column.get("name") or column.get("field_name") or "").strip()
        if not name or name in fields:
            continue
        if _IDENTITY_FIELD_RE.search(name):
            fields.append(name)
            continue
        if _is_numeric_type(column):
            continue  # 度量型数值字段不参与组合身份
        fields.append(name)
    return fields[:5]


def _row_composite_key(row: Dict[str, Any], fields: List[str]) -> str | None:
    """按字段顺序拼接组合键；任一字段缺失/为空返回 None。"""
    values: List[str] = []
    for field in fields:
        value = row.get(field)
        if value is None or str(value).strip() == "":
            return None
        text = str(value).strip()
        if len(text) > 64:
            return None
        values.append(text)
    return COMPOSITE_SEPARATOR.join(values)


async def _probe_composite_candidates(
    db: AsyncSession,
    *,
    datasource_id: int,
    tables_with_fields: Dict[str, List[Any]],
    skip_pairs: set,
    max_candidates: int = 10,
    max_per_pair: int = 2,
    sample_limit: int = 500,
) -> Tuple[List[Dict[str, Any]], bool]:
    """组合键关系候选探测（当前文件型数据源内，两/三字段组合）。

    确定性统计：目标表组合值样本唯一（无空值）且来源表组合值对目标表
    覆盖比例 ≥ 0.9 时提名为组合键关系候选。优化点：
    - 常规工作簿（≤25 张表）全表对扫描；超大规模按身份字段丰富度取前 120 对，
      命中候选上限即提前返回；
    - 每张表的样本行与组合键画像只加载/构建一次（跨表对复用）；
    - 先探测两字段组合，表对无候选时补测三字段组合；
    - 每个表对最多产出 max_per_pair 条（覆盖率优先），控制决策问题规模。
    行未物化时无法探测，返回 evidence_gap=True 由上层如实记录。
    """
    from app.models import DatasourceRow

    if len(tables_with_fields) < 2:
        return [], False
    row_total = int(
        await db.scalar(
            select(func.count(DatasourceRow.id)).where(
                DatasourceRow.datasource_id == int(datasource_id)
            )
        )
        or 0
    )
    if row_total == 0:
        return [], True

    async def _sample_rows(table_name: str) -> List[Dict[str, Any]]:
        result = await db.execute(
            select(DatasourceRow.row_data).where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == table_name,
                DatasourceRow.row_data.is_not(None),
            ).limit(sample_limit)
        )
        rows = [
            row_data
            for (row_data,) in result.all()
            if isinstance(row_data, dict)
        ]
        return rows

    def _build_keys(rows: List[Dict[str, Any]], combo: Tuple[str, ...]) -> Tuple[set, int]:
        keys: set = set()
        valid = 0
        for row in rows:
            key = _row_composite_key(row, list(combo))
            if key is None:
                continue
            valid += 1
            keys.add(key)
        return keys, valid

    def _pair_priority(table_name: str) -> int:
        fields = _composite_key_fields(tables_with_fields[table_name])
        return sum(1 for field in fields if _IDENTITY_FIELD_RE.search(field))

    async def _rows_for(table_name: str) -> List[Dict[str, Any]]:
        rows = rows_cache.get(table_name)
        if rows is None:
            rows = await _sample_rows(table_name)
            rows_cache[table_name] = rows
        return rows

    # 每张表的组合键画像（键集合/有效行数）只构建一次，跨表对复用；
    # 作为目标表时再按样本唯一性过滤
    profile_cache: Dict[
        str, Dict[int, List[Tuple[Tuple[str, ...], set, int]]]
    ] = {}

    def _profile(table_name: str, rows: List[Dict[str, Any]]) -> Dict[int, List[Tuple[Tuple[str, ...], set, int]]]:
        profile = profile_cache.get(table_name)
        if profile is not None:
            return profile
        fields = _composite_key_fields(tables_with_fields[table_name])
        profile = {2: [], 3: []}
        for size in (2, 3):
            for combo in itertools.combinations(fields, size):
                keys, valid = _build_keys(rows, combo)
                if valid < 2:
                    continue
                profile[size].append((combo, keys, valid))
        profile_cache[table_name] = profile
        return profile

    candidates: List[Dict[str, Any]] = []
    table_names = sorted(tables_with_fields.keys())
    rows_cache: Dict[str, List[Dict[str, Any]]] = {}
    ordered_pairs = sorted(
        itertools.combinations(table_names, 2),
        key=lambda pair: -(_pair_priority(pair[0]) + _pair_priority(pair[1])),
    )
    # 预算：常规工作簿（≤25 张表）全表对扫描，超大规模按身份丰富度取前 120 对；
    # 命中 max_candidates 即提前返回，排序使大规模场景优先探测有希望的表对
    pair_budget = len(ordered_pairs) if len(table_names) <= 25 else 120
    probed_pairs = 0
    for source_table, target_table in ordered_pairs:
        if (source_table, target_table) in skip_pairs:
            continue
        probed_pairs += 1
        if probed_pairs > pair_budget:
            break
        source_rows = await _rows_for(source_table)
        target_rows = await _rows_for(target_table)
        if len(source_rows) < 2 or len(target_rows) < 2:
            continue
        source_profile = _profile(source_table, source_rows)
        target_profile = _profile(target_table, target_rows)
        pair_found: List[Dict[str, Any]] = []
        for size in (2, 3):
            if pair_found and size == 3:
                break  # 两字段组合已命中时不再补测三字段，避免同义噪声
            target_bucket = [
                (combo, keys)
                for (combo, keys, valid) in target_profile[size]
                if valid == len(target_rows) and len(keys) == len(target_rows)
            ]  # 目标组合存在空值或样本内重复 → 不是有效身份
            for source_combo, source_keys, source_valid in source_profile[size]:
                for target_combo, target_keys in target_bucket:
                    matched = sum(1 for key in source_keys if key in target_keys)
                    coverage = (matched / source_valid) if source_valid else 0.0
                    if coverage < 0.9:
                        continue
                    pair_found.append({
                        "source": {
                            "datasource_id": int(datasource_id),
                            "table_name": source_table,
                            "fields": list(source_combo),
                        },
                        "target": {
                            "datasource_id": int(datasource_id),
                            "table_name": target_table,
                            "fields": list(target_combo),
                        },
                        "reason": (
                            f"组合键（{'+'.join(source_combo)} → {'+'.join(target_combo)}）"
                            "样本唯一且覆盖充分，疑似组合键关联"
                        ),
                        "composite_evidence": {
                            "scope": "persisted_rows_sample",
                            "sample_size": min(len(source_rows), len(target_rows)),
                            "field_count": size,
                            "source_valid_count": source_valid,
                            "matched_count": matched,
                            "coverage": round(coverage, 4),
                            "target_distinct_count": len(target_keys),
                            "separator": COMPOSITE_SEPARATOR,
                        },
                    })
        if pair_found:
            pair_found.sort(
                key=lambda item: -(item.get("composite_evidence") or {}).get("coverage") or 0.0
            )
            candidates.extend(pair_found[:max_per_pair])
            if len(candidates) >= max_candidates:
                return candidates, False
    return candidates, False


# ── 决策暂停/恢复 ────────────────────────────────────────────────────────
async def _persist_decision(
    db: AsyncSession,
    job: FileOnboardingJob,
    step: Dict[str, Any],
    steps: List[Dict[str, Any]],
    pause: OnboardingDecisionPause,
) -> None:
    review_id = f"onb_{uuid4().hex[:24]}"
    review = HumanReviewTask(
        review_task_id=review_id,
        project_id=int(job.project_id),
        data_source_id=int(job.datasource_id),
        review_type=f"file_onboarding_{pause.kind}",
        target_type="file_onboarding_job",
        target_id=int(job.id),
        risk_level="medium",
        blocking=True,
        questions={"questions": pause.questions},
        context_snapshot={
            "step": step.get("key") or "",
            "job_id": job.job_id,
            "evidence": pause.evidence,
        },
        status="pending",
        created_by=int(job.created_by) if job.created_by else None,
    )
    db.add(review)
    step["status"] = STEP_AWAITING
    job.decision = {
        "decision_id": review_id,
        "kind": pause.kind,
        "step": step.get("key") or "",
        "questions": pause.questions,
        "evidence": pause.evidence,
        "answered": False,
    }
    job.status = STATUS_AWAITING_DECISION
    job.current_step = step.get("key") or ""
    job.updated_at = utc_now()
    # JSON 列按对象身份比较，原地修改不会被识别为脏数据；
    # 深拷贝后重新赋值才能保证步骤状态/断点/结果真正落库
    job.steps = copy.deepcopy(steps)
    job.checkpoint = copy.deepcopy(job.checkpoint or {})
    job.result = copy.deepcopy(job.result or {})
    await db.commit()


def _decision_answers_map(job: FileOnboardingJob) -> Dict[str, Dict[str, Any]]:
    answers = (job.decision or {}).get("answers")
    if not isinstance(answers, list):
        return {}
    return {
        str(item.get("id") or ""): item
        for item in answers
        if isinstance(item, dict) and item.get("id")
    }


def _decision_answers_for(job: FileOnboardingJob, kind: str) -> Dict[str, Dict[str, Any]]:
    """只返回当前步骤所属决策类型的回答，避免误消费上一决策的残留答案。"""
    if str((job.decision or {}).get("kind") or "") != kind:
        return {}
    return _decision_answers_map(job)


# ── 步骤处理器 ───────────────────────────────────────────────────────────
async def _step_parse_workbook(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    datasource = await _load_datasource(
        db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
    )
    file_path = _resolved_file_path(datasource)
    # CSV/TSV 单表文件：**技术表名取文件名**（与「导入归一化工作簿」的托管路径、模板契约同一口径），
    # 中文业务名走 display_name（= 数据源名）。2026-10-15 真机（数据源 478）：原先用数据源中文名当
    # Sheet 名，平台把它铸成 `table_77ebdd8e`，于是"期望来源名（中文）≠ 落库表名（技术名）"→
    # 结构验收失败（`schema_recognition_incomplete`）→ `fetch_schemas` 读不到表、`finalize_verify` 报
    # "结构写入登记 1 张表，回读业务表只有 0 张"。
    csv_sheet_name = _csv_sheet_name_from_path(file_path) or str(datasource.name or "").strip() or None
    # 逐 Sheet 进度：解析放在线程里跑（同步 openpyxl/pandas 不阻塞事件循环），同步回调
    # 通过 run_coroutine_threadsafe 投递到当前事件循环写 job.steps[i].progress，
    # 前端轮询就能看到「读取工作簿 N/102 → 生成快照 N/102」。
    progress = ctx.get("progress")
    loop = asyncio.get_running_loop()
    pending_progress: List[Any] = []

    def _on_progress(phase: str, current: int, total: int, sheet_name: str = "") -> None:
        if progress is None:
            return
        payload = {
            "phase": phase,
            "phase_label": _PHASE_LABELS.get(phase, phase),
            "current": int(current),
            "total": int(total),
            "sheet_name": sheet_name or None,
        }
        try:
            pending_progress.append(
                asyncio.run_coroutine_threadsafe(progress(payload), loop)
            )
        except RuntimeError:  # 事件循环已关闭（极端退出路径）：放弃该次进度
            pass

    snapshots, material = await asyncio.to_thread(
        _read_workbook_snapshots,
        file_path,
        csv_sheet_name=csv_sheet_name,
        on_progress=_on_progress,
    )
    for future in pending_progress:
        try:
            await asyncio.wrap_future(future)
        except Exception:  # 进度写失败不影响解析
            logger.debug("onboarding progress task failed", exc_info=True)
    if not snapshots:
        raise OnboardingError("工作簿没有可读取的 Sheet")
    ctx["checkpoint"]["file_path"] = file_path
    ctx["checkpoint"]["workbook"] = {
        **(material.get("workbook") or {}),
        "classification": material.get("classification"),
        "sheets": [_snapshot_for_layout(item) for item in snapshots],
    }
    return {
        "file_name": (material.get("workbook") or {}).get("file_name"),
        "sheet_count": len(snapshots),
        "classification": material.get("classification"),
        "large_file": bool((material.get("workbook") or {}).get("large_file")),
        "auxiliary_claim_count": len(material.get("table_catalog") or [])
        + len(material.get("field_dictionary") or []),
    }


def _infer_column_type(rows: List[List[Any]], data_start_row: int, column_index: int) -> str:
    """从数据样本做轻量类型提示（仅供向导展示，最终类型由结构识别决定）。

    复用 field_type_contract 的值域画像：超过 255 字符的长自由文本按 text 提示；
    由于 preview 单元格被截断到 _PREVIEW_CELL_CHAR_LIMIT 字符，值达到该上限说明
    原始值更长（对话原文/说明/备注等长文本），也按 text 提示，避免在接入计划
    阶段就被截断样本误判为 varchar。
    """
    from services.field_type_contract import analyze_field_type

    values: List[str] = []
    for row in rows[data_start_row - 1:]:
        if column_index < len(row):
            value = row[column_index]
            if value is not None and str(value).strip() != "":
                values.append(str(value).strip())
    if not values:
        return "varchar"
    evidence = analyze_field_type(values, source_kind="excel")
    recommended = str(evidence.get("recommended_type") or "varchar")
    if (
        recommended == "varchar"
        and int(evidence.get("max_length") or 0) >= _PREVIEW_CELL_CHAR_LIMIT
    ):
        recommended = "text"
    return recommended


_PLACEHOLDER_HEADER_RE = re.compile(
    # 包含真机数据实际使用的 `<null>` 占位（固网终端测试数据-脱敏版.xlsx 用它表示空值），
    # 以及历史快照把 None 序列化出来的 `None`/`None_2` 一族
    r"^(none|null|nan|nat|<na>|<null>|\(null\)|\[null\]|n/a|-)(_\d+)?$",
    re.IGNORECASE,
)


def _is_placeholder_header(name: str) -> bool:
    """表头是不是"占位空值"（`None` / `None_2` / `null` / `nan` …）。

    历史实现把空单元格序列化成字符串 `"None"` 再按重名去重，于是 9 列的表在接入计划里
    凭空多出 `None`、`None_2`…`None_11` 共 11 个幽灵字段（真机 `dds_wifi_and_webcam`）。
    这里把这一族一律判为非字段。
    """
    return bool(_PLACEHOLDER_HEADER_RE.match(str(name or "").strip()))


def _derive_sheet_fields(rows: List[List[Any]], header_row: int, data_start_row: int) -> List[Dict[str, Any]]:
    """从表头行推导字段清单（去重、补空名），并为每列做轻量类型提示。

    **空表头列不是字段**：真机「固网终端测试数据-脱敏版.xlsx」的 `dds_wifi_and_webcam`
    真实表头只有 9 列、后面 48 列是空列，历史实现把空单元格（以及被序列化成字面量
    `"None"` 的单元格）也当字段，凭空造出 11 个 `None`/`None_2`… 幽灵列。
    """
    header = rows[header_row - 1] if 0 <= header_row - 1 < len(rows) else []
    fields: List[Dict[str, Any]] = []
    seen: Dict[str, int] = {}
    for index, cell in enumerate(header):
        raw = str(cell or "").strip()
        # 空/占位表头一律跳过（`None` / `None_2` / `null` / `nan` 都是历史快照把
        # 空单元格序列化成字符串后的产物，它们**不是字段**）
        if not raw or _is_placeholder_header(raw):
            continue
        name = raw
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        fields.append({
            "source_name": name,
            "include": True,
            "is_primary_key": False,
            "data_type": _infer_column_type(rows, data_start_row, index),
            "display_name": "",
            # 物理列绑定：写入步骤要求每一列能唯一定位到 Excel 物理列
            # （`source_ref.physical_key`，或 `column_index` + `original_name`）。
            # 这里按表头行位置记录，一路带到写入步骤——否则宽表/脏表头（真机 410 的
            # `dds_zd_fault` 有重复表头）会在结构写入时报"无法唯一定位 Excel 物理列"。
            "column_index": index + 1,
            "original_name": raw,
        })
    return fields


def _detect_primary_key(fields: List[Dict[str, Any]], rows: List[List[Any]], data_start_row: int) -> List[str]:
    """单字段主键候选：名称模式命中且样本值全量唯一非空。"""
    names = [str(field.get("source_name") or "") for field in fields]

    def priority(name: str) -> int:
        lowered = name.lower()
        if lowered in ("id", "pk", "uuid", "guid"):
            return 0
        if lowered.endswith("id"):
            return 1
        if lowered.endswith(("no", "code", "key", "uuid")):
            return 2
        return 3

    candidates = [name for name in names if IDENTITY_NAME_PATTERN.search(name)]
    for name in sorted(candidates, key=priority):
        values: List[str] = []
        index = names.index(name)
        has_null = False
        for row in rows[data_start_row - 1:]:
            if index < len(row):
                value = row[index]
                if value is None or str(value).strip() == "":
                    has_null = True
                    break  # 该候选有空值，换下一个候选
                values.append(str(value).strip())
        if has_null:
            continue
        if values and len(values) == len(set(values)):
            return [name]
    return []


def _build_ingestion_plan_draft(sheets: List[Dict[str, Any]]) -> Dict[str, Any]:
    """基于解析快照做 Sheet 分类 + 表头检测 + 字段清单 + 主键候选，生成接入计划草案。"""
    from services.structure_semantic_material import _first_data_header_index

    plan_sheets: List[Dict[str, Any]] = []
    for sheet in sheets:
        name = str(sheet.get("sheet_name") or "").strip()
        if not name:
            continue
        role = str(sheet.get("role") or "business_data")
        rows = [list(row or []) for row in (sheet.get("preview_rows") or [])]
        non_empty = [row for row in rows if any(str(cell or "").strip() for cell in row)]

        disposition = "import"
        if role in AUXILIARY_ROLE_LABELS:
            disposition = "semantic_corpus"
        elif USELESS_SHEET_NAME_RE.search(name) or len(non_empty) <= 1:
            disposition = "discard"
        elif DOCUMENT_SHEET_NAME_RE.search(name) or _sheet_looks_document(rows):
            disposition = "semantic_corpus"

        # 用共享 detector 统一识别 header + 数据起始行 + 中文注释行（三行表头）。
        # 三行表头（字段名+类型+注释）时 header_row=1 / data_start_row=4 / display_row=3；
        # 不能用 header_row+1 兜底，否则从「类型行」读值，字段被误判 varchar、行物化存类型名。
        header_row: Optional[int] = None
        data_start_row: Optional[int] = None
        display_row: Optional[int] = None
        try:
            from services.data_access_schema_refresh import detect_excel_header_layout

            detected_header, detected_data_start, detected_display = detect_excel_header_layout(rows)
            header_row = int(detected_header) if detected_header else None
            data_start_row = int(detected_data_start) if detected_data_start else None
            display_row = int(detected_display) if detected_display else None
        except Exception:
            pass
        # detector 不可用/识别不出时退化到旧启发式（只找数据表头行，数据紧邻表头）。
        if header_row is None:
            header_index = _first_data_header_index(rows)
            header_row = (header_index + 1) if header_index is not None else 1
        if data_start_row is None:
            data_start_row = header_row + 1
        fields = _derive_sheet_fields(rows, header_row, data_start_row)
        primary_keys = _detect_primary_key(fields, rows, data_start_row)
        for field in fields:
            if field["source_name"] in primary_keys:
                field["is_primary_key"] = True

        plan_sheets.append({
            "sheet_name": name,
            "disposition": disposition,
            "role": role,
            "header_row": header_row,
            "data_start_row": data_start_row,
            "display_row": display_row,
            "display_name": name,
            "row_estimate": len(non_empty),
            "fields": fields,
        })
    return {"contract": "ingestion_plan_v1", "sheets": plan_sheets}


def _normalize_ingestion_plan(plan: Dict[str, Any], sheets: List[Dict[str, Any]]) -> Dict[str, Any]:
    """校验并规整用户提交的接入计划：只保留已知 Sheet，字段/主键/表头做安全约束。"""
    known_names = {str(sheet.get("sheet_name") or "").strip() for sheet in sheets}
    normalized_sheets: List[Dict[str, Any]] = []
    for item in (plan.get("sheets") or []) if isinstance(plan, dict) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("sheet_name") or "").strip()
        if not name or name not in known_names:
            continue
        disposition = str(item.get("disposition") or "import").strip()
        if disposition not in {"import", "semantic_corpus", "discard"}:
            disposition = "import"
        try:
            header_row = max(1, int(item.get("header_row") or 1))
        except (TypeError, ValueError):
            header_row = 1
        try:
            data_start_row = max(header_row + 1, int(item.get("data_start_row") or header_row + 1))
        except (TypeError, ValueError):
            data_start_row = header_row + 1
        fields: List[Dict[str, Any]] = []
        seen_fields: set = set()
        for field in (item.get("fields") or []) if isinstance(item.get("fields"), list) else []:
            if not isinstance(field, dict):
                continue
            source_name = str(field.get("source_name") or "").strip()
            if not source_name or source_name in seen_fields:
                continue
            seen_fields.add(source_name)
            normalized_field = {
                "source_name": source_name,
                "include": bool(field.get("include", True)),
                "is_primary_key": bool(field.get("is_primary_key", False)),
                "data_type": str(field.get("data_type") or "varchar"),
                "display_name": str(field.get("display_name") or ""),
            }
            # 物理列绑定必须一路保留：写入步骤靠它把列唯一定位到 Excel 物理列
            # （宽表/脏表头下光有名字会报"无法唯一定位 Excel 物理列"）
            if field.get("column_index") is not None:
                normalized_field["column_index"] = int(field.get("column_index") or 0)
            original_name = str(field.get("original_name") or "").strip()
            if original_name:
                normalized_field["original_name"] = original_name
            fields.append(normalized_field)
        normalized_sheets.append({
            "sheet_name": name,
            "disposition": disposition,
            "role": str(item.get("role") or "business_data"),
            "header_row": header_row,
            "data_start_row": data_start_row,
            # display_row（中文名行，具体第几行由布局声明决定，常见第 3 行）必须保留：写入步骤靠它把中文名落到列上，
            # 丢了会让字段只剩英文技术名（2026-10-15 真机 CSV 单表：声明路径丢中文名）。
            "display_row": (
                int(item["display_row"]) if item.get("display_row") is not None else None
            ),
            "display_name": str(item.get("display_name") or name),
            "row_estimate": int(item.get("row_estimate") or 0),
            "fields": fields,
        })
    return {"contract": "ingestion_plan_v1", "sheets": normalized_sheets}


def _ingestion_plan_summary(plan: Dict[str, Any]) -> Dict[str, Any]:
    sheets = plan.get("sheets") or [] if isinstance(plan, dict) else []
    return {
        "sheet_count": len(sheets),
        "business_sheet_count": sum(1 for item in sheets if item.get("disposition") == "import"),
        "semantic_corpus_sheet_count": sum(1 for item in sheets if item.get("disposition") == "semantic_corpus"),
        "discarded_sheet_count": sum(1 for item in sheets if item.get("disposition") == "discard"),
        "primary_key_table_count": sum(
            1 for item in sheets
            if item.get("disposition") == "import"
            and any(field.get("is_primary_key") for field in (item.get("fields") or []))
        ),
    }


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(text or ""))


def _single_table_display_name_fallback(
    decisions: List[Dict[str, Any]],
    datasource_name: str,
) -> List[Dict[str, Any]]:
    """单表文件（工作簿里只有一个数据表）时，用数据源的中文业务名兜底表的中文名。

    2026-10-15 真机（数据源 490「客户台账」）：AI 整理的归一化工作簿 Sheet 名是
    `customer_ledger`（技术名），表的中文名就空着——而用户在数据源里看到的中文名是
    「客户台账」。AI 自己在汇报里也说"中文业务名（数据源名）：客户台账"，两边口径不一致。
    """
    if len(decisions) != 1:
        return decisions
    item = decisions[0]
    current = str(item.get("display_name") or "").strip()
    fallback = str(datasource_name or "").strip()
    if _contains_cjk(current) or not _contains_cjk(fallback):
        return decisions
    item["display_name"] = fallback
    if "table_comment" in item:
        item["table_comment"] = fallback
    return decisions


def _csv_sheet_name_from_path(file_path: str | None) -> str:
    """CSV/TSV 单表的技术表名：文件名去扩展名（去掉 `.ingest` 导入副本后缀）。

    与 `managed_workbook_import.read_template_workbook_tables`（"表名取文件名"）同口径，
    这样"写入的结构名"与"回读/验收的期望名"必然一致。
    """
    stem = Path(str(file_path or "")).stem.strip()
    if stem.lower().endswith(".ingest"):
        stem = stem[: -len(".ingest")]
    return stem


def _declared_layout_plan(
    sheets: List[Dict[str, Any]],
    declaration: Dict[str, Any],
    *,
    display_name: str = "",
) -> Dict[str, Any]:
    """按**已声明**的表头结构直接生成接入计划（不再让用户确认一次）。

    2026-10-15 真机（数据源 474，CSV）：`import_normalized_workbook` 只对 excel 走模板模式，
    CSV 落到 ai_assisted 后 `build_ingestion_plan` 又暂停问一遍——AI 只能"纠偏后重导"，
    而且绕开模板契约导致**中文表名与主键全丢**。同一份声明问第二遍本身就是多余的。
    """
    header_row = max(1, int(declaration.get("header_row") or 1))
    data_start_row = max(header_row + 1, int(declaration.get("data_start_row") or (header_row + 1)))
    display_row = declaration.get("display_row")
    rows_by_name = {
        str(sheet.get("sheet_name") or "").strip(): [
            list(row or []) for row in (sheet.get("preview_rows") or [])
        ]
        for sheet in sheets
    }
    plan = _build_ingestion_plan_draft(sheets)
    for item in plan.get("sheets") or []:
        name = str(item.get("sheet_name") or "").strip()
        rows = rows_by_name.get(name) or []
        item["disposition"] = "import"
        item["header_row"] = header_row
        item["data_start_row"] = data_start_row
        item["display_row"] = display_row
        # 单表文件（CSV/TSV）：数据源的业务名就是这张表的中文名
        if display_name and len(plan.get("sheets") or []) == 1:
            item["display_name"] = display_name
        fields = _derive_sheet_fields(rows, header_row, data_start_row)
        primary_keys = _detect_primary_key(fields, rows, data_start_row)
        for field in fields:
            if field["source_name"] in primary_keys:
                field["is_primary_key"] = True
        item["fields"] = fields
    return plan


async def _declared_layout_ingestion_plan(
    db: AsyncSession,
    job: FileOnboardingJob,
    sheets: List[Dict[str, Any]],
) -> Optional[Tuple[Dict[str, Any], str]]:
    """数据源已带 harness 声明的表头结构时，接入计划＝那份声明，**不再暂停问用户**。"""
    try:
        datasource = await _load_datasource(
            db,
            project_id=int(job.project_id),
            datasource_id=int(job.datasource_id),
        )
    except Exception:  # noqa: BLE001 —— 读不到数据源就退回原来的"生成草案 + 暂停"
        return None
    config = datasource.config if isinstance(datasource.config, dict) else {}
    if str(config.get("template_layout_source") or "") != "harness_normalized":
        return None
    try:
        from services.data_access_schema_refresh import normalize_layout_declaration

        declaration = normalize_layout_declaration(config.get("template_layout"))
    except Exception:  # noqa: BLE001 —— 声明不合法时同样退回暂停，让用户/模型纠偏
        return None
    if not declaration:
        return None
    return (
        _declared_layout_plan(
            sheets,
            declaration,
            display_name=str(datasource.name or "").strip(),
        ),
        "按导入时声明的表头结构（header/display/type/data_start）直接落结构，不再二次确认",
    )


async def _step_build_ingestion_plan(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    """AI 预分析生成接入计划草案，暂停让用户可视化确认/微调（可一键采用 AI 草稿）。

    首次执行：生成 `ingestion_plan_v1` 草案并暂停 `DECISION_INGESTION_PLAN`。
    恢复执行：解析用户提交（可能编辑过）的计划，写回 checkpoint 供后续步骤消费。
    **已声明表头结构的数据源不走暂停**（见 `_declared_layout_ingestion_plan`）。
    """
    sheets = (ctx["checkpoint"].get("workbook") or {}).get("sheets") or []
    if not sheets:
        raise OnboardingError("缺少工作簿解析结果，无法生成接入计划")

    answers = _decision_answers_for(job, DECISION_INGESTION_PLAN)
    answer = answers.get("ingestion_plan") or {}
    custom = str(answer.get("custom") or "").strip()

    if custom:
        try:
            plan = json.loads(custom)
        except (TypeError, ValueError) as exc:
            raise OnboardingError(f"接入计划解析失败：{exc}")
        if not isinstance(plan, dict):
            raise OnboardingError("接入计划格式错误：必须是对象")
        plan = _normalize_ingestion_plan(plan, sheets)
        ctx["checkpoint"]["ingestion_plan"] = plan
        ctx["checkpoint"]["ingestion_plan_confirmed"] = True
        return _ingestion_plan_summary(plan)

    declared = await _declared_layout_ingestion_plan(db, job, sheets)
    if declared is not None:
        declared_plan, note = declared
        plan = _normalize_ingestion_plan(declared_plan, sheets)
        if plan.get("sheets"):
            ctx["checkpoint"]["ingestion_plan"] = plan
            ctx["checkpoint"]["ingestion_plan_confirmed"] = True
            summary = _ingestion_plan_summary(plan)
            summary["note"] = note
            summary["layout_source"] = "harness_declared"
            return summary

    plan = _build_ingestion_plan_draft(sheets)
    ctx["checkpoint"]["ingestion_plan_draft"] = plan
    summary = _ingestion_plan_summary(plan)
    # 向导预览：每个 Sheet 前 30 行 × 20 列，供前端可视化确认表头/数据区
    preview: Dict[str, List[List[Any]]] = {}
    for sheet in sheets:
        name = str(sheet.get("sheet_name") or "").strip()
        rows = [list(row or []) for row in (sheet.get("preview_rows") or [])][:30]
        preview[name] = [row[:20] for row in rows]
    questions: List[Dict[str, Any]] = [{
        "id": "ingestion_plan",
        "header": "接入计划确认",
        "question": "请确认或调整 AI 预分析的接入计划：选择每个 Sheet 的处置、表头行、数据起始行，以及每张表的字段取舍与主键。",
        "input_kind": "ingestion_plan",
        "required": False,
        "options": [],
        "suggestion": "confirm",
    }]
    raise OnboardingDecisionPause(
        kind=DECISION_INGESTION_PLAN,
        questions=questions,
        evidence={
            "ingestion_plan": plan,
            "preview": preview,
            **summary,
        },
    )


async def _step_classify_sheets(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    from services.structure_semantic_material import _first_data_header_index

    sheets = (ctx["checkpoint"].get("workbook") or {}).get("sheets") or []
    if not sheets:
        raise OnboardingError("缺少工作簿解析结果，无法分类 Sheet")
    # 已确认接入计划：把计划里的 Sheet 处置/表头/数据起始行直接落为 sheet_plans，
    # 跳过自动分类与歧义暂停（用户已在向导里确定过）
    ingestion_plan = ctx["checkpoint"].get("ingestion_plan")
    if isinstance(ingestion_plan, dict) and (ingestion_plan.get("sheets") or []):
        plans = {}
        business: List[str] = []
        auxiliary: List[str] = []
        skipped: List[str] = []
        for item in ingestion_plan["sheets"]:
            name = str(item.get("sheet_name") or "").strip()
            disposition = str(item.get("disposition") or "import")
            if disposition == "discard":
                plans[name] = {"role": str(item.get("role") or "business_data"),
                               "include_as_table": False, "skip": True,
                               "reason": "用户在接入计划中选择丢弃该 Sheet"}
                skipped.append(name)
            elif disposition == "semantic_corpus":
                plans[name] = {"role": str(item.get("role") or "auxiliary"),
                               "include_as_table": False,
                               "reason": "用户在接入计划中选择作为语义语料，不落业务表"}
                auxiliary.append(name)
            else:
                plans[name] = {"role": str(item.get("role") or "business_data"),
                               "include_as_table": True,
                               "header_row": int(item.get("header_row") or 1),
                               "data_start_row": int(item.get("data_start_row") or 2),
                               "display_name": str(item.get("display_name") or name)}
                business.append(name)
        ctx["checkpoint"]["sheet_plans"] = plans
        if not plans:
            raise OnboardingError("接入计划没有产出任何可接入内容")
        return {
            "business_sheet_count": len(business),
            "auxiliary_sheet_count": len(auxiliary),
            "skipped_sheet_count": len(skipped),
            "business_sheets": business,
            "auxiliary_sheets": auxiliary,
            "skipped_sheets": skipped,
            "note": "按用户确认的接入计划落 Sheet 布局",
        }
    answers = _decision_answers_for(job, DECISION_SHEET_LAYOUT)
    plans: Dict[str, Dict[str, Any]] = {}
    questions: List[Dict[str, Any]] = []
    ambiguous: List[Dict[str, Any]] = []
    auxiliary_count = 0
    business_count = 0
    skipped_count = 0
    skipped_sheets: List[str] = []
    for sheet in sheets:
        name = str(sheet.get("sheet_name") or "").strip()
        if not name:
            continue
        role = str(sheet.get("role") or "business_data")
        rows = [list(row or []) for row in (sheet.get("preview_rows") or [])]
        if role in AUXILIARY_ROLE_LABELS:
            auxiliary_count += 1
            plans[name] = {
                "role": role,
                "include_as_table": False,
                "reason": (
                    f"识别为{AUXILIARY_ROLE_LABELS[role]}辅助 Sheet，"
                    "不落业务表，内容作为语义材料参与翻译与关系识别"
                ),
            }
            continue
        # 业务数据 Sheet：先识别完全无用的 Sheet（备份/临时/测试命名或几乎无内容），
        # 不落表也不参与语义材料
        non_empty_rows = [
            row for row in rows
            if any(str(cell or "").strip() for cell in row)
        ]
        useless_name = bool(USELESS_SHEET_NAME_RE.search(name))
        near_empty = len(non_empty_rows) <= 1
        if useless_name or near_empty:
            skipped_count += 1
            skipped_sheets.append(name)
            plans[name] = {
                "role": role,
                "include_as_table": False,
                "skip": True,
                "reason": (
                    "识别为无用 Sheet（"
                    + ("名称命中备份/临时/测试等模式" if useless_name else "几乎没有内容")
                    + "），不落业务表也不参与语义材料"
                ),
            }
            continue
        # 业务数据 Sheet：再做说明/README 类文档检测，避免把文档误当业务表
        doc_name_hit = bool(DOCUMENT_SHEET_NAME_RE.search(name))
        content_doc = _sheet_looks_document(rows)
        if doc_name_hit or content_doc:
            auxiliary_count += 1
            basis = "Sheet 名称与内容特征" if doc_name_hit and content_doc else (
                "Sheet 名称" if doc_name_hit else "内容特征"
            )
            plans[name] = {
                "role": role,
                "include_as_table": False,
                "reason": (
                    f"按{basis}识别为说明/README 类文档，不落业务表，"
                    "内容作为语义材料参与翻译与关系识别"
                ),
            }
            continue
        # 业务数据 Sheet：检测物理表头行
        header_index = _first_data_header_index(rows)
        if header_index is None:
            # 恢复路径：该 Sheet 的歧义决策已答过，直接应用答案不再重复提问
            answer = answers.get(f"sheet:{name}")
            if answer is not None:
                choice = ((answer.get("selected") or [None])[0]
                if answer.get("selected") else None)
                if answer.get("skipped"):
                    plans[name] = {"role": role, "include_as_table": False, "skip": True,
                                   "reason": "用户选择跳过该 Sheet"}
                elif choice == "header_second_row":
                    plans[name] = {"role": role, "include_as_table": True,
                                   "header_row": 2, "data_start_row": 3}
                elif choice == "auxiliary":
                    plans[name] = {"role": role, "include_as_table": False,
                                   "reason": "用户确认为辅助说明 Sheet，不落业务表"}
                elif choice == "skip":
                    plans[name] = {"role": role, "include_as_table": False, "skip": True,
                                   "reason": "用户选择跳过该 Sheet"}
                else:  # header_first_row（默认建议）
                    plans[name] = {"role": role, "include_as_table": True,
                                   "header_row": 1, "data_start_row": 2}
                continue
            ambiguous.append(sheet)
            plans[name] = {"role": role, "include_as_table": True, "pending": True}
            continue
        business_count += 1
        plans[name] = {
            "role": role,
            "include_as_table": True,
            "header_row": header_index + 1,
            "data_start_row": header_index + 2,
        }
    # 歧义 Sheet：暂停为决策点（默认建议=首行作表头，用户可改/跳过/标辅助）
    for sheet in ambiguous:
        name = str(sheet.get("sheet_name") or "").strip()
        compact_name = _compact_identifier(name, 20)
        question_id = f"sheet:{name}"
        question: Dict[str, Any] = {
            "id": question_id,
            "header": f"Sheet「{compact_name}」",
            "question": f"「{compact_name}」未检测到明确表头，请确认如何识别这张 Sheet：",
            "input_kind": "single_choice",
            "required": True,
            "suggestion": "header_first_row",
            "options": [
                {"value": "header_first_row", "label": "第 1 行是表头（推荐）",
                 "description": "表头下方行作为数据行导入"},
                {"value": "header_second_row", "label": "第 2 行是表头",
                 "description": "第 1 行视为标题/说明行跳过"},
                {"value": "auxiliary", "label": "这是辅助说明 Sheet",
                 "description": "不落业务表，内容作为语义材料参与翻译与关系识别"},
                {"value": "skip", "label": "跳过该 Sheet", "description": "本次不接入，也不参与语义材料"},
            ],
            "detail": (
                f"完整 Sheet 名：{name}\n"
                f"Sheet 前几行预览：\n{_preview_text(sheet.get('preview_rows') or [], 6)}"
            ),
        }
        questions.append(question)
    if questions:
        raise OnboardingDecisionPause(
            kind=DECISION_SHEET_LAYOUT,
            questions=questions,
            evidence={
                "ambiguous_sheets": [str(item.get("sheet_name")) for item in ambiguous],
                "business_count": business_count,
                "auxiliary_count": auxiliary_count,
            },
        )
    ctx["checkpoint"]["sheet_plans"] = plans
    business = [name for name, plan in plans.items() if plan.get("include_as_table")]
    auxiliary = [
        name for name, plan in plans.items()
        if not plan.get("include_as_table") and not plan.get("skip")
    ]
    skipped = [name for name, plan in plans.items() if plan.get("skip")]
    if not plans:
        raise OnboardingError("Sheet 分类没有产出任何可接入内容")
    return {
        "business_sheet_count": len(business),
        "auxiliary_sheet_count": len(auxiliary),
        "skipped_sheet_count": len(skipped),
        "business_sheets": business,
        "auxiliary_sheets": auxiliary,
        "skipped_sheets": skipped,
    }


async def _apply_field_exclusions(
    db: AsyncSession,
    job: FileOnboardingJob,
    plan_by_name: Dict[str, Dict[str, Any]],
) -> int:
    """把接入计划中 include=false 的列从 TableSchema.columns 移除。

    仅在结构写入后、行物化前调用（defer_row_import 保证此时无正式数据行），
    通过 sheet_name 匹配到已落库表（table_name/table_ref 或列 source_ref.sheet_name）。
    """
    excluded_count = 0
    schema_result = await db.execute(
        select(TableSchema).where(TableSchema.data_source_id == int(job.datasource_id))
    )
    schemas = list(schema_result.scalars().all())
    for sheet_name, item in plan_by_name.items():
        excluded = {
            str(field.get("source_name") or "").strip()
            for field in (item.get("fields") or [])
            if isinstance(field, dict) and field.get("include") is False
        }
        if not excluded:
            continue
        schema = next(
            (
                s for s in schemas
                if str(s.table_name or "").strip() == sheet_name
                or str(s.table_ref or "").strip() == sheet_name
                or any(
                    isinstance(col, dict)
                    and str((col.get("source_ref") or {}).get("sheet_name") or "").strip() == sheet_name
                    for col in (s.columns or [])
                )
            ),
            None,
        )
        if schema is None:
            continue
        columns = list(schema.columns or [])
        kept = []
        for column in columns:
            if not isinstance(column, dict):
                kept.append(column)
                continue
            name = str(column.get("name") or column.get("field_name") or "").strip()
            original_name = str((column.get("source_ref") or {}).get("original_name") or "").strip()
            if name in excluded or original_name in excluded:
                excluded_count += 1
                continue
            kept.append(column)
        if len(kept) != len(columns):
            schema.columns = kept
    if excluded_count:
        await db.commit()
    return excluded_count


async def _step_write_structure(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    from services.tools.adapters.data_access import adapter_analyze_structure

    plans = ctx["checkpoint"].get("sheet_plans") or {}
    # 接入计划（用户确认后）：表级中文名优先、字段取舍（include=false）后置移除
    ingestion_plan = ctx["checkpoint"].get("ingestion_plan")
    plan_by_name: Dict[str, Dict[str, Any]] = {}
    if isinstance(ingestion_plan, dict):
        plan_by_name = {
            str(item.get("sheet_name") or "").strip(): item
            for item in (ingestion_plan.get("sheets") or [])
            if isinstance(item, dict) and item.get("sheet_name")
        }
    layout_decisions: List[Dict[str, Any]] = []
    business_names: List[str] = []
    skipped_names: List[str] = []
    auxiliary_names: List[str] = []
    for name, plan in plans.items():
        if plan.get("include_as_table") is True and not plan.get("pending"):
            business_names.append(name)
        elif plan.get("include_as_table") is False and not plan.get("skip"):
            # 说明/README 类文档 Sheet：不落业务表，但登记为显式排除，
            # 使结构识别验收的 Sheet 覆盖检查（sheet_names vs 已落表）不再误报缺失。
            auxiliary_names.append(name)
            layout_decisions.append({
                "include_as_table": False,
                "sheet_name": name,
                "sheet_role": "auxiliary_evidence",
                "reason": str(plan.get("reason") or "辅助说明 Sheet，不落业务表"),
            })
        elif plan.get("skip"):
            # 完全无用的 Sheet：既不落表也不进入语义材料；
            # 清理历史误建的表/行并登记为显式排除，避免被覆盖检查拦下
            skipped_names.append(name)
    removed_stale_tables = 0
    if skipped_names or auxiliary_names:
        if skipped_names:
            removed_stale_tables = await _remove_existing_tables_for_sheets(
                db,
                datasource_id=int(job.datasource_id),
                sheet_names=skipped_names,
            )
        datasource = await _load_datasource(
            db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
        )
        config = dict(datasource.config or {})
        config["schema_recognition_excluded_source_names"] = list(dict.fromkeys([
            *(config.get("schema_recognition_excluded_source_names") or []),
            *skipped_names,
            *auxiliary_names,
        ]))
        datasource.config = config
        await db.commit()
    # 英文/技术性 Sheet 名 → 中文业务名（display_name/table_comment）。
    # 2026-09-13 拍板：接入链路**不再调用模型**（移除「AI 语义识别」后台开关）——
    # 内网模型慢、常返回空或非法 JSON，而这一步在 file-onboarding worker 内、失败
    # 只是 warning 静默跳过，对用户是黑盒。这里只保留确定性名称；中文业务名统一
    # 走显式入口：数据源菜单「语义识别」→ Harness（可见、可中断、失败有明确报错）。
    display_names: Dict[str, str] = {name: name for name in business_names}
    translated_count = 0
    for name in business_names:
        display_name = display_names.get(name) or name
        plan_item = plan_by_name.get(name) or {}
        user_display_name = str(plan_item.get("display_name") or "").strip()
        # 仅当用户在接入计划里显式填了中文表名时覆盖 AI 翻译结果；
        # 接入计划草案默认 display_name=英文 sheet 名（非空），若不区分会用
        # 英文技术名覆盖掉受治理翻译的中文业务名，导致每张表都没有中文注释。
        if user_display_name and any("\u4e00" <= ch <= "\u9fff" for ch in user_display_name):
            display_name = user_display_name
        layout_decisions.append({
            "sheet_name": name,
            "header_row": int((plans[name] or {}).get("header_row") or 1),
            "data_start_row": int((plans[name] or {}).get("data_start_row") or 2),
            # ⚠️ 已知缺陷（真机 410 审计 F7，2026-10-12，**第二轮尝试仍失败**）：
            # 这里写死 `"from_source"` → 接入计划推断的类型被"从源重新推导"覆盖成清一色 `string`。
            # 试过显式传 `{name, type, source_ref:{column_index, original_name}}`：
            #   · 类型确实恢复（303 列 varchar168/int56/timestamp38/bigint37/double4）；
            #   · 但写入步骤要求"物理列可唯一定位"，只给 `column_index` 不够——它还会校验
            #     `original_name` 与 Excel 真实表头**逐字一致**，去重名（`x_2`）/脏表头（日期、数字、
            #     `<null>` 占位那类）必然不一致 → 报
            #     `字段 field_022979ae 的 original_name 与 Excel 真实表头不一致`，任务 failed。
            # 结论：修 F7 需要先让写入层的列绑定接受"确定性 column_index 权威"，或由写入层自己
            # 生成物理列清单供计划引用（`physical_key`）。未修完，保持原行为不留回归；
            # 证据与修法见 docs/architecture/2026-10-12-固网终端测试数据接入与建模审计台账（410）.md。
            "columns": "from_source",
            "display_name": display_name,
            "table_comment": display_name,
        })

    if not layout_decisions:
        raise OnboardingError("没有可写入的布局决策")
    # 单表文件：Sheet 名是技术名而数据源名是中文时，用数据源名当表的中文名（真机 490）
    single_table_datasource = await _load_datasource(
        db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
    )
    if single_table_datasource is not None:
        layout_decisions = _single_table_display_name_fallback(
            layout_decisions, str(getattr(single_table_datasource, "name", "") or "")
        )
    result, status, success = await adapter_analyze_structure(
        db,
        payload={
            "project_id": int(job.project_id),
            "datasource_id": int(job.datasource_id),
            "layout_plan": layout_decisions,
            "defer_row_import": True,
            "force_refresh": True,
        },
        conversation=None,
    )
    # 2026-10-14（S6）：行准入不再需要用户确认——`admission_required` 的两个生产者
    # （schema_refresh 接入入口、materialize_file_rows）已恒返回 False / `rows_pending`，
    # 返回里的 `admission` 只是预检报告；问题行由物化路径自动排除并在结果里列出。
    if not success or not isinstance(result, dict):
        error = (result or {}).get("error") if isinstance(result, dict) else str(result)
        raise OnboardingError(f"结构写入未完成：{error or status}")
    missing = [key for key in STRUCTURE_CONTRACT_FIELDS if key not in result]
    if missing:
        raise OnboardingError(f"结构写入结果缺少契约字段：{missing}")
    ctx["checkpoint"]["structure"] = {
        key: result.get(key)
        for key in (
            "tables_total", "tables", "storage_mode", "schema_recognition_report",
            "structure_material", "semantic_translation_report", "summary",
        )
        if key in result
    }
    # 字段取舍：接入计划里 include=false 的列从 TableSchema 中移除（行尚未物化，安全）
    excluded_field_count = 0
    if plan_by_name:
        excluded_field_count = await _apply_field_exclusions(db, job, plan_by_name)
    return {
        "tables_total": result.get("tables_total"),
        "storage_mode": result.get("storage_mode"),
        "new_tables": result.get("new_tables"),
        "updated_tables": result.get("updated_tables"),
        "table_names_translated": translated_count,
        "skipped_sheet_count": len(skipped_names),
        "removed_stale_tables": removed_stale_tables,
        "excluded_field_count": excluded_field_count,
        "note": (
            "表业务名沿用来源 Sheet 名；接入不调用模型，"
            "需要中文业务名请走「语义识别」（Harness）显式入口"
        ),
    }


async def _step_materialize_rows(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    from services.tools.adapters.data_access import adapter_materialize_file_rows

    result, status, success = await adapter_materialize_file_rows(
        db,
        payload={
            "project_id": int(job.project_id),
            "datasource_id": int(job.datasource_id),
        },
        conversation=None,
    )
    if not success or not isinstance(result, dict):
        error = (result or {}).get("error") if isinstance(result, dict) else str(result)
        raise OnboardingError(f"数据行入库提交失败：{error or status}")
    # 2026-10-14（S6）：同 _step_write_structure——不再有准入决策暂停。
    return {
        "queued": True,
        "task_id": result.get("task_id"),
        "queue_status": result.get("status"),
        "message": result.get("message") or "已提交后台全量文件数据行入库",
        "note": "数据行入库在后台执行；问题行由平台自动排除并在导入结果里列出",
    }


async def _step_translate_semantics(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    from services.tools.adapters.data_access import adapter_fetch_schemas

    result, _status, _success = await adapter_fetch_schemas(
        db,
        payload={
            "project_id": int(job.project_id),
            "datasource_id": int(job.datasource_id),
        },
        conversation=None,
    )
    # fetch_schemas 按响应预算可能截断表明细，用 total_* 字段做全量口径
    schemas = list((result or {}).get("schemas") or [])
    total_tables = int((result or {}).get("total_tables") or len(schemas))
    total_fields = int((result or {}).get("total_field_count") or 0)
    field_count = 0
    translated_count = 0
    for schema in schemas:
        columns = schema.get("columns") if isinstance(schema, dict) else []
        if not isinstance(columns, list):
            continue
        for column in columns:
            if not isinstance(column, dict):
                continue
            field_count += 1
            semantic = str(
                column.get("display_name") or column.get("semantic_name")
                or column.get("name_zh") or column.get("comment") or ""
            ).strip()
            name = str(column.get("name") or column.get("field_name") or "").strip()
            if semantic and semantic != name:
                translated_count += 1
    return {
        "table_count": total_tables,
        "field_count": total_fields or field_count,
        "translated_field_count": translated_count,
        "note": (
            # 文案必须与实现一致：本步骤**只统计**已有语义名的覆盖，不生成任何业务名；
            # 生成中文业务名走数据源菜单「语义识别」（Harness 显式入口）。历史 note 写
            # "表/字段语义名由结构写入内置轻量模型批量生成"——与实现相反，会让用户以为
            # 接入完成后就有中文业务名（真机 410：0/316 且 DB 里 comment 等于技术名）。
            "接入阶段不生成业务名：表名沿用来源 Sheet 名、字段名沿用来源表头；"
            "需要中文业务名请走数据源菜单「语义识别」（Harness）显式入口。"
            "本步骤只统计已有语义名的覆盖情况。"
        ),
    }


async def _extract_and_save_file_business_questions(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> int:
    """文件接入过程中的业务问题提取（与 Harness 数据接入技能同契约）。

    依据表/字段语义与业务对象候选，用受治理的 business_question.generate
    提示词提取文件依据中明确表达的业务诉求，保存到业务问题集（按问题正文
    幂等去重）。失败只记日志，不阻断接入流程。返回新保存的问题数。
    """
    from services.ai_runtime.asset_registry import AssetRegistry
    from services.model_gateway import ModelGateway
    from services.tools.adapters.ontology.validation import (
        adapter_save_business_questions,
    )

    try:
        schema_rows = (
            await db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id == int(job.datasource_id)
                )
            )
        ).scalars().all()
        lines: List[str] = []
        relationships = ctx["checkpoint"].get("relationships") or {}
        key_candidates = relationships.get("key_candidates") or []
        objects = sorted({
            str(item.get("business_object") or "").strip()
            for item in key_candidates
            if isinstance(item, dict) and str(item.get("business_object") or "").strip()
        })
        if objects:
            lines.append("业务对象候选：" + "、".join(objects[:40]))
        for schema in schema_rows[:40]:
            name = str(schema.table_name or "").strip()
            display = str(getattr(schema, "table_comment", None) or "").strip()
            fields = [
                (
                    f"{str(column.get('name') or '')}"
                    f"({str(column.get('display_name') or '')})"
                )
                for column in (schema.columns or [])
                if isinstance(column, dict)
                and str(column.get("name") or "").strip()
                and column.get("synthetic") is not True
            ]
            header = name + (f"（{display}）" if display and display != name else "")
            lines.append(f"表 {header}：" + "、".join(fields[:30]))
        context_summary = "\n".join(lines)[:6000]
        if not context_summary:
            return 0

        snapshot = AssetRegistry().snapshot_for_run(int(job.project_id))
        payload = snapshot.prompt_snapshot.load_payload("business_question.generate")
        system_prompt = str(payload.get("system_prompt_template") or "").strip()
        if not system_prompt:
            return 0
        user_prompt = (
            "目标场景: 数据接入与本体建模\n"
            "复杂度要求: simple/professional/complex\n"
            "只提取文件依据中明确表达的业务诉求，最多 8 条；依据不足时少生成。\n\n"
            f"上下文:\n{context_summary}\n\n"
            '只输出 JSON 对象：{"questions": [...]}，每个元素含 question_text、title、'
            "question_type、complexity_level、scenario_type、priority、evidence_summary。"
        )
        gateway = ModelGateway(db)
        response = await gateway.invoke_text(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model_scene="lightweight",
            max_tokens=2048,
            temperature=0.1,
            metadata={
                "project_id": int(job.project_id),
                "task": "file_onboarding_business_questions",
                "job_id": job.job_id,
            },
            response_format={"type": "json_object"},
        )
        content = getattr(response, "content", response)
        raw = json.loads(str(content)) if isinstance(content, str) else content
        items = (
            raw.get("questions")
            if isinstance(raw, dict)
            else raw
            if isinstance(raw, list)
            else []
        )
        if not items:
            return 0
        result, _status, success = await adapter_save_business_questions(
            db,
            payload={
                "project_id": int(job.project_id),
                "question_set_name": f"文件接入业务问题 - 数据源 {job.datasource_id}",
                "questions": items,
            },
            conversation=None,
        )
        if not success:
            return 0
        count = int((result or {}).get("created_count") or len(items))
        if count:
            logger.info(
                "file onboarding job %s saved %s business questions",
                job.job_id,
                count,
            )
        return count
    except Exception as exc:
        logger.warning(
            "file onboarding job %s business question extraction failed: %s",
            job.job_id,
            exc,
        )
        return 0


async def _step_scan_relationship_clues(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    """模板化接入的关系线索扫描：只跑确定性值重叠扫描，不留决策、不写关系。

    为什么不复用 ``_step_analyze_relationships``：那一步带语义分析、候选核验与
    用户确认暂停，属于「AI 辅助」契约；模板化接入的契约是「确定性、无 AI、无决策
    暂停」。但完成校验要求多表项目有可回读的关系线索，否则建模会话会报
    「还没有表间关系线索」。这里用最便宜的方式把线索池落库，语义召回留给建模
    阶段的工具按需补跑（那时嵌入缓存已由后台任务预热）。

    性能：``enable_semantic_recall=False`` 只做有界采样（实测 24 表 / 411 列约
    1 秒，上限 80 表 / 160 列 / 4000 列对）；语义召回是单次耗时主因（411 列约
    102 秒），因此不放进接入流水线。
    失败不阻断接入：线索缺失由完成校验提示，Harness 可随时自行补扫。
    """
    from services.datasource_types import DOCUMENT_SOURCE_TYPES
    from services.tools.adapters.data_access import (
        adapter_profile_relationship_candidates,
    )

    project_id = int(job.project_id)
    structured_table_count = int(
        await db.scalar(
            select(func.count(TableSchema.id))
            .join(DataSource, TableSchema.data_source_id == DataSource.id)
            .where(
                DataSource.project_id == project_id,
                ~func.lower(DataSource.type).in_(sorted(DOCUMENT_SOURCE_TYPES)),
            )
        )
        or 0
    )
    if structured_table_count < 2:
        # 单表项目不存在跨表线索，扫描只会产生空运行记录
        return {
            "skipped": True,
            "reason": "项目结构化表少于 2 张，不存在跨表关系线索",
            "structured_table_count": structured_table_count,
        }

    source_ids = await _project_datasource_ids(db, project_id)
    profile, status, success = await adapter_profile_relationship_candidates(
        db,
        payload={
            "project_id": project_id,
            "datasource_ids": source_ids,
            # 接入流水线只需要「有可回读线索池」，整池留在库里由建模阶段分页回读
            "limit": 0,
            "enable_semantic_recall": False,
        },
        conversation=None,
    )
    if not success or not isinstance(profile, dict):
        error = (profile or {}).get("error") if isinstance(profile, dict) else profile
        logger.warning(
            "file onboarding job %s relationship clue scan failed: %s",
            job.job_id,
            str(error or status)[:200],
        )
        return {
            "profile_run_id": None,
            "clue_count": 0,
            "structured_table_count": structured_table_count,
            "scan_error": str(error or status)[:300],
            "note": "关系线索扫描未完成；线索缺失不阻断接入，可在建模阶段重新扫描。",
        }

    summary = dict(profile.get("summary") or {})
    return {
        "profile_run_id": profile.get("profile_run_id"),
        "clue_count": int(profile.get("candidate_count") or 0),
        "structured_table_count": structured_table_count,
        "table_count": int(summary.get("table_count") or 0),
        "pairs_evaluated": int(summary.get("pairs_evaluated") or 0),
        "tables_truncated": bool(summary.get("tables_truncated")),
        "pairs_truncated": bool(summary.get("pairs_truncated")),
        "clues_truncated": bool(summary.get("candidates_truncated")),
        "semantic_recall": False,
        "note": (
            "已用确定性值重叠扫描落库关系线索（未启用语义召回）；"
            "语义线索由建模阶段的工具按需补跑，可按 profile_run_id 分页回读线索池。"
        ),
    }


async def _step_analyze_relationships(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    from services.source_relationship_profiling import load_profile_run_pool
    from services.tools.adapters.data_access import (
        adapter_profile_relationship_candidates,
        adapter_resolve_relationship_candidate_reviews,
    )
    from services.tools.adapters.ontology.relations import (
        adapter_verify_relationship_candidates,
    )

    answers = _decision_answers_for(job, DECISION_RELATIONSHIP)
    cached = ctx["checkpoint"].get("relationship_analysis")
    if answers and isinstance(cached, dict):
        # 恢复路径：直接消费决策回答，不再重复执行 LLM 分析与核验
        auto_candidates = list(cached.get("auto_confirm_candidates") or [])
        confirmable = list(
            cached.get("confirmable_decision_candidates")
            or cached.get("confirmable_candidates") or []
        )
        confirmed = 0
        deferred = 0
        long_name_skipped = 0
        decisions: List[Dict[str, Any]] = []
        if not cached.get("auto_confirm_applied"):
            for candidate in auto_candidates:
                if _endpoint_names_exceed_fact_limit(candidate):
                    long_name_skipped += 1
                    continue
                decisions.append({
                    "source": candidate.get("source"),
                    "target": candidate.get("target"),
                    "action": "confirm",
                    "semantic_reason": (
                        f"AI 预确认：{str(candidate.get('reason') or candidate.get('semantic_reason') or '声明外键')}"
                    )[:300],
                })
            cached["auto_confirm_applied"] = True
        for index, candidate in enumerate(confirmable):
            answer = answers.get(f"rel:{index}")
            # 显式跳过视为暂缓，防止勾选「暂不处理」后仍按已选值确认
            if (
                answer is None
                or answer.get("skipped")
                or (answer.get("selected") or [None])[0] != "confirm"
            ):
                deferred += 1
                continue
            if _endpoint_names_exceed_fact_limit(candidate):
                long_name_skipped += 1
                continue
            decisions.append({
                "source": candidate.get("source"),
                "target": candidate.get("target"),
                "action": "confirm",
                "semantic_reason": str(candidate.get("reason") or candidate.get("semantic_reason") or "").strip() or None,
            })
        # 组合键候选：确认后为关系两侧物化平台合成连接键（__datagov_join_*），
        # 并以合成字段为端点写入单字段来源事实
        composite_candidates = list(cached.get("composite_candidates") or [])
        composite_confirmed: List[Dict[str, Any]] = []
        for index, candidate in enumerate(composite_candidates):
            answer = answers.get(f"comp:{index}")
            if (
                answer is not None
                and not answer.get("skipped")
                and (answer.get("selected") or [None])[0] == "confirm"
            ):
                composite_confirmed.append(candidate)
        composite_persisted = 0
        if composite_confirmed:
            from services.synthetic_row_identity import (
                persist_composite_relationship_facts,
            )

            try:
                composite_persisted = await persist_composite_relationship_facts(
                    db,
                    project_id=int(job.project_id),
                    datasource_id=int(job.datasource_id),
                    candidates=composite_confirmed,
                    user_id=int(job.created_by) if job.created_by else None,
                )
            except Exception as exc:  # 合成连接键落库失败不阻断决策消费，如实记录缺口
                logger.warning(
                    "file onboarding job %s composite fact persist failed: %s",
                    job.job_id,
                    exc,
                )
                composite_persisted = 0
        if decisions:
            resolve_result, _r_status, _r_success = await adapter_resolve_relationship_candidate_reviews(
                db,
                payload={
                    "project_id": int(job.project_id),
                    "decisions": decisions,
                    "user_id": int(job.created_by) if job.created_by else None,
                },
                conversation=None,
            )
            confirmed = int((resolve_result or {}).get("confirmed_count") or 0)
        # 业务问题提取：与 Harness 数据接入技能同契约，从表/字段语义与业务对象候选
        # 提取文件依据中明确表达的业务诉求（幂等保存，不打断关系消费）
        business_question_count = await _extract_and_save_file_business_questions(db, job, ctx)
        ctx["checkpoint"]["relationships"] = {
            **cached,
            "confirmed_count": confirmed,
            "deferred_count": deferred,
            "auto_confirmed_count": len(auto_candidates),
            "long_name_skipped_count": long_name_skipped,
            "composite_candidate_count": len(composite_candidates),
            "composite_confirmed_count": len(composite_confirmed),
            "composite_persisted_count": composite_persisted,
        }
        return {
            "profile_candidate_count": cached.get("profile_candidate_count") or 0,
            "semantic_candidate_count": cached.get("semantic_candidate_count") or 0,
            "verified_count": cached.get("verified_count") or 0,
            "rejected_count": cached.get("rejected_count") or 0,
            "cross_source_candidate_count": cached.get("cross_source_candidate_count") or 0,
            "confirmed_count": confirmed,
            "deferred_count": deferred,
            "auto_confirmed_count": len(auto_candidates),
            "long_name_skipped_count": long_name_skipped,
            "composite_candidate_count": len(composite_candidates),
            "composite_probed_count": cached.get("composite_probed_count") or 0,
            "composite_confirmed_count": len(composite_confirmed),
            "composite_persisted_count": composite_persisted,
            "composite_evidence_gap": bool(cached.get("composite_evidence_gap")),
            "composite_confirmed_candidates": composite_confirmed,
            "business_question_count": business_question_count,
            "note": (
                "高置信候选（声明外键+高匹配率）已由 AI 预确认写入；其余确认项写为人工来源事实，"
                "未确认的保留在接入结果中。组合键关联确认项已物化平台合成连接键"
                "（__datagov_join_*）并写入单字段来源事实"
            ),
        }

    # 跨数据源范围：新文件源 + 项目内既有数据源（文件型与非文件型），
    # 使同源/跨源关系候选都能被识别；非文件源无法物化全量行时按受控采样核验
    project_source_ids = await _project_datasource_ids(db, int(job.project_id))
    # 新文件源置顶：关系语义分析受字符预算约束，多表项目会按顺序截断，
    # 必须保证本次接入文件的表一定进入分析范围，而不是被既有数据源挤掉。
    ordered_source_ids = [
        int(job.datasource_id),
        *[item for item in project_source_ids if item != int(job.datasource_id)],
    ]
    profile, _p_status, _p_success = await adapter_profile_relationship_candidates(
        db,
        payload={
            "project_id": int(job.project_id),
            "datasource_ids": project_source_ids,
            # 接入流水线要消费完整候选池做核验（工具面默认只回 Top-N 分页）
            "limit": 0,
        },
        conversation=None,
    )
    # 工具面只回摘要 + 分页；流水线需要整池，按 profile_run_id 回读落库候选池。
    profile_candidates = await load_profile_run_pool(
        db,
        project_id=int(job.project_id),
        profile_run_id=int((profile or {}).get("profile_run_id") or 0),
    )
    # 关系语义分析（LLM 批量工具）已移除：文件接入只保留确定性值重叠画像与组合键探测，
    # 关系语义判断由 Harness 建模阶段按簇完成或模板导入确定性落地。
    semantic_relationships: List[Dict[str, Any]] = []
    key_candidates: List[Dict[str, Any]] = []
    semantic_analysis_error: str | None = None
    verified_candidates: List[Dict[str, Any]] = []
    rejected_count = 0
    if semantic_relationships:
        verification, _v_status, _v_success = await adapter_verify_relationship_candidates(
            db,
            payload={
                "project_id": int(job.project_id),
                "candidates": semantic_relationships,
            },
            conversation=None,
        )
        verified_candidates = list((verification or {}).get("verified_candidates") or [])
        rejected_count = len((verification or {}).get("rejected_candidates") or [])

    def _endpoint_datasource_id(candidate: Dict[str, Any]) -> int:
        source = candidate.get("source") if isinstance(candidate.get("source"), dict) else {}
        target = candidate.get("target") if isinstance(candidate.get("target"), dict) else {}
        source_id = int(source.get("datasource_id") or 0)
        target_id = int(target.get("datasource_id") or source_id)
        return source_id, target_id

    def _relationship_evidence(candidate: Dict[str, Any]) -> Dict[str, Any]:
        evidence = candidate.get("relationship_evidence")
        if not isinstance(evidence, dict):
            evidence = candidate.get("validation_evidence") or {}
        return evidence if isinstance(evidence, dict) else {}

    def _relationship_match_ratio(candidate: Dict[str, Any]) -> float:
        evidence = _relationship_evidence(candidate)
        matched = int(evidence.get("matched_source_distinct_count") or 0)
        total = int(
            evidence.get("source_sample_size")
            or evidence.get("source_distinct_count")
            or 0
        )
        return (matched / total) if total else 0.0

    async def _candidate_is_declared_fk(candidate: Dict[str, Any]) -> bool:
        # Trust the verifier's project-scoped exact FK lookup, never the candidate's reason text.
        evidence = _relationship_evidence(candidate)
        return evidence.get("scope") == "declared_foreign_key" and evidence.get("declared") is True

    # Schema declarations and controlled sample observations are independent evidence types.
    auto_confirm_candidates: List[Dict[str, Any]] = []
    confirmable_candidates: List[Dict[str, Any]] = []
    for candidate in verified_candidates:
        evidence = _relationship_evidence(candidate)
        if await _candidate_is_declared_fk(candidate):
            auto_confirm_candidates.append(candidate)
        else:
            confirmable_candidates.append(candidate)

    # 决策问题预算：按核验依据强度排序取前 10 条进入决策，其余保留在缓存中；
    # 决策清单与恢复路径必须使用同一份切片，避免回答错位
    confirmable_candidates.sort(
        key=lambda item: _relationship_match_ratio(item), reverse=True
    )
    confirmable_decision_candidates = confirmable_candidates[:10]

    cross_source_count = sum(
        1 for candidate in verified_candidates
        if _endpoint_datasource_id(candidate)[0] != _endpoint_datasource_id(candidate)[1]
    )
    cache = {
        "profile_candidate_count": len(profile_candidates),
        "semantic_candidate_count": len(semantic_relationships),
        "verified_count": len(verified_candidates),
        "rejected_count": rejected_count,
        "cross_source_candidate_count": cross_source_count,
        "verified_candidates": verified_candidates,
        "key_candidates": key_candidates,
        "analysis_datasource_ids": project_source_ids,
        "auto_confirm_candidates": auto_confirm_candidates,
        "confirmable_candidates": confirmable_candidates,
        "confirmable_decision_candidates": confirmable_decision_candidates,
        "auto_confirm_applied": False,
        "semantic_analysis_error": semantic_analysis_error,
    }
    # 组合键关系探测：单字段候选覆盖不了的多字段关联（如 订单号+行号、客户+物料）。
    # 候选确认后由合成连接键（__datagov_join_*）物化并写入单字段来源事实；
    # 来源事实模型本身仍保持单字段契约
    composite_candidates: List[Dict[str, Any]] = []
    composite_evidence_gap = False
    schema_rows = (
        await db.execute(
            select(TableSchema).where(TableSchema.data_source_id == int(job.datasource_id))
        )
    ).scalars().all()
    tables_with_fields: Dict[str, List[Dict[str, Any]]] = {}
    for schema in schema_rows:
        table_name = str(schema.table_name or schema.table_ref or "").strip()
        columns = [
            column
            for column in (schema.columns or [])
            if isinstance(column, dict)
            and str(column.get("name") or column.get("field_name") or "").strip()
            and column.get("synthetic") is not True
        ]
        if table_name and columns:
            tables_with_fields[table_name] = columns
    # 已核验的单字段候选已覆盖的表对不再重复探测组合键
    skip_pairs: set = set()
    for candidate in verified_candidates:
        source = candidate.get("source") if isinstance(candidate.get("source"), dict) else {}
        target = candidate.get("target") if isinstance(candidate.get("target"), dict) else {}
        source_table = str(source.get("table_name") or "").strip()
        target_table = str(target.get("table_name") or "").strip()
        if source_table and target_table and source_table != target_table:
            skip_pairs.add((source_table, target_table))
            skip_pairs.add((target_table, source_table))
    if len(tables_with_fields) >= 2:
        composite_candidates, composite_evidence_gap = await _probe_composite_candidates(
            db,
            datasource_id=int(job.datasource_id),
            tables_with_fields=tables_with_fields,
            skip_pairs=skip_pairs,
        )
    composite_probed_count = len(composite_candidates)
    # 决策问题预算：覆盖率最高的前 5 条进决策；探测总数在摘要中保留
    composite_candidates.sort(
        key=lambda item: -(item.get("composite_evidence") or {}).get("coverage") or 0.0
    )
    composite_candidates = composite_candidates[:5]
    cache["composite_candidates"] = composite_candidates
    cache["composite_probed_count"] = composite_probed_count
    cache["composite_evidence_gap"] = composite_evidence_gap
    ctx["checkpoint"]["relationship_analysis"] = cache
    ctx["checkpoint"]["relationships"] = {
        key: value for key, value in cache.items() if key not in ("verified_candidates", "auto_confirm_candidates", "confirmable_candidates")
    }
    # 高置信候选先落地（AI 预确认，人工来源事实），其余才暂停为决策点；
    # 表名/字段名超出事实列宽（1024）的端点确定性跳过，写入摘要而不是让库报错
    auto_applied = 0
    long_name_skipped = 0
    if auto_confirm_candidates:
        auto_decisions: List[Dict[str, Any]] = []
        for candidate in auto_confirm_candidates:
            if _endpoint_names_exceed_fact_limit(candidate):
                long_name_skipped += 1
                continue
            auto_decisions.append({
                "source": candidate.get("source"),
                "target": candidate.get("target"),
                "action": "confirm",
                "semantic_reason": (
                    f"AI 预确认：{str(candidate.get('reason') or candidate.get('semantic_reason') or '声明外键')}"
                )[:300],
            })
        if auto_decisions:
            resolve_result, _r_status, _r_success = await adapter_resolve_relationship_candidate_reviews(
                db,
                payload={
                    "project_id": int(job.project_id),
                    "decisions": auto_decisions,
                    "user_id": int(job.created_by) if job.created_by else None,
                },
                conversation=None,
            )
            auto_applied = int((resolve_result or {}).get("confirmed_count") or 0)
        cache["auto_confirm_applied"] = True
        ctx["checkpoint"]["relationship_analysis"] = cache
    if confirmable_candidates or composite_candidates:
        confirmable = confirmable_decision_candidates
        questions: List[Dict[str, Any]] = []
        for index, candidate in enumerate(confirmable):
            source = candidate.get("source") or {}
            target = candidate.get("target") or {}
            source_id, target_id = _endpoint_datasource_id(candidate)
            cross_tag = "跨数据源" if source_id != target_id else "同源"
            declared_fk = bool(await _candidate_is_declared_fk(candidate))
            # 高置信候选（声明外键或样本覆盖充分）默认建议「确认关联」，
            # 用户可在决策面板逐行改选或一键全部暂缓
            suggestion = (
                "confirm"
                if declared_fk or _relationship_match_ratio(candidate) >= 0.8
                else "defer"
            )
            source_full = (
                f"{source.get('datasource_id')}:{source.get('table_name')}.{source.get('field_name')}"
            )
            target_full = (
                f"{target.get('datasource_id')}:{target.get('table_name')}.{target.get('field_name')}"
            )
            questions.append({
                "id": f"rel:{index}",
                "header": f"关系候选 {index + 1}（{cross_tag}）",
                "question": (
                    f"{source.get('datasource_id')}:"
                    f"{_compact_identifier(source.get('table_name'), 20)}."
                    f"{_compact_identifier(source.get('field_name'), 28)} "
                    f"→ {target.get('datasource_id')}:"
                    f"{_compact_identifier(target.get('table_name'), 20)}."
                    f"{_compact_identifier(target.get('field_name'), 28)}，"
                    f"是否确认为来源关系？"
                ),
                "input_kind": "single_choice",
                "required": False,
                "suggestion": suggestion,
                "options": [
                    {"value": "confirm", "label": "确认关联", "description": "写入项目级来源事实（人工确认来源）"},
                    {"value": "defer", "label": "暂不处理", "description": "保留在接入结果中，之后仍可确认"},
                ],
                "detail": (
                    f"完整端点：{source_full} → {target_full}；"
                    f"{str(candidate.get('reason') or candidate.get('semantic_reason') or '受控样本核验通过')}"
                ),
            })
        for index, candidate in enumerate(composite_candidates):
            source = candidate.get("source") or {}
            target = candidate.get("target") or {}
            source_fields = "+".join(
                _compact_identifier(field, 16) for field in (source.get("fields") or [])
            )
            target_fields = "+".join(
                _compact_identifier(field, 16) for field in (target.get("fields") or [])
            )
            evidence = (
                candidate.get("composite_evidence")
                if isinstance(candidate.get("composite_evidence"), dict) else {}
            )
            coverage = evidence.get("coverage")
            coverage_text = (
                f"{float(coverage):.0%}" if isinstance(coverage, (int, float)) else "充分"
            )
            field_count = int(evidence.get("field_count") or 2)
            combo_tag = "三字段" if field_count >= 3 else "组合键"
            questions.append({
                "id": f"comp:{index}",
                "header": f"{combo_tag}关系候选 {index + 1}",
                "question": (
                    f"{_compact_identifier(source.get('table_name'), 20)}.({source_fields}) → "
                    f"{_compact_identifier(target.get('table_name'), 20)}.({target_fields})："
                    f"组合值样本唯一、覆盖 {coverage_text}，是否确认为组合键关联？"
                ),
                "input_kind": "single_choice",
                "required": False,
                "suggestion": "defer",
                "options": [
                    {"value": "confirm", "label": "确认组合键关联", "description": "平台物化合成连接键（__datagov_join_*）后写入来源事实"},
                    {"value": "defer", "label": "暂不处理", "description": "保留在接入结果中，之后仍可确认"},
                ],
                "detail": (
                    f"完整字段：{'+'.join(source.get('fields') or [])} → "
                    f"{'+'.join(target.get('fields') or [])}；"
                    f"{str(candidate.get('reason') or '组合键样本核验通过')}"
                ),
            })
        raise OnboardingDecisionPause(
            kind=DECISION_RELATIONSHIP,
            questions=questions,
            evidence={
                "candidate_count": len(verified_candidates),
                "cross_source_candidate_count": cross_source_count,
                "confirmable_count": len(confirmable),
                "auto_confirmed_count": auto_applied,
                "long_name_skipped_count": long_name_skipped,
                "composite_candidate_count": len(composite_candidates),
                "composite_probed_count": composite_probed_count,
                "composite_evidence_gap": composite_evidence_gap,
            },
        )
    business_question_count = await _extract_and_save_file_business_questions(db, job, ctx)
    return {
        "profile_candidate_count": len(profile_candidates),
        "semantic_candidate_count": len(semantic_relationships),
        "verified_count": len(verified_candidates),
        "rejected_count": rejected_count,
        "cross_source_candidate_count": cross_source_count,
        "confirmed_count": 0,
        "deferred_count": 0,
        "auto_confirmed_count": auto_applied,
        "long_name_skipped_count": long_name_skipped,
        "composite_candidate_count": len(composite_candidates),
        "composite_probed_count": composite_probed_count,
        "composite_confirmed_count": 0,
        "composite_persisted_count": 0,
        "composite_evidence_gap": composite_evidence_gap,
        "composite_confirmed_candidates": [],
        "business_question_count": business_question_count,
        "semantic_analysis_error": semantic_analysis_error,
        "note": "高置信候选（声明外键+高匹配率）已由 AI 预确认写入；其余候选待确认，未通过但两端齐全的已进入复核队列",
    }


async def _step_identify_primary_keys(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    relationships = ctx["checkpoint"].get("relationships") or {}
    # identities 形状：{field: {datasource_id, table_name, field_name}, business_object, reason}
    # 只处理当前数据源内的身份候选；其他数据源的候选在关系分析摘要中保留
    key_candidates = [
        item for item in (relationships.get("key_candidates") or [])
        if isinstance(item, dict)
    ]
    # 接入计划里用户在向导中确认的主键优先（无需再自动识别）；计划按 sheet_name 记，
    # 落库时需映射回真实 table_name（中文 Sheet 名会被翻译成英文表名）
    ingestion_plan = ctx["checkpoint"].get("ingestion_plan")
    plan_pk_by_sheet: Dict[str, List[str]] = {}
    if isinstance(ingestion_plan, dict):
        for item in (ingestion_plan.get("sheets") or []):
            if not isinstance(item, dict) or item.get("disposition") != "import":
                continue
            sheet_name = str(item.get("sheet_name") or "").strip()
            pk_fields = [
                str(field.get("source_name") or "").strip()
                for field in (item.get("fields") or [])
                if isinstance(field, dict) and field.get("is_primary_key") is True
            ]
            if sheet_name and pk_fields:
                plan_pk_by_sheet[sheet_name] = pk_fields
    # 按表聚合候选字段（只保留当前数据源内的候选）
    by_table: Dict[str, List[str]] = {}
    other_source_candidate_count = 0
    for item in key_candidates:
        field = item.get("field") if isinstance(item.get("field"), dict) else {}
        datasource_id = int(field.get("datasource_id") or 0)
        table_name = str(field.get("table_name") or "").strip()
        field_name = str(field.get("field_name") or "").strip()
        if not table_name or not field_name:
            continue
        if datasource_id and datasource_id != int(job.datasource_id):
            other_source_candidate_count += 1
            continue
        by_table.setdefault(table_name, [])
        if field_name not in by_table[table_name]:
            by_table[table_name].append(field_name)
    # 校验字段真实存在于 Schema（合成列如 __datagov_row_key 不参与身份识别）
    schema_result = await db.execute(
        select(TableSchema).where(TableSchema.data_source_id == int(job.datasource_id))
    )
    columns_by_table: Dict[str, set] = {}
    sheet_to_table: Dict[str, str] = {}
    field_original_to_name: Dict[Tuple[str, str], str] = {}
    for schema in schema_result.scalars().all():
        name = str(schema.table_name or schema.table_ref or "").strip()
        columns_by_table[name] = {
            str(column.get("name") or column.get("field_name") or "").strip()
            for column in (schema.columns or [])
            if isinstance(column, dict) and column.get("synthetic") is not True
        }
        sheet_to_table.setdefault(name, name)
        for column in (schema.columns or []):
            if not isinstance(column, dict):
                continue
            sheet = str((column.get("source_ref") or {}).get("sheet_name") or "").strip()
            if sheet:
                sheet_to_table.setdefault(sheet, name)
            tech = str(column.get("name") or column.get("field_name") or "").strip()
            original = str((column.get("source_ref") or {}).get("original_name") or "").strip()
            if tech and original:
                field_original_to_name[(name, original)] = tech
                field_original_to_name[(name, tech)] = tech
    # 接入计划主键：sheet_name → 真实 table_name、原始表头 → 技术列名后写 quality_identity_keys
    plan_pk_by_table: Dict[str, List[str]] = {}
    for sheet_name, pk_fields in plan_pk_by_sheet.items():
        table_name = sheet_to_table.get(sheet_name, sheet_name)
        plan_pk_by_table[table_name] = [
            field_original_to_name.get((table_name, field), field)
            for field in pk_fields
        ]
    valid_by_table: Dict[str, List[str]] = {}
    for table_name, fields in by_table.items():
        known = columns_by_table.get(table_name, set())
        valid_fields = [field for field in fields if field in known]
        if valid_fields:
            valid_by_table[table_name] = valid_fields
    from app.models import DatasourceRow
    from sqlalchemy import func as _func

    async def _field_unique_non_null(table_name: str, field: str) -> bool:
        """单字段在当前数据源物化行中全量唯一且非空（确定性身份依据）。"""
        row_total = int(
            await db.scalar(
                select(_func.count(DatasourceRow.id)).where(
                    DatasourceRow.datasource_id == int(job.datasource_id),
                    DatasourceRow.table_name == table_name,
                )
            )
            or 0
        )
        if row_total <= 0:
            return False
        distinct_total = int(
            await db.scalar(
                select(_func.count(_func.distinct(DatasourceRow.row_data[field].as_string()))).where(
                    DatasourceRow.datasource_id == int(job.datasource_id),
                    DatasourceRow.table_name == table_name,
                )
            )
            or 0
        )
        null_total = int(
            await db.scalar(
                select(_func.count(DatasourceRow.id)).where(
                    DatasourceRow.datasource_id == int(job.datasource_id),
                    DatasourceRow.table_name == table_name,
                    DatasourceRow.row_data[field].is_(None),
                )
            )
            or 0
        )
        return distinct_total == row_total and null_total == 0

    def _identity_field_priority(field: str) -> int:
        """名称模式命中字段的确定性优先级：独立 id/pk > id 后缀 > 其他业务键后缀。"""
        lowered = str(field or "").lower()
        if lowered in ("id", "pk", "uuid", "guid"):
            return 0
        if lowered.endswith("id"):
            return 1
        if lowered.endswith(("no", "code", "key", "uuid")):
            return 2
        return 3

    # AI 预确认评估：单候选 + 名称模式 + 全量唯一性（行已物化时验证）
    auto_by_table: Dict[str, List[str]] = {}
    uncertain_by_table: Dict[str, List[str]] = {}
    for table_name, fields in valid_by_table.items():
        single = len(fields) == 1
        name_match = any(IDENTITY_NAME_PATTERN.search(field) for field in fields)
        unique_verified = single and name_match and await _field_unique_non_null(table_name, fields[0])
        if unique_verified:
            auto_by_table[table_name] = fields
        else:
            uncertain_by_table[table_name] = fields

    # ── 确定性兜底：关系语义模型只给「关系端点表」发身份候选，叶子/明细/日志表常被漏掉 ──
    # 这些表往往有显而易见且唯一非空的 id/编码 列；用同一套名称模式+全量唯一性依据
    # 独立补齐，避免「一眼可见的主键」滞留在数据质量中心待确认。
    fallback_by_table: Dict[str, List[str]] = {}
    for table_name, known in columns_by_table.items():
        if table_name in by_table:
            continue  # 模型已给候选，不重复兜底
        matching = [field for field in known if IDENTITY_NAME_PATTERN.search(field)]
        if not matching:
            continue
        for field in sorted(matching, key=_identity_field_priority):
            if await _field_unique_non_null(table_name, field):
                fallback_by_table[table_name] = [field]
                break

    # 无任何可写候选（无模型候选、无确定性兜底、也无用户在接入计划里确认的主键）：如实完成，不阻塞
    if not valid_by_table and not fallback_by_table and not plan_pk_by_table:
        return {"candidate_count": 0, "confirmed_table_count": 0,
                "note": "未发现可提议的身份键候选；可在质量中心手动补全业务键"}

    # 业务键写入顺序：用户在接入计划里确认的主键优先 → AI 预确认 → 确定性兜底 → AI 建议
    datasource = await _load_datasource(
        db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
    )
    config = dict(datasource.config or {})
    identity_keys = dict(config.get("quality_identity_keys") or {})
    plan_confirmed = 0
    auto_confirmed = 0
    auto_suggested = 0
    fallback_applied = 0
    for table_name, fields in plan_pk_by_table.items():
        identity_keys[table_name] = {
            "fields": list(fields),
            "note": "用户在接入计划中确认的业务键",
            "confirmed_by": int(job.created_by) if job.created_by else None,
            "confirmed_at": _now_iso(),
        }
        plan_confirmed += 1
    for table_name, fields in auto_by_table.items():
        if table_name in plan_pk_by_table:
            continue
        identity_keys[table_name] = {
            "fields": list(fields),
            "note": "流水线 AI 预确认：单候选+名称模式+样本唯一性验证",
            "confirmed_by": None,
            "confirmed_at": _now_iso(),
        }
        auto_confirmed += 1
    for table_name, fields in fallback_by_table.items():
        if table_name in plan_pk_by_table:
            continue
        identity_keys[table_name] = {
            "fields": list(fields),
            "note": "确定性兜底：无模型候选，单字段+名称模式+全量唯一性验证",
            "confirmed_by": None,
            "confirmed_at": _now_iso(),
        }
        fallback_applied += 1

    answers = _decision_answers_for(job, DECISION_PRIMARY_KEY)
    confirmed = 0
    skipped = 0
    if answers and uncertain_by_table:
        # 兼容历史决策暂停：按用户选择写回（仅已答的表）
        for table_name, fields in uncertain_by_table.items():
            if table_name in plan_pk_by_table:
                continue
            answer = answers.get(f"pk:{table_name}")
            if answer is None or answer.get("skipped"):
                skipped += 1
                continue
            selected = [str(value) for value in (answer.get("selected") or [])]
            if not selected:
                skipped += 1
                continue
            identity_keys[table_name] = {
                "fields": selected,
                "note": "文件接入流水线主键识别步骤确认的业务键",
                "confirmed_by": int(job.created_by) if job.created_by else None,
                "confirmed_at": _now_iso(),
            }
            confirmed += 1
    else:
        # 新行为：AI 建议自动应用；用户可在数据质量中心「身份键补全」修改或清除
        for table_name, fields in uncertain_by_table.items():
            if table_name in plan_pk_by_table:
                continue
            identity_keys[table_name] = {
                "fields": list(fields),
                "note": "流水线 AI 建议自动应用；可在数据质量中心修改业务键",
                "confirmed_by": None,
                "confirmed_at": _now_iso(),
            }
            auto_suggested += 1

    config["quality_identity_keys"] = identity_keys
    datasource.config = config
    # 业务键同时写**表级 primary_key + 列级 business_key**（与页面/对话配置同一入口，
    # 见 services/table_identity.py）。只写 config 的话，导入时确认的业务键对
    # 本体建模（读列级）、质量评估（读列级）、健康检查（读表级）全都不可见
    # ——conv_6115f5f237e6 的 8 张表就是这么"配了、下游全不认"的。
    from sqlalchemy import select as _sa_select

    from app.models import TableSchema as _TableSchema
    from services.table_identity import apply_table_identity

    identity_synced = 0
    onboarding_schemas = (
        await db.execute(
            _sa_select(_TableSchema).where(
                _TableSchema.data_source_id == int(job.datasource_id)
            )
        )
    ).scalars().all()
    for onboarding_schema in onboarding_schemas:
        schema_table_name = str(getattr(onboarding_schema, "table_name", "") or "")
        entry = identity_keys.get(schema_table_name)
        fields = (
            list((entry or {}).get("fields") or [])
            if isinstance(entry, dict)
            else list(entry or [])
        )
        if not fields:
            continue
        applied = apply_table_identity(onboarding_schema, fields)
        if applied["applied"]:
            identity_synced += 1
    await db.commit()
    # 行合成身份跟随业务键重算：行已物化时立即生效（单条 UPDATE），
    # 未物化时由物化 worker 按当前业务键配置补齐
    from services.synthetic_row_identity import recompute_synthetic_row_identity

    for table_name, entry in identity_keys.items():
        fields = (
            list((entry or {}).get("fields") or [])
            if isinstance(entry, dict)
            else list(entry or [])
        )
        try:
            await recompute_synthetic_row_identity(
                db,
                datasource_id=int(job.datasource_id),
                table_name=table_name,
                fields=[str(field) for field in fields if str(field).strip()],
            )
        except Exception as exc:
            logger.warning(
                "file onboarding job %s synthetic identity recompute failed table=%s: %s",
                job.job_id,
                table_name,
                exc,
            )
    await db.commit()
    return {
        "candidate_count": len(valid_by_table) + len(fallback_by_table) + len(plan_pk_by_table),
        "confirmed_table_count": confirmed,
        "skipped_table_count": skipped,
        "plan_confirmed_table_count": plan_confirmed,
        "auto_confirmed_table_count": auto_confirmed,
        "auto_suggested_table_count": auto_suggested,
        "fallback_applied_table_count": fallback_applied,
        "other_source_candidate_count": other_source_candidate_count,
        "note": (
            f"接入计划确认 {plan_confirmed} 张表、AI 预确认 {auto_confirmed} 张表、"
            f"AI 建议自动应用 {auto_suggested} 张表、确定性兜底 {fallback_applied} 张表业务键；"
            "均可在数据质量中心的「身份键补全」中修改"
        ),
    }


async def _step_finalize_verify(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    from services.tools.adapters.data_access import adapter_fetch_schemas

    schemas_result, _status, _success = await adapter_fetch_schemas(
        db,
        payload={
            "project_id": int(job.project_id),
            "datasource_id": int(job.datasource_id),
        },
        conversation=None,
    )
    structure = ctx["checkpoint"].get("structure") or {}
    structure_tables_total = int(structure.get("tables_total") or 0)
    # fetch_schemas 按响应预算可能截断表明细，回读计数用 total_tables 全量口径
    fetched_total = int((schemas_result or {}).get("total_tables") or 0)
    # 表名清单以结构写入结果为准（fetch 明细可能截断）
    structure_tables = [
        item.get("table_name") or item.get("table_ref")
        for item in (structure.get("tables") or [])
        if isinstance(item, dict)
    ]
    structure_tables = [str(name) for name in structure_tables if name]
    # 辅助/文档 Sheet（README、字段字典等）按设计不落业务表，但会出现在回读
    # Schema 依据中，不属于持久化不一致；只校验业务表完整性与未登记表
    sheet_plans = ctx["checkpoint"].get("sheet_plans") or {}
    auxiliary_names = {
        str(name)
        for name, plan in sheet_plans.items()
        if isinstance(plan, dict) and not plan.get("include_as_table")
    }
    fetched_names = {
        str((schema.get("table_name") or schema.get("table_ref") or "")).strip()
        for schema in ((schemas_result or {}).get("schemas") or [])
        if isinstance(schema, dict)
    }
    # 回读明细可能是工作表原始名（中文 Sheet 名）或生成技术名，与持久化
    # TableSchema 的表名/中文注释对齐后再判定未登记表
    persisted_schemas = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(job.datasource_id)
            )
        )
    ).scalars().all()
    known_names = {
        str(name).casefold()
        for schema in persisted_schemas
        for name in (
            schema.table_name,
            getattr(schema, "table_comment", None),
        )
        if name and str(name).strip()
    }
    auxiliary_present = sum(1 for name in auxiliary_names if name in fetched_names)
    business_fetched = max(0, fetched_total - auxiliary_present)
    if structure_tables_total and business_fetched < structure_tables_total:
        raise OnboardingError(
            f"完成校验失败：结构写入登记 {structure_tables_total} 张表，"
            f"回读业务表只有 {business_fetched} 张，存在缺失"
        )
    unexpected = sorted(
        name
        for name in fetched_names
        if name not in auxiliary_names and str(name).casefold() not in known_names
    )
    if unexpected:
        raise OnboardingError(
            f"完成校验失败：回读发现 {len(unexpected)} 张未登记的表："
            f"{'、'.join(unexpected[:5])}，持久化状态不一致"
        )
    datasource = await _load_datasource(
        db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
    )
    processing = dict((datasource.config or {}).get("excel_processing") or {})
    rows_ready = bool(processing.get("rows_ready"))
    rows_pending = bool(processing.get("completion_pending") or not rows_ready)
    # 后台行物化失败必须让接入任务**失败**，不能报 completed（真机 410：任务 completed/100%
    # 而 `datasource_rows` 0 行，失败只躺在 worker 日志里）。错误由物化任务写入
    # `config.excel_processing.last_row_import_error`（见 tasks._record_row_import_failure）。
    row_import_error = str(processing.get("last_row_import_error") or "").strip()
    if row_import_error:
        raise OnboardingError("文件数据行导入失败，接入未完成：" + row_import_error[:300])
    final = {
        "tables_total": structure_tables_total or fetched_total,
        "tables": structure_tables,
        "storage_mode": structure.get("storage_mode"),
        "schema_recognition_report": structure.get("schema_recognition_report"),
        "rows_ready": rows_ready,
        "rows_pending": rows_pending,
        "relationship_candidates": ctx["checkpoint"].get("relationships") or {},
    }
    ctx["result"]["final"] = final
    # 说明/资料类 Sheet 不再由接入流水线自动派发知识提取任务：接入 Harness 会话
    # 已把 knowledge_extraction 作为可执行支持 Skill（context_assembly
    # ._active_supporting_skill_keys），按 ai-schema-recognition 的跨 Skill 交接
    # 在同一会话内完成；模板接入（无 AI）只做确定性结构接入，不静默起第二次会话。
    return {
        "tables_total": structure_tables_total or fetched_total,
        "rows_ready": rows_ready,
        "rows_pending": rows_pending,
        "auxiliary_sheets": sorted(
            str(name)
            for name, plan in (ctx["checkpoint"].get("sheet_plans") or {}).items()
            if isinstance(plan, dict) and not plan.get("include_as_table") and not plan.get("skip")
        ),
        "note": "接入契约字段已校验；数据行入库在后台完成后可发起质量评估",
    }


async def _resolve_template_layout(db: AsyncSession, job: FileOnboardingJob) -> str | None:
    """读取数据源上声明的模板表头类型（模板导入时由用户选择）。

    未声明（历史数据源）返回 None → 自动识别；非法值直接失败，不静默降级成推断。
    """
    from services.data_access_schema_refresh import normalize_header_layout

    datasource = await _load_datasource(
        db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
    )
    declared = (dict(datasource.config or {}) if datasource else {}).get("template_layout")
    try:
        return normalize_header_layout(declared)
    except ValueError as exc:
        raise OnboardingError(
            f"数据源上的模板表头类型配置不可用：{exc}；请在模板导入时重新选择表头类型。"
        ) from exc


async def _step_validate_template_format(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    """模板模式格式校验：结构级校验表头/字段名/类型行/主外键引用，错误即失败。

    原「上传弹框内手动检测格式」收敛为接入流水线的一个步骤；错误信息随步骤失败
    直接回显，前端分步进度弹框展示，上传弹框不再单独做预检。

    表头类型取数据源上声明的值：校验与解析必须同一口径，否则会出现「校验通过但
    解析成错行」的错位。
    """
    from services.template_excel import validate_template_format

    file_path = ctx["checkpoint"].get("file_path")
    if not file_path:
        raise OnboardingError("缺少文件路径，无法校验模板格式")
    header_layout = await _resolve_template_layout(db, job)
    check = validate_template_format(str(file_path), header_layout=header_layout)
    skipped_sheets = list(check.get("skipped_sheets") or [])
    ctx["checkpoint"]["skipped_sheets"] = skipped_sheets
    if not check.get("valid"):
        errors = [
            str(issue.get("message") or "").strip()
            for issue in (check.get("issues") or [])
            if issue.get("severity") == "error"
        ]
        detail = "；".join(errors[:5]) if errors else "格式校验未通过"
        if len(errors) > 5:
            detail += f"（共 {len(errors)} 项错误，仅展示前 5 项）"
        # 把当前生效的表头类型写进错误信息：用户改了模板类型后需要确认「这次到底按哪种解析」
        layout_label = str(check.get("layout_label") or "")
        raise OnboardingError(
            f"模板格式校验未通过（当前表头类型：{layout_label}）：{detail}"
        )
    preview = check.get("preview") or {}
    return {
        "valid": True,
        "table_count": preview.get("table_count"),
        "error_count": 0,
        "layout": check.get("layout"),
        "layout_label": check.get("layout_label"),
        "skipped_sheets": skipped_sheets,
        "warning_count": sum(
            1 for issue in (check.get("issues") or []) if issue.get("severity") != "error"
        ),
        "note": "模板格式校验通过（无结构级错误）",
    }


async def _step_write_structure_template(
    db: AsyncSession,
    job: FileOnboardingJob,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    """模板模式结构写入：按声明的表头类型确定性解析（含主外键），无 AI 翻译、无决策暂停。"""
    from services.template_excel import build_template_layout_plan, layout_label as layout_label_text
    from services.tools.adapters.data_access import adapter_analyze_structure

    file_path = ctx["checkpoint"].get("file_path")
    if not file_path:
        raise OnboardingError("缺少文件路径，无法解析模板")
    header_layout = await _resolve_template_layout(db, job)
    progress = ctx.get("progress")
    if progress is not None:
        await progress({
            "phase": "build_layout_plan",
            "phase_label": _PHASE_LABELS["build_layout_plan"],
            "current": 0,
            "total": 1,
        })
    plan = build_template_layout_plan(file_path, header_layout=header_layout)
    layout_decisions = plan["decisions"]
    if not layout_decisions:
        raise OnboardingError("模板解析未产出任何表结构")
    if progress is not None:
        await progress({
            "phase": "build_layout_plan",
            "phase_label": _PHASE_LABELS["build_layout_plan"],
            "current": 1,
            "total": 1,
        })
    # 单表文件：Sheet 名是技术名而数据源名是中文时，用数据源名当表的中文名（真机 490）
    template_datasource = await _load_datasource(
        db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
    )
    if template_datasource is not None:
        layout_decisions = _single_table_display_name_fallback(
            layout_decisions, str(getattr(template_datasource, "name", "") or "")
        )
    ctx["checkpoint"]["template_layout"] = plan["layout"]
    ctx["checkpoint"]["skipped_sheets"] = plan["skipped_sheets"]
    # 被跳过的说明/报告/字典 Sheet 要登记为**显式排除来源**：否则结构识别验收
    # （sheet_names vs 已落表）会把它们当成"缺少来源"，数据源停在
    # schema_recognition_incomplete——项目 116 的 AI 自主归一化导入就是这样收尾的。
    # 与 AI 辅助模式的 _step_write_structure 用同一套登记口径。
    skipped_names = [
        str(item.get("sheet_name") or "").strip()
        for item in plan["skipped_sheets"]
        if str(item.get("sheet_name") or "").strip()
    ]
    if skipped_names:
        template_datasource = await _load_datasource(
            db, project_id=int(job.project_id), datasource_id=int(job.datasource_id)
        )
        if template_datasource is not None:
            template_config = dict(template_datasource.config or {})
            template_config["schema_recognition_excluded_source_names"] = list(dict.fromkeys([
                *(template_config.get("schema_recognition_excluded_source_names") or []),
                *skipped_names,
            ]))
            template_datasource.config = template_config
            await db.commit()

    # 把布局决策落进 checkpoint（供 finalize 回读一致性校验消费）
    ctx["checkpoint"]["ingestion_plan"] = {
        "contract": "ingestion_plan_v1",
        "sheets": [
            {
                "sheet_name": str(d.get("sheet_name") or ""),
                "disposition": "import",
                "role": "business_data",
                "header_row": int(d.get("header_row") or 1),
                "data_start_row": int(d.get("data_start_row") or 2),
                "display_name": str(d.get("display_name") or d.get("sheet_name") or ""),
                "fields": [
                    {
                        "source_name": str(c.get("name") or ""),
                        "include": True,
                        "is_primary_key": bool(c.get("primary_key")),
                        "data_type": str(c.get("type") or "varchar"),
                        "display_name": str(c.get("display_name") or ""),
                    }
                    for c in (d.get("columns") or [])
                    if isinstance(c, dict)
                ],
            }
            for d in layout_decisions
        ],
    }

    if progress is not None:
        await progress({
            "phase": "persist_structure",
            "phase_label": _PHASE_LABELS["persist_structure"],
            "current": 0,
            "total": len(layout_decisions),
        })

    result, status, success = await adapter_analyze_structure(
        db,
        payload={
            "project_id": int(job.project_id),
            "datasource_id": int(job.datasource_id),
            "layout_plan": layout_decisions,
            "defer_row_import": True,
            "force_refresh": True,
            # 模板模式只写数据表：说明/报告/字段字典类 Sheet 按设计显式跳过（见 skipped_sheets），
            # 所以不能要求布局方案覆盖工作簿里的每个 Sheet。项目 115 实测：Agent 自己整理出的
            # 归一化文件里还带说明页与字段字典，结构写入被「多 Sheet Excel 的结构识别方案不完整」
            # 守卫拦下（job fob_1713beb0544d4f3a9046e51f），而步进的格式校验明明是 passed——
            # 校验通过、写入被守卫拒，这种自相矛盾必须消除。
            "allow_partial_structure_plan": True,
        },
        conversation=None,
    )
    if progress is not None:
        await progress({
            "phase": "persist_structure",
            "phase_label": _PHASE_LABELS["persist_structure"],
            "current": len(layout_decisions),
            "total": len(layout_decisions),
        })
    if not success or not isinstance(result, dict):
        error = (result or {}).get("error") if isinstance(result, dict) else str(result)
        raise OnboardingError(f"结构写入未完成：{error or status}")
    missing = [key for key in STRUCTURE_CONTRACT_FIELDS if key not in result]
    if missing:
        raise OnboardingError(f"结构写入结果缺少契约字段：{missing}")
    if int(result.get("tables_total") or 0) > 0:
        from services.datasource_catalog import reconcile_project_duplicate_visibility

        await reconcile_project_duplicate_visibility(
            db, project_id=int(job.project_id), imported_datasource_id=int(job.datasource_id),
        )
    ctx["checkpoint"]["structure"] = {
        key: result.get(key)
        for key in (
            "tables_total", "tables", "storage_mode", "schema_recognition_report",
            "structure_material", "summary",
        )
        if key in result
    }
    return {
        "tables_total": result.get("tables_total"),
        "storage_mode": result.get("storage_mode"),
        "new_tables": result.get("new_tables"),
        "updated_tables": result.get("updated_tables"),
        "layout": plan["layout"],
        "layout_label": layout_label_text(plan["layout"]),
        "skipped_sheets": plan["skipped_sheets"],
        "note": "按声明的模板表头类型确定性写入表结构（含主键/外键），未调用 AI",
    }


STEP_HANDLERS = {
    "parse_workbook": _step_parse_workbook,
    "build_ingestion_plan": _step_build_ingestion_plan,
    "classify_sheets": _step_classify_sheets,
    "write_structure": _step_write_structure,
    "materialize_rows": _step_materialize_rows,
    "translate_semantics": _step_translate_semantics,
    "analyze_relationships": _step_analyze_relationships,
    "identify_primary_keys": _step_identify_primary_keys,
    "finalize_verify": _step_finalize_verify,
}

TEMPLATE_STEP_HANDLERS = {
    "parse_workbook": _step_parse_workbook,
    "validate_template_format": _step_validate_template_format,
    "write_structure_template": _step_write_structure_template,
    "materialize_rows": _step_materialize_rows,
    "scan_relationship_clues": _step_scan_relationship_clues,
    "finalize_verify": _step_finalize_verify,
}


# ── Job 生命周期 ─────────────────────────────────────────────────────────
def _build_steps() -> List[Dict[str, Any]]:
    return [
        {
            "key": item["key"],
            "label": item["label"],
            "description": item["description"],
            "status": STEP_PENDING,
        }
        for item in STEP_DEFINITIONS
    ]


def _build_template_steps() -> List[Dict[str, Any]]:
    return [
        {
            "key": item["key"],
            "label": item["label"],
            "description": item["description"],
            "status": STEP_PENDING,
        }
        for item in TEMPLATE_STEP_DEFINITIONS
    ]


def _is_deadlock_error(exc: Exception) -> bool:
    """PostgreSQL 死锁（40P01）：并发事务行锁交叉，重试即可。"""
    orig = getattr(exc, "orig", None)
    if orig is None:
        return "deadlock" in str(exc).lower()
    name = type(orig).__name__
    return name == "DeadlockDetectedError" or "deadlock" in str(orig).lower()


async def _start_onboarding_job_once(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    user_id: int | None = None,
    auto_quality_assess: bool = False,
    mode: str = MODE_AI_ASSISTED,
) -> Dict[str, Any]:
    datasource = await _load_datasource(
        db, project_id=project_id, datasource_id=datasource_id
    )
    if str(datasource.type or "").strip().lower() not in FILE_DATASOURCE_TYPES:
        raise OnboardingError(f"当前数据源类型（{datasource.type}）不支持文件接入流水线")
    is_template = mode == MODE_TEMPLATE
    step_keys = TEMPLATE_STEP_KEYS if is_template else STEP_KEYS
    existing = (
        await db.execute(
            select(FileOnboardingJob).where(
                FileOnboardingJob.project_id == int(project_id),
                FileOnboardingJob.datasource_id == int(datasource_id),
                FileOnboardingJob.status.in_(ACTIVE_STATUSES),
            )
        )
    ).scalars().first()
    if existing is not None:
        # 进程重启会打断 BackgroundTasks runner，留下 running/queued 孤儿任务：
        # 长时间无更新的活跃任务视为已失联，重新排队并从断点恢复
        updated_at = existing.updated_at
        now = utc_now()
        stale = (
            updated_at is None
            or (now - updated_at).total_seconds() > STALE_JOB_SECONDS
        )
        if stale and existing.status in (STATUS_QUEUED, STATUS_RUNNING):
            existing.status = STATUS_QUEUED
            existing.updated_at = utc_now()
            await db.commit()
            return {"reused": True, "recovered": True, "job": serialize_onboarding_job(existing)}
        return {"reused": True, "job": serialize_onboarding_job(existing)}
    job = FileOnboardingJob(
        job_id=f"fob_{uuid4().hex[:24]}",
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        status=STATUS_QUEUED,
        mode=mode,
        current_step=step_keys[0],
        step_index=0,
        steps=_build_template_steps() if is_template else _build_steps(),
        checkpoint={"auto_quality_assess": bool(auto_quality_assess)},
        result={},
        created_by=int(user_id) if user_id else None,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return {"reused": False, "job": serialize_onboarding_job(job)}


async def start_onboarding_job(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    user_id: int | None = None,
    auto_quality_assess: bool = False,
    mode: str = MODE_AI_ASSISTED,
) -> Dict[str, Any]:
    """创建（或复用进行中的）接入流水线任务，返回序列化 job。

    用数据源级事务咨询锁串行化同一数据源的接入任务创建，避免与结构观测、
    托管编辑、变更提案等数据源级写操作在 data_sources/projects 行锁上交叉
    死锁；若仍撞上并发死锁（40P01），按 PostgreSQL 语义回滚后重试一次。
    """
    from services.source_change_lock import acquire_source_change_lock

    for attempt in (1, 2):
        # 数据源级事务咨询锁在 commit/rollback 时释放；重试必须重新获取，
        # 否则死锁回滚后第二次尝试失去串行化保护。
        await acquire_source_change_lock(db, int(datasource_id))
        try:
            return await _start_onboarding_job_once(
                db,
                project_id=project_id,
                datasource_id=datasource_id,
                user_id=user_id,
                auto_quality_assess=auto_quality_assess,
                mode=mode,
            )
        except DBAPIError as exc:
            if attempt == 1 and _is_deadlock_error(exc):
                logger.warning(
                    "file onboarding job create deadlocked (datasource=%s), retrying once",
                    datasource_id,
                )
                await db.rollback()
                continue
            raise
    raise RuntimeError("unreachable")



async def cancel_onboarding_job(
    db: AsyncSession,
    *,
    job_id: str,
    user_id: int | None = None,
) -> Dict[str, Any]:
    job = await _load_job(db, job_id)
    if job is None:
        raise OnboardingError("接入任务不存在")
    if job.status not in ACTIVE_STATUSES:
        raise OnboardingError(f"当前状态（{job.status}）不支持取消")
    # 挂起中的决策一并作废，避免取消后又被回答
    decision_id = (job.decision or {}).get("decision_id")
    if decision_id:
        review = (
            await db.execute(
                select(HumanReviewTask).where(
                    HumanReviewTask.review_task_id == str(decision_id)
                )
            )
        ).scalar_one_or_none()
        if review is not None and review.status == "pending":
            review.status = "superseded"
    job.status = STATUS_CANCELLED
    job.updated_at = utc_now()
    # 取消时把正在执行的步骤重置为失败，避免前端步骤一直转圈/计时
    job.steps = _steps_with_running_reset(job.steps, final_status=STEP_FAILED, error="任务已取消")
    await db.commit()
    return {"job": serialize_onboarding_job(job)}


async def pause_onboarding_job(
    db: AsyncSession,
    *,
    job_id: str,
    user_id: int | None = None,
) -> Dict[str, Any]:
    """暂停接入任务：挂起的决策一并作废，恢复后从断点重新执行当前步骤。"""
    job = await _load_job(db, job_id)
    if job is None:
        raise OnboardingError("接入任务不存在")
    if job.status not in {STATUS_QUEUED, STATUS_RUNNING, STATUS_AWAITING_DECISION}:
        raise OnboardingError(f"当前状态（{job.status}）不支持暂停")
    decision_id = (job.decision or {}).get("decision_id")
    if decision_id:
        review = (
            await db.execute(
                select(HumanReviewTask).where(
                    HumanReviewTask.review_task_id == str(decision_id)
                )
            )
        ).scalar_one_or_none()
        if review is not None and review.status == "pending":
            review.status = "superseded"
        job.decision = None
    job.status = STATUS_PAUSED
    job.updated_at = utc_now()
    # 暂停时把正在执行的步骤重置为 pending，避免前端步骤一直转圈；恢复后从当前步骤重新执行
    job.steps = _steps_with_running_reset(job.steps, final_status=STEP_PENDING)
    await db.commit()
    return {"job": serialize_onboarding_job(job)}


async def resume_onboarding_job(
    db: AsyncSession,
    *,
    job_id: str,
    user_id: int | None = None,
) -> Dict[str, Any]:
    """恢复暂停的接入任务：重新排队，由调用方重新拉起 runner 从断点继续。"""
    job = await _load_job(db, job_id)
    if job is None:
        raise OnboardingError("接入任务不存在")
    if job.status != STATUS_PAUSED:
        raise OnboardingError(f"当前状态（{job.status}）不支持恢复")
    job.status = STATUS_QUEUED
    job.updated_at = utc_now()
    await db.commit()
    return {"job": serialize_onboarding_job(job)}


async def requeue_stale_relationship_analysis(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> str | None:
    """行物化完成后回补关系识别。

    文件行物化可能晚于关系识别步骤（行物化任务仍在后台排队时）：关系识别当时
    没有行依据，语义候选全部被核验拒绝，导致接入结果一条关系都没有。
    行到位后，找到该项目该数据源最近完成、且关系步骤未产出任何已核验/
    已确认候选的接入任务，从关系识别步骤重新排队，由调用方拉起 runner。
    返回重新排队的 job_id；没有需要回补的任务时返回 None。
    """
    job = (
        await db.execute(
            select(FileOnboardingJob)
            .where(
                FileOnboardingJob.project_id == int(project_id),
                FileOnboardingJob.datasource_id == int(datasource_id),
                FileOnboardingJob.status == STATUS_COMPLETED,
            )
            .order_by(FileOnboardingJob.id.desc())
            .limit(1)
        )
    ).scalars().first()
    if job is None:
        return None
    rel = (job.result or {}).get("analyze_relationships") or {}
    if not isinstance(rel, dict):
        return None
    semantic_count = int(rel.get("semantic_candidate_count") or 0)
    verified_count = int(rel.get("verified_count") or 0)
    confirmed_count = int(rel.get("confirmed_count") or 0)
    if semantic_count <= 0 or verified_count > 0 or confirmed_count > 0:
        return None
    analyze_index = STEP_KEYS.index("analyze_relationships")
    job.status = STATUS_QUEUED
    job.decision = None
    job.step_index = analyze_index
    job.current_step = "analyze_relationships"
    job.progress = int(analyze_index / len(STEP_KEYS) * 100)
    job.error = None
    job.completed_at = None
    job.updated_at = utc_now()
    steps = copy.deepcopy(job.steps or [])
    for step in steps[analyze_index:]:
        step["status"] = STEP_PENDING
        step["started_at"] = None
        step["finished_at"] = None
        step["summary"] = None
        step["error"] = None
    job.steps = _json_safe(steps)
    await db.commit()
    logger.info(
        "file onboarding job %s requeued for relationship reanalysis (rows now available)",
        job.job_id,
    )
    return str(job.job_id)


async def retry_onboarding_job(
    db: AsyncSession,
    *,
    job_id: str,
    user_id: int | None = None,
) -> Dict[str, Any]:
    job = await _load_job(db, job_id)
    if job is None:
        raise OnboardingError("接入任务不存在")
    if job.status != STATUS_FAILED:
        raise OnboardingError(f"当前状态（{job.status}）不支持重试，仅失败任务可重试")
    index = max(0, int(job.step_index or 0))
    steps = copy.deepcopy(job.steps or [])
    if index < len(steps):
        steps[index]["status"] = STEP_PENDING
        steps[index]["error"] = None
    job.steps = steps
    job.error = None
    # 重试必须让用户**能重新决策**：历史实现保留 `decision.answers`，重试会把同一条（可能坏的）
    # 答案再喂给同一个步骤，于是永远停在同一处报错（真机 410：`fob_2b3dd6…` 连续两次逐字相同的
    # "接入计划解析失败：Expecting property name …"，用户只能新建任务）。这里清空答案并
    # 把已批准的复核任务放回 pending，让失败的那一步重新产出决策、可再次回答。
    decision = dict(job.decision or {})
    decision_id = str(decision.get("decision_id") or "")
    # 答案的**权威副本在复核任务**（`answer_onboarding_decision` 把它写进
    # `HumanReviewTask.result_payload`，runner 恢复时再读回 `job.decision`），所以这里必须
    # **无条件**重开复核任务——只清 `job.decision["answers"]` 是不够的（真机 410：第一次修法
    # 就被"answers 为空但 result_payload 仍在"绕过，retry 依旧逐字同错）。
    if decision_id:
        from app.models import HumanReviewTask

        review = (
            await db.execute(
                select(HumanReviewTask).where(HumanReviewTask.review_task_id == decision_id)
            )
        ).scalar_one_or_none()
        if review is not None and (review.status != "pending" or review.result_payload):
            review.status = "pending"
            review.result_payload = None
    if decision.get("answers") or decision.get("answered"):
        decision["answers"] = []
        decision["answered"] = False
        job.decision = decision
    job.status = STATUS_QUEUED
    job.current_step = STEP_KEYS[index] if index < len(STEP_KEYS) else None
    job.updated_at = utc_now()
    await db.commit()
    return {"job": serialize_onboarding_job(job)}


async def answer_onboarding_decision(
    db: AsyncSession,
    *,
    job_id: str,
    decision_id: str,
    answer: Any,
    user_id: int | None = None,
) -> Dict[str, Any]:
    """校验并记录决策回答；调用方随后应重新拉起 runner 从断点继续。"""
    from services.ai_runtime.user_input_contract import normalize_ask_answer

    job = await _load_job(db, job_id)
    if job is None:
        raise OnboardingError("接入任务不存在")
    decision = job.decision or {}
    if job.status != STATUS_AWAITING_DECISION:
        raise OnboardingError("当前任务没有等待回答的决策")
    if str(decision.get("decision_id") or "") != str(decision_id):
        raise OnboardingError("决策不存在或已处理")
    questions = list(decision.get("questions") or [])
    if not questions:
        raise OnboardingError("决策缺少问题契约，无法校验回答")
    normalized = normalize_ask_answer(answer, questions)
    answers = list(normalized.get("answers") or [])
    review = (
        await db.execute(
            select(HumanReviewTask).where(
                HumanReviewTask.review_task_id == str(decision_id)
            )
        )
    ).scalar_one_or_none()
    if review is None or review.status != "pending":
        raise OnboardingError("决策已处理或已失效")
    review.status = "approved"
    review.result_payload = {
        "decision": {
            "answers": answers,
            "answered_by": int(user_id) if user_id else None,
            "answered_at": _now_iso(),
        }
    }
    review.resolved_at = utc_now()
    job.decision = {**decision, "answers": answers, "answered": True}
    # 从断点继续：step_index 不变，runner 重跑当前步骤并消费答案
    job.status = STATUS_QUEUED
    job.updated_at = utc_now()
    await db.commit()
    return {"job": serialize_onboarding_job(job)}


async def _trigger_auto_quality_assess(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> None:
    """接入完成后自动发起数据质量评估（后台队列，不阻塞接入任务）。

    与质量评估入口同口径：解析 revision → create_or_resume → 入队 → 记录提交。
    任何异常都不影响接入任务已完成的状态，只记录告警。
    """
    from services.quality_execution.run_service import (
        QualityRunService,
        enqueue_quality_run,
        resolve_quality_revisions,
    )

    try:
        source_revision, schema_revision = await resolve_quality_revisions(
            db, project_id=int(project_id), datasource_id=int(datasource_id)
        )
    except ValueError:
        logger.warning(
            "auto quality assess skipped: datasource %s not found", datasource_id
        )
        return
    try:
        service = QualityRunService(db)
        run = await service.create_or_resume(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            source_revision=source_revision,
            schema_revision=schema_revision,
            check_keys=[],
            scan_scope="full",
            enable_ai_summary=True,
        )
        if run.status != "queued":
            # 已有进行中的质量评估或已评估过同一 revision，不重复排队
            return
        task_id = enqueue_quality_run(run.run_id)
        if task_id:
            await service.record_submission(run.run_id, task_id=task_id)
        else:
            await service.fail_submission(
                run.run_id, message="质量任务未进入执行队列，请确认 quality worker 可用后重新评估。"
            )
        await db.commit()
        logger.info(
            "auto quality assess enqueued for datasource %s: run=%s",
            datasource_id,
            run.run_id,
        )
    except Exception as exc:  # 兜底：自动评估失败不阻断接入任务
        logger.warning(
            "auto quality assess failed for datasource %s: %s", datasource_id, exc
        )


# ── Runner ───────────────────────────────────────────────────────────────
async def run_onboarding_job(job_id: str) -> None:
    """执行（或恢复执行）接入流水线。自开会话、每步落库，可安全重复拉起。"""
    async with AsyncSessionLocal() as db:
        job = await _load_job(db, job_id)
        if job is None:
            logger.warning("file onboarding job not found: %s", job_id)
            return
        if job.status not in (STATUS_QUEUED,):
            return  # running/awaiting_decision/completed/failed/cancelled 均不重复执行
        job.status = STATUS_RUNNING
        if job.started_at is None:
            job.started_at = utc_now()
        job.updated_at = utc_now()
        await db.commit()

        # 模板模式用确定性步骤序列（无 AI、无决策暂停），AI 辅助模式用完整流水线
        is_template = str(job.mode or MODE_AI_ASSISTED) == MODE_TEMPLATE
        step_keys = TEMPLATE_STEP_KEYS if is_template else STEP_KEYS
        step_handlers = TEMPLATE_STEP_HANDLERS if is_template else STEP_HANDLERS

        index = max(0, min(int(job.step_index or 0), len(step_keys) - 1))
        # JSON 列按对象身份比较：本地一律深拷贝，落库时重新赋值
        steps = copy.deepcopy(job.steps or [])
        checkpoint = copy.deepcopy(job.checkpoint or {})
        result = copy.deepcopy(job.result or {})
        ctx: Dict[str, Any] = {"checkpoint": checkpoint, "result": result}
        while index < len(step_keys):
            # 协作式暂停：提交后属性过期，此处读到的是数据库最新状态；
            # 被暂停时在步骤边界让路，恢复后从断点继续
            if job.status == STATUS_PAUSED:
                logger.info("file onboarding job %s paused at step boundary", job_id)
                return
            key = step_keys[index]
            step = steps[index] if index < len(steps) else None
            if not isinstance(step, dict) or str(step.get("key") or "") != key:
                # 步骤拓扑变更（如模板化接入新增确定性线索扫描步骤）后恢复旧 job 时，
                # 落库的 steps 数组还是上一版的槽位：按当前定义重建该槽位，避免用
                # 旧 key/label 渲染正在执行的步骤（界面显示与实际执行错位）。
                step = {
                    "key": key,
                    "label": STEP_LABELS.get(key, key),
                    "description": STEP_DESCRIPTIONS.get(key, ""),
                    "status": STEP_PENDING,
                }
            if index < len(steps):
                steps[index] = step
            else:
                steps.append(step)
            step["status"] = STEP_RUNNING
            step["started_at"] = _now_iso()
            step["error"] = None
            # 清掉上一次尝试留下的阶段进度（重试/恢复时不能展示旧 N/M）
            step["progress"] = None
            job.current_step = key
            job.progress = int(index / len(step_keys) * 100)
            job.steps = _json_safe(copy.deepcopy(steps))
            job.checkpoint = _json_safe(copy.deepcopy(checkpoint))
            await db.commit()
            # 长步骤注入阶段进度上报器：步骤执行期间用独立会话写 job.steps[i].progress，
            # 结束时本循环用终态 steps 整体覆盖（终态优先）。
            ctx["progress"] = (
                _make_progress_reporter(job_id, key) if key in _PROGRESS_STEPS else None
            )
            try:
                summary = await step_handlers[key](db, job, ctx)
            except OnboardingDecisionPause as pause:
                if not (pause.questions or []):
                    # 空决策点会让界面没有任何可操作项（隐性卡死），
                    # 转为可见失败，用户可重试该步骤而不是无提示地等待
                    step["status"] = STEP_FAILED
                    step["error"] = "决策点缺少问题契约（内部错误），可重试当前步骤"
                    step["progress"] = None
                    job.steps = _json_safe(copy.deepcopy(steps))
                    job.status = STATUS_FAILED
                    job.error = step["error"]
                    job.updated_at = utc_now()
                    await db.commit()
                    logger.error(
                        "file onboarding job %s produced empty decision at %s (%s)",
                        job_id, key, pause.kind,
                    )
                    return
                # 先落 checkpoint：处理器在暂停前缓存的中间产物（如关系分析结果）
                # 必须在恢复路径可见，避免决策回答后重复执行昂贵的 LLM 分析
                job.checkpoint = _json_safe(copy.deepcopy(checkpoint))
                job.result = _json_safe(copy.deepcopy(result))
                await _persist_decision(db, job, step, steps, pause)
                logger.info(
                    "file onboarding job %s paused at %s (%s)",
                    job_id, key, pause.kind,
                )
                return
            except OnboardingError as exc:
                step["status"] = STEP_FAILED
                step["error"] = str(exc)
                step["progress"] = None
                job.steps = _json_safe(copy.deepcopy(steps))
                job.status = STATUS_FAILED
                job.error = str(exc)
                job.updated_at = utc_now()
                await db.commit()
                logger.warning("file onboarding job %s failed at %s: %s", job_id, key, exc)
                return
            except Exception as exc:  # 兜底：任何未预期异常按可重试失败处理
                logger.exception("file onboarding job %s crashed at %s", job_id, key)
                step["status"] = STEP_FAILED
                step["error"] = f"未预期异常：{exc}"
                step["progress"] = None
                job.steps = _json_safe(copy.deepcopy(steps))
                job.status = STATUS_FAILED
                job.error = f"{key} 执行异常：{exc}"
                job.updated_at = utc_now()
                await db.commit()
                return
            step["status"] = STEP_COMPLETED
            step["finished_at"] = _now_iso()
            step["summary"] = _json_safe(summary)
            step["progress"] = None
            result[key] = summary
            index += 1
            job.step_index = index
            job.progress = int(index / len(step_keys) * 100)
            job.steps = _json_safe(copy.deepcopy(steps))
            job.checkpoint = _json_safe(copy.deepcopy(checkpoint))
            job.result = _json_safe(copy.deepcopy(result))
            job.current_step = step_keys[index] if index < len(step_keys) else None
            await db.commit()
        job.status = STATUS_COMPLETED
        job.completed_at = utc_now()
        job.decision = None
        job.updated_at = utc_now()
        await db.commit()
        logger.info("file onboarding job %s completed", job_id)
        # 接入完成后自动质量评估：上传弹框勾选「接入完成后自动数据质量评估」时，
        # 后台排队评估，不打扰用户；失败只记录告警，不影响接入完成态。
        if bool((checkpoint or {}).get("auto_quality_assess")):
            await _trigger_auto_quality_assess(
                db,
                project_id=int(job.project_id),
                datasource_id=int(job.datasource_id),
            )


# ── 序列化 ───────────────────────────────────────────────────────────────
def _current_step_phase_progress(job: FileOnboardingJob) -> Dict[str, Any]:
    """取当前步骤的阶段进度（phase / phase_label / current / total / sheet_name）。

    进度由步骤执行期间的独立会话写入 steps[i]["progress"]；这里提到 job 顶层，前端
    不需要遍历 steps 就能显示「解析到第 N/100 张表」。
    """
    current_key = str(job.current_step or "")
    if not current_key:
        return {}
    for item in job.steps or []:
        if not isinstance(item, dict) or str(item.get("key") or "") != current_key:
            continue
        progress = item.get("progress")
        if not isinstance(progress, dict):
            return {}
        return {
            "phase": progress.get("phase"),
            "phase_label": progress.get("phase_label"),
            "current": progress.get("current"),
            "total": progress.get("total"),
            "sheet_name": progress.get("sheet_name"),
        }
    return {}


def serialize_onboarding_job(job: FileOnboardingJob) -> Dict[str, Any]:
    decision = job.decision or {}
    phase_progress = _current_step_phase_progress(job)
    return {
        "job_id": job.job_id,
        "project_id": job.project_id,
        "datasource_id": job.datasource_id,
        "status": job.status,
        "mode": job.mode or MODE_AI_ASSISTED,
        "current_step": job.current_step,
        "step_index": job.step_index,
        "progress": job.progress,
        # 阶段进度（解析到第 N/100 张表、写入到第 N 张表）；无阶段进度时为 None
        "phase": phase_progress.get("phase"),
        "phase_label": phase_progress.get("phase_label"),
        "current": phase_progress.get("current"),
        "total": phase_progress.get("total"),
        "phase_sheet_name": phase_progress.get("sheet_name"),
        "steps": job.steps or [],
        "decision": {
            "decision_id": decision.get("decision_id"),
            "kind": decision.get("kind"),
            "step": decision.get("step"),
            "questions": decision.get("questions") or [],
            "evidence": decision.get("evidence") or {},
            "answered": bool(decision.get("answered")),
            "answers": decision.get("answers") or [],
        },
        "result": job.result or {},
        "error": job.error,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }

