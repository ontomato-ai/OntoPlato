"""文件型数据源的「导入结果体检」：把来源事实与平台事实放到一起，一次看清对不对。

为什么需要它（2026-10-15 真机三连坑）：
- 20 万行 CSV **静默丢了 133,334 行**，平台对外显示"成功"；
- `file_import_report` 长期为 NULL（"如实报告"不可观测）；
- AI 拿"平台声明 66,666 = 平台落库 66,666"自证成"无缺口、不需要动作"（源文件其实 20 万行）。

根因是**没有一个地方把「来源 → 归一化 → 落库」三方差摆在一起**。本模块只做"读侧聚合"：
不新增状态、不改数据，把已有事实（导入报告 / 准入记录 / 归一化校验 / 声明行数）与
活跃落库行数、表与字段中文名覆盖、身份定稿覆盖算成一个结论块，供 AI 读侧与前端共用。

口径（唯一事实源，改这里就够）：
- `source_rows`（来源事实）：优先归一化校验的 `source_data_rows`，其次导入报告的
  `total_row_count`，再次准入记录的 `total_row_count`；
- `normalized_rows`（归一化产物）：归一化校验的 `target_data_rows`，其次导入报告 `accepted_row_count`；
- `persisted_rows`（平台事实）：`datasource_rows` 中 `row_state != 'deleted'` 的实际计数；
- `expected_persisted = source_rows - excluded_rows`；**三方差不为零即 `rows_consistent=False`**。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, DatasourceRow, TableSchema
from services.datasource_types import FILE_SOURCE_TYPES


def _int_or_none(value: Any) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _positive_int_or_none(value: Any) -> Optional[int]:
    """行数口径：**0/负数一律当"没这个信息"**。

    真机教训（ds 497）：某源 `admission.total_row_count=0`、落库 20 万行 → 若把 0 当成"来源 0 行"，
    体检会算出"多出 20 万行"，看起来像严重异常，其实只是**缺来源依据**。
    """
    parsed = _int_or_none(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def _text(value: Any) -> str:
    return str(value or "").strip()


def _column_has_chinese_name(column: Mapping[str, Any]) -> bool:
    for key in ("display_name", "semantic_name", "name_zh", "business_name"):
        if _text(column.get(key)):
            return True
    return False


def _table_has_chinese_name(table: Any) -> bool:
    comment = _text(getattr(table, "table_comment", ""))
    table_name = _text(getattr(table, "table_name", ""))
    # 表中文名缺失的历史形态：注释为空，或注释就是技术表名本身（英文名）
    return bool(comment) and comment != table_name


def _verification_row_counts(verification: Mapping[str, Any]) -> tuple[Optional[int], Optional[int], str]:
    """从归一化无损校验里取 `(来源行数, 目标行数, 依据)`。

    真机教训（2026-10-15，验证者实测 196 个文件源）：`template_normalization_verification`
    的行数**不在顶层**，而在 `groups[]` 里 ——
    `{rule, source_sheets, target_sheets, groups:[{source_data_rows, target_data_rows, ...}]}`；
    顶层有该键的 **0 个**、groups 内有 **29 个**。原实现只读顶层 → `normalized_rows` **196/196 全为 null**，
    号称的"来源→归一化→落库三方对账"实际只有两方；ds 497 明明记着
    `groups[0].source_data_rows=200000 / target_data_rows=200000`，却被判成"缺依据"。
    """
    top_source = _positive_int_or_none(verification.get("source_data_rows"))
    top_target = _positive_int_or_none(verification.get("target_data_rows"))
    if top_source is not None and top_target is not None:
        return top_source, top_target, "normalization_verification"

    source = top_source
    target = top_target
    groups = verification.get("groups")
    if isinstance(groups, (list, tuple)):
        group_source = 0
        group_target = 0
        seen_group = False
        for group in groups:
            if not isinstance(group, Mapping):
                continue
            group_source += _positive_int_or_none(group.get("source_data_rows")) or 0
            group_target += _positive_int_or_none(group.get("target_data_rows")) or 0
            seen_group = True
        if seen_group:
            if source is None and group_source:
                source = group_source
            if target is None and group_target:
                target = group_target
            if source is not None or target is not None:
                return source, target, "normalization_verification.groups"
    if source is None and target is None:
        return None, None, "unknown"
    return source, target, "normalization_verification"


def _health_for_source(
    datasource: DataSource,
    *,
    persisted_rows: int,
    tables: Sequence[Any],
    deleted_rows: int = 0,
) -> dict[str, Any]:
    config = dict(datasource.config or {})
    report = config.get("file_import_report") if isinstance(config.get("file_import_report"), Mapping) else {}
    admission = config.get("file_import_admission") if isinstance(config.get("file_import_admission"), Mapping) else {}
    verification = (
        config.get("template_normalization_verification")
        if isinstance(config.get("template_normalization_verification"), Mapping)
        else {}
    )
    processing = config.get("excel_processing") if isinstance(config.get("excel_processing"), Mapping) else {}
    provenance = config.get("source_provenance") if isinstance(config.get("source_provenance"), Mapping) else {}
    evidence = config.get("file_import_evidence") if isinstance(config.get("file_import_evidence"), Mapping) else {}
    provenance_kind = _text(provenance.get("source_kind"))
    # 无损单元格校验的适用性（2026-10-15）：文档抽取没有单元格可对，**不能声称"通过无损校验"**；
    # 它的确定性验收依据是逐字引文（见 file_import_evidence.quote_verified_rate）。
    lossless_verification = (
        "passed"
        if verification
        else "not_applicable_document_extraction"
        if provenance_kind == "document_extraction"
        else "missing"
    )

    # 「来源事实」的取值顺序（**不能**用落库数当来源数，否则就是自证）：
    # ① 导入报告里显式记的 `source_row_count`（两条写入路径都会写：工作簿=输入行数、物化=准入扫描行数）；
    # ② 归一化无损校验的来源行数（顶层或 `groups[]`，见 `_verification_row_counts`）；
    # ③ 导入报告的 total_row_count；④ 准入记录的 total_row_count。
    verification_source, verification_target, verification_basis = _verification_row_counts(verification)
    admission_total = _positive_int_or_none(admission.get("total_row_count"))
    # ② 归一化校验的来源行数**可能是抽样**（真机 ds 177：`groups` 求和只有 116，而准入记 94478、
    #    落库 94265）——把抽样当来源会算出"多出 +94149 行"的假结论，比"少报"更有害。
    #    判据：明显小于落库行数、或明显小于准入总数 → 视为抽样，**不采信**（basis 照样留痕）。
    if verification_source is not None and (
        (persisted_rows and verification_source < persisted_rows)
        or (admission_total and verification_source < admission_total)
    ):
        verification_basis = f"{verification_basis}（抽样，未采信）"
        verification_source = None
        verification_target = None
    source_rows = (
        _positive_int_or_none(report.get("source_row_count"))
        or verification_source
        or _positive_int_or_none(report.get("total_row_count"))
        or admission_total
    )
    source_rows_basis = (
        "import_report.source_row_count"
        if _positive_int_or_none(report.get("source_row_count")) is not None
        else verification_basis
        if verification_source is not None
        else "import_report.total_row_count"
        if _positive_int_or_none(report.get("total_row_count")) is not None
        else "admission_scan.total_row_count"
        if admission_total is not None
        else "unknown"
    )
    # 归一化行数：优先归一化校验记的目标行数（顶层或 `groups[]`）；
    # 没有独立归一化步骤时（托管工作簿本身就是归一化产物）就等于输入的源行数——
    # **不是**落库数（`accepted_row_count` 是落库数，不能当这个用）。
    normalized_rows = verification_target or _positive_int_or_none(report.get("source_row_count"))
    normalized_rows_basis = (
        verification_basis
        if verification_target is not None
        else "import_report.source_row_count"
        if _positive_int_or_none(report.get("source_row_count")) is not None
        else "unknown"
    )
    excluded_rows = (
        _int_or_none(report.get("excluded_row_count"))
        or _int_or_none(admission.get("skipped_problem_row_count"))
        or 0
    )
    # 用户在平台内**主动删除**的行（软删）算"有交代"，但**只用于解释缺口**：
    # `explained_deleted = min(删除行数, max(0, 应有 - 活跃))`。
    # 这样删除**永远不会凭空造出 surplus**（真机 ds 458：3232 活跃 + 1 删除 vs 来源 3232，
    # 若直接相加会判"多出 1 行"）；而 ds 78/177 那种"活跃少、删除补上"的形态仍能判一致。
    deleted_rows = int(deleted_rows or 0)
    expected_persisted = None if source_rows is None else max(0, source_rows - excluded_rows)
    explained_deleted = (
        0
        if expected_persisted is None
        else min(deleted_rows, max(0, int(expected_persisted) - int(persisted_rows)))
    )
    accounted_rows = int(persisted_rows) + explained_deleted

    # 分级判定（2026-10-15 真机反馈后新增）：不能把"记录过期 / 多行"混进"丢行"。
    # 事件：巡检脚本把 `persisted >= source` 的行也判「❌ 丢行」并按 `abs(delta)` 求和，
    # 头条数字 334112 里只有 775 行是真实少行，其余 333337 是"多出/记录过期"（ds 494 的旧准入排除计数、
    # ds 497 的 source_rows=0），差 431 倍——给用户点单的数字必须是可用的。
    if source_rows is None:
        row_consistency_status = "unknown"
    elif accounted_rows == expected_persisted:
        row_consistency_status = "consistent"
    elif excluded_rows > 0 and accounted_rows >= source_rows:
        # 落库已达来源行数，却还记着"排除了 N 行"→ 记录来自补齐前，不是本次导入
        row_consistency_status = "stale_exclusion_record"
    elif accounted_rows < int(expected_persisted or 0):
        row_consistency_status = "shortfall"
    else:
        row_consistency_status = "surplus"
    rows_consistent: Optional[bool] = (
        None if source_rows is None else row_consistency_status == "consistent"
    )

    tables_total = len(tables)
    tables_without_chinese_name = [ _text(t.table_name) for t in tables if not _table_has_chinese_name(t)]
    columns_total = 0
    columns_without_chinese_name = 0
    for table in tables:
        for column in (getattr(table, "columns", None) or []):
            if not isinstance(column, Mapping):
                continue
            columns_total += 1
            if not _column_has_chinese_name(column):
                columns_without_chinese_name += 1
    # 身份口径统一走 services/table_identity.py：用户确认业务键 > 表级声明主键 > 列级标记。
    # 并且尊重「排除身份校验」——用户明确排除的表不再报 identity_not_declared
    # （此前这两件事各读各的，配了业务键健康检查仍报、排除又没人读）。
    from services.table_identity import resolve_table_identity

    identity_config = datasource.config if isinstance(datasource.config, dict) else {}
    tables_without_identity: list[str] = []
    for table in tables:
        identity = resolve_table_identity(table, config=identity_config)
        if identity["excluded"]:
            continue
        if not identity["fields"]:
            tables_without_identity.append(_text(table.table_name))

    issues: list[dict[str, str]] = []
    if row_consistency_status in {"shortfall", "surplus"}:
        delta = accounted_rows - int(expected_persisted or 0)
        # 措辞必须与符号一致：真机 AI 亲自纠正过"应有 66666、实际只有 200000（差 +133334）"这句自相矛盾
        comparison = (
            f"实际 {accounted_rows} 行（活跃 {persisted_rows} + 已删除 {deleted_rows}），"
            f"比应有 {expected_persisted} 行**多** {delta:+d} 行"
            if delta > 0
            else f"实际 {accounted_rows} 行（活跃 {persisted_rows} + 已删除 {deleted_rows}），"
            f"比应有 {expected_persisted} 行**少** {abs(delta)} 行"
        )
        issues.append({
            "code": "row_count_mismatch",
            "message": (
                f"落库行数与来源不一致：来源 {source_rows} 行 - 记录排除 {excluded_rows} 行 = "
                f"应有 {expected_persisted} 行，{comparison}；请以源文件为准核对"
            ),
        })
    elif row_consistency_status == "stale_exclusion_record":
        # 数据本身没丢：落库已达来源行数，只是记录里那条"排除 N 行"是补齐前的旧值。
        # 单独一个 code，避免调用方/用户把它当成"丢行"（真机 ds 494 就是这种形态）。
        issues.append({
            "code": "stale_exclusion_record",
            "message": (
                f"落库 {persisted_rows} 行已达到来源行数 {source_rows} 行，但记录里仍写着"
                f"「排除 {excluded_rows} 行」——这条排除计数来自**补齐前的旧记录**，不是本次导入的结果。"
                f"数据本身没有缺行；重导一次即可把记录刷新成事实。"
            ),
        })
    if row_consistency_status == "unknown":
        issues.append({
            "code": "source_row_count_unknown",
            "message": "缺少来源行数依据（既无归一化校验记录也无导入报告），无法判断是否丢行；请以源文件为准核对一次",
        })
    if excluded_rows and row_consistency_status != "stale_exclusion_record":
        issues.append({
            "code": "rows_excluded",
            "message": (
                f"有 {excluded_rows} 行被按问题行排除，原因："
                f"{_text(report.get('exclusion_reason')) or '未记录（历史导入只有计数）'}"
            ),
        })
    if deleted_rows:
        # 主动删除不算丢行，但必须让读者看见"这部分去哪了"，否则"活跃行数 < 来源行数"看起来仍像丢行。
        issues.append({
            "code": "rows_deleted_by_user",
            "message": (
                f"有 {deleted_rows} 行在平台内被**主动删除**（软删，可追溯）"
                + (f"，其中 {explained_deleted} 行用于解释当前缺口" if explained_deleted else "")
                + f"；活跃 {persisted_rows} + 解释缺口 {explained_deleted} = {accounted_rows} 行。"
            ),
        })
    if tables_without_chinese_name:
        issues.append({
            "code": "table_chinese_name_missing",
            "message": (
                f"{len(tables_without_chinese_name)} 张表没有中文业务名"
                f"（例：{'、'.join(tables_without_chinese_name[:3])}）—— 用户只会看到英文技术表名"
            ),
        })
    if tables_without_identity:
        issues.append({
            "code": "identity_not_declared",
            "message": (
                f"{len(tables_without_identity)} 张表没有业务键（例：{'、'.join(tables_without_identity[:3])}），"
                "下游发布需要身份规则"
            ),
        })
    mismatch_rows = _int_or_none(evidence.get("rows_quote_mismatch")) or 0
    if mismatch_rows:
        issues.append({
            "code": "quote_mismatch",
            "message": (
                f"{mismatch_rows} 行的原文引文在来源文件里找不到（抽取可能有误，或来源已变）；"
                "这类行不能当作「有依据」"
            ),
        })

    return {
        "datasource_id": int(datasource.id),
        "datasource_name": _text(datasource.name),
        "type": _text(datasource.type),
        "source_rows": source_rows,
        "source_rows_basis": source_rows_basis,
        "normalized_rows": normalized_rows,
        "normalized_rows_basis": normalized_rows_basis,
        "persisted_rows": persisted_rows,
        "deleted_rows": deleted_rows,
        "deleted_rows_explaining_gap": explained_deleted,
        "accounted_rows": accounted_rows,
        "excluded_rows": excluded_rows,
        "expected_persisted_rows": expected_persisted,
        "row_delta": None if expected_persisted is None else accounted_rows - expected_persisted,
        "rows_consistent": rows_consistent,
        # 分级结论（消费方应以此为准做"丢行/多行/记录过期/缺依据"区分，别只看 rows_consistent）：
        #   consistent | shortfall(真实少行) | surplus(多出) | stale_exclusion_record(记录过期) | unknown(缺依据)
        "row_consistency_status": row_consistency_status,
        "rows_missing": (
            max(0, int(expected_persisted or 0) - accounted_rows)
            if row_consistency_status == "shortfall"
            else 0
        ),
        "table_count": tables_total,
        "tables_without_chinese_name_count": len(tables_without_chinese_name),
        "columns_total": columns_total,
        "columns_without_chinese_name_count": columns_without_chinese_name,
        "tables_without_identity_count": len(tables_without_identity),
        "declared_rows": sum(_int_or_none(getattr(t, "row_count", None)) or 0 for t in tables),
        "processing_stage": _text(processing.get("stage")),
        "ingestion_status": _text(config.get("ingestion_status")),
        "source_provenance_kind": provenance_kind,
        "has_import_report": bool(report),
        "lossless_verification": lossless_verification,
        "quote_verified_rate": evidence.get("quote_verified_rate"),
        "quote_mismatch_rows": _int_or_none(evidence.get("rows_quote_mismatch")),
        "evidence_rows": _int_or_none(evidence.get("rows_with_evidence")),
        "issues": issues,
        "healthy": row_consistency_status == "consistent" and not issues,
    }


async def build_project_import_health(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Optional[Iterable[int]] = None,
) -> dict[int, dict[str, Any]]:
    """给项目下的**文件型**数据源算一份导入体检表（3 条聚合查询，与数据源数量无关）。

    返回 `{datasource_id: health}`；非文件型数据源不在此列（关系型源只存结构与受控采样，
    没有"全量落库"这件事，用行数对账没有意义）。
    """
    wanted = {int(item) for item in (datasource_ids or []) if item is not None}
    sources = [
        source
        for source in (
            await db.execute(
                select(DataSource).where(DataSource.project_id == int(project_id))
            )
        ).scalars().all()
        if _text(source.type).lower() in FILE_SOURCE_TYPES
        and (not wanted or int(source.id) in wanted)
    ]
    if not sources:
        return {}

    ids = [int(source.id) for source in sources]
    # 两条聚合：活跃行数 + **当前修订内被删除的行数**。
    # ⚠️ 口径细化（2026-10-15 真机 ds 485 复算）：`replace` 模式每次重导都会把上一版行
    # **软删**，那些行属于**旧 data_revision**，是历史而不是"当前内容的交代"——把全部软删行
    # 算进去会得出 `surplus`（323 活跃 + 1291 历史软删 > 来源 323）。
    # 只把"当前修订里被删掉的行"（用户主动删行）计入交代。
    current_revisions = {
        int(source.id): getattr(source, "current_data_revision_id", None) for source in sources
    }
    active_counts: dict[int, int] = {}
    deleted_counts: dict[int, int] = {}
    for datasource_id, row_state, revision_id, count in (
        await db.execute(
            select(
                DatasourceRow.datasource_id,
                DatasourceRow.row_state,
                DatasourceRow.data_revision_id,
                func.count(DatasourceRow.id),
            )
            .where(DatasourceRow.datasource_id.in_(ids))
            .group_by(
                DatasourceRow.datasource_id,
                DatasourceRow.row_state,
                DatasourceRow.data_revision_id,
            )
        )
    ).all():
        key = int(datasource_id or 0)
        amount = int(count or 0)
        if str(row_state or "") == "deleted":
            # 含 NULL：老源没有修订概念时，用户删的行与当前修订都是 None，同样算交代。
            if revision_id == current_revisions.get(key):
                deleted_counts[key] = deleted_counts.get(key, 0) + amount
        else:
            active_counts[key] = active_counts.get(key, 0) + amount
    tables_by_source: dict[int, list[Any]] = {source_id: [] for source_id in ids}
    for table in (
        await db.execute(
            select(TableSchema).where(TableSchema.data_source_id.in_(ids))
        )
    ).scalars().all():
        tables_by_source.setdefault(int(table.data_source_id), []).append(table)

    return {
        int(source.id): _health_for_source(
            source,
            persisted_rows=active_counts.get(int(source.id), 0),
            deleted_rows=deleted_counts.get(int(source.id), 0),
            tables=tables_by_source.get(int(source.id), []),
        )
        for source in sources
    }


__all__ = ["build_project_import_health"]
