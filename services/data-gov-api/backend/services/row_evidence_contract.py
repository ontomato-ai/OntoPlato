"""行级溯源 / 引文契约的唯一实现（S1 + P1-B，2026-10-15 收敛为一份）。

为什么要有这个模块：同一条契约原先**只实现在 `structure_normalization.import_normalized_workbook`
的"新建数据源"分支**里，而带 `mode` 的文件型目标在适配器里会走**托管分支**
（`managed_workbook_import.import_template_workbook_into_managed_source`），那条路径
从不抽 `_row_evidence`、也从不写 `config.file_import_evidence` —— 于是
① 文档抽取的"逐字引文校验率"在主路径上根本不存在；
② `structure_normalization` 里那份实现还因为把 `TableSchema.datasource_id`
（正确字段是 `data_source_id`）的 `AttributeError` 吞在宽 `except` 里而**从未生效**。
两条路径现在都调 `apply_row_evidence_contract()`，只有这一份口径。

契约（`import_normalized_workbook/TOOL.md` 与 `structure-normalization/SKILL.md` 同口径）：
- 归一化工作簿可带保留 Sheet `_row_evidence`（列 `sheet_name | row_index | file_name |
  file_id | paragraph | section | quote`）；
- 平台剥离该 Sheet（不建表）、把每行证据合并进 `TableSchema.semantic_metadata.row_evidence`；
- 逐字引文用 `verify_staging_row_evidence` 做**确定性**子串校验，命中记
  `evidence_verified=True`、对不上记 `False`、无法判定记 unknown（不假装通过）；
- 结果摘要写进 `datasource.config["file_import_evidence"]`：
  `rows_with_evidence / rows_quote_verified / rows_quote_mismatch / rows_quote_unknown /
  quote_verified_rate`，供导入体检、前端与 AI 读侧共用。
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from app.log_config import get_logger

logger = get_logger(__name__)


def _summarize(verify_payload: list[dict[str, Any]]) -> Dict[str, Any]:
    verified = mismatch = unknown = 0
    for table in verify_payload:
        for value in (table.get("row_evidence") or {}).values():
            if not isinstance(value, Mapping):
                unknown += 1
                continue
            flag = value.get("evidence_verified")
            if flag is True:
                verified += 1
            elif flag is False:
                mismatch += 1
            else:
                unknown += 1
    total = verified + mismatch + unknown
    return {
        "rows_with_evidence": total,
        "rows_quote_verified": verified,
        "rows_quote_mismatch": mismatch,
        "rows_quote_unknown": unknown,
        "quote_verified_rate": round(verified / total, 4) if total else None,
    }


async def apply_row_evidence_contract(
    db,
    *,
    project_id: int,
    datasource: Any,
    file_path: str,
    result: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """把工作簿里的 `_row_evidence` 落成行级依据 + 引文校验率；没有该 Sheet 时返回 None。

    `result` 传入时会写 `row_evidence` / `row_evidence_summary` / `row_evidence_unmatched_sheets`
    / `row_evidence_error`（与旧的散落实现同键）。**任何异常都只记 traceback 与错误键，
    不影响已完成的结构接入**——但绝不再静默（`logger.exception`）。
    """
    from sqlalchemy import select

    from app.models import TableSchema
    from services.structure_normalization import extract_row_evidence_sheet

    row_evidence = extract_row_evidence_sheet(file_path)
    if not row_evidence:
        return None
    try:
        schemas = (
            await db.execute(
                # 字段名是 `data_source_id`（模型定义）——写 `datasource_id` 会 AttributeError，
                # 而这类错误一旦被宽 except 吞掉，整块回写就会"常年静默失效"。
                select(TableSchema).where(
                    TableSchema.data_source_id == int(datasource.id)
                )
            )
        ).scalars().all()
        # 双键索引：`table_name` **与** `table_comment`（表中文名）。
        # 2026-10-15 真机（14 表/169 行引文）：全新导入把 Sheet 名当"表中文名"写进
        # `table_comment`，`table_name` 是平台生成的技术名 `table_xxxx`；此时
        # `MATCH_BY_table_name = 0/14`、`MATCH_BY_table_comment = 14/14` ——
        # 只按表名对齐会把**整批证据静默丢弃**（`file_import_evidence` 整键不落）。
        def _match_key(value: Any) -> str:
            return str(value or "").strip().casefold()

        schema_by_table: Dict[str, Any] = {}
        for item in schemas:
            for key in (_match_key(item.table_name), _match_key(item.table_comment)):
                if key:
                    schema_by_table.setdefault(key, item)
        verify_payload = [
            {
                "table_name": name,
                "row_evidence": {str(index): value for index, value in by_index.items()},
            }
            for name, by_index in row_evidence.items()
            if _match_key(name) in schema_by_table
        ]
        if verify_payload:
            try:
                from services.tools.adapters.attachment import verify_staging_row_evidence

                verify_payload = await verify_staging_row_evidence(
                    db, project_id=int(project_id), tables=verify_payload
                )
            except Exception as exc:  # 校验失败只记录，不影响接入结论
                logger.warning("[row_evidence] 引文校验失败: %s", exc)

        applied: Dict[str, int] = {}
        for table in verify_payload:
            name = str(table.get("table_name") or "")
            schema = schema_by_table.get(_match_key(name))
            if schema is None:
                continue
            metadata = dict(schema.semantic_metadata or {})
            merged = dict(metadata.get("row_evidence") or {})
            merged.update(dict(table.get("row_evidence") or {}))
            metadata["row_evidence"] = merged
            schema.semantic_metadata = metadata
            applied[name] = len(merged)

        summary: Optional[Dict[str, Any]] = None
        if applied:
            await db.commit()
            if result is not None:
                result["row_evidence"] = applied
            summary = _summarize(verify_payload)
            if result is not None:
                result["row_evidence_summary"] = summary
            datasource.config = {
                **dict(datasource.config or {}),
                "file_import_evidence": summary,
            }
            await db.commit()

        unmatched = sorted(set(row_evidence) - set(applied))
        if unmatched and result is not None:
            result["row_evidence_unmatched_sheets"] = unmatched
        if unmatched:
            # 不静默：证据存在却没能对齐到任何表时，必须留下可查痕迹（否则等于丢弃）。
            logger.warning(
                "[row_evidence] 有 %d 个证据 Sheet 未能对齐到任何表：%s",
                len(unmatched),
                unmatched[:8],
            )
            datasource.config = {
                **dict(datasource.config or {}),
                "file_import_evidence_unmatched_sheets": unmatched,
            }
            await db.commit()
        return summary
    except Exception as exc:  # noqa: BLE001 - 附加价值，失败不回滚已完成的接入
        logger.exception("[row_evidence] 行级依据落库失败: %s", exc)
        try:
            await db.rollback()
        except Exception:  # pragma: no cover - rollback 失败不再掩盖原始错误
            logger.exception("[row_evidence] rollback 失败")
        if result is not None:
            result["row_evidence_error"] = str(exc)
        return None


__all__ = ["apply_row_evidence_contract"]
