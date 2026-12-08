"""Deterministic admission checks for file-backed datasource imports.

The original uploaded file remains the source evidence.  This module only
classifies parsed rows before they enter the managed ``DatasourceRow`` plane;
it never decides a business exception on behalf of a user.
"""

from __future__ import annotations

import json
import hashlib
from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from services.data_row_quality import validate_row_values


ADMISSION_STATUS_AUTO_ACCEPTED = "auto_accepted"
ADMISSION_STATUS_AWAITING_DECISION = "awaiting_decision"

ACTION_EXCLUDE_PROBLEM_ROWS = "exclude_problem_rows"
ACTION_USE_PHYSICAL_ROW_IDENTITY = "use_physical_row_identity"
ACTION_CANCEL_IMPORT = "cancel_import"

# `possible_layout_note` 来自 `_looks_like_layout_note` 的布局启发式（"疑似说明/备注/尾注行"）：
# 误报率高，而且**用户对这类行没有可处置动作** —— 它本来就不是业务数据，自动排除即可。
# 它不该把整批导入停下来等人工确认（真机 2026-10-13：客户 Excel 的说明/尾注行触发了
# 「文件导入待确认」，但界面上其它检查全绿，用户看不出任何问题、也不知道要确认什么）。
NON_BLOCKING_ROW_ISSUE_CODES = frozenset({"possible_layout_note"})

_FORMAL_DATA_BLOCKED_INGESTION_STATUSES = {
    "file_import_admission_scanning": "文件数据正在进行准入预检",
    # 2026-10-14（S6）：`file_import_awaiting_decision` / `_admission_cancelled` /
    # `_admission_source_changed` 三种"等用户确认"的状态**已退役**，不再作为读取/写入/
    # 发布的门禁——新导入不会再进入这些状态；存量数据源按"下次物化时自动处置"对待，
    # 不做兼容阻塞（否则老数据源会永远读不了）。
    "file_import_completed_without_accepted_rows": "文件没有通过准入的正式数据行",
}

_FORMAL_DATA_BLOCKED_PROCESSING_STAGES = {
    "admission_scanning": "文件数据正在进行准入预检",
    # 同上：awaiting_admission_decision / admission_cancelled / admission_source_changed
    # 三个"等用户确认"的阶段已退役，不再阻塞。
    "rows_pending_materialization": "文件业务行尚未完成物化",
    "materialization_queued": "文件业务行尚未完成物化",
    "materialization_queue_unavailable": "文件业务数据行入库任务尚未可用",
    "row_importing": "文件业务行正在物化",
}

_LAYOUT_NOTE_PREFIXES = (
    "note",
    "notes",
    "remark",
    "remarks",
    "注",
    "说明",
    "备注",
    "单位",
    "填表",
    "数据来源",
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _is_document_sheet(table_name: str) -> bool:
    """说明/报告/字典类 Sheet 名（含英文技术名）：这些 Sheet **不建表**，因此**不计入来源行数**。

    2026-10-15 真机：`数据质量检查`/`README` 这类 Sheet 会被解析器喂进准入扫描，
    计入 `total_row_count` 后来源行数被系统性抬高（ds 33/41/61/81 的"少 14 行"全是这个假缺口）。
    判据复用模板校验的同一份正则，避免两处口径漂移。
    """
    from services.template_excel import DOCUMENT_SHEET_NAME_RE, _PLATFORM_RESERVED_SHEETS

    name = _text(table_name)
    if not name:
        return False
    if name in _PLATFORM_RESERVED_SHEETS:
        return True
    return bool(DOCUMENT_SHEET_NAME_RE.search(name))


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def file_import_formal_data_block_reason(config: Mapping[str, Any] | None) -> str | None:
    """Return why a file datasource cannot be read as formal managed data."""

    source_config = dict(config or {})
    ingestion_status = _text(source_config.get("ingestion_status"))
    if ingestion_status in _FORMAL_DATA_BLOCKED_INGESTION_STATUSES:
        return _FORMAL_DATA_BLOCKED_INGESTION_STATUSES[ingestion_status]
    processing = source_config.get("excel_processing")
    processing = dict(processing) if isinstance(processing, Mapping) else {}
    stage = _text(processing.get("stage"))
    if stage in _FORMAL_DATA_BLOCKED_PROCESSING_STAGES:
        return _FORMAL_DATA_BLOCKED_PROCESSING_STAGES[stage]
    if stage == "completed" and processing.get("rows_ready") is False:
        return "文件没有通过准入的正式数据行"
    return None


def _column_name(column: Mapping[str, Any]) -> str:
    return _text(column.get("name") or column.get("column_name"))


def primary_key_fields(schema: Mapping[str, Any]) -> list[str]:
    """Return only explicitly declared identity fields.

    Filename, row order, and an LLM guess are not business identity evidence.
    A caller can explicitly approve physical-row identity later when a file has
    no declared key.
    """

    raw_primary_key = schema.get("primary_key")
    if isinstance(raw_primary_key, str):
        fields = [_text(raw_primary_key)] if _text(raw_primary_key) else []
    elif isinstance(raw_primary_key, (list, tuple, set)):
        fields = [_text(value) for value in raw_primary_key if _text(value)]
    else:
        fields = []
    if fields:
        return list(dict.fromkeys(fields))

    for column in schema.get("columns") or []:
        if not isinstance(column, Mapping) or not column.get("primary_key"):
            continue
        name = _column_name(column)
        if name:
            fields.append(name)
    return list(dict.fromkeys(fields))


def _looks_like_layout_note(values: Mapping[str, Any]) -> bool:
    """Conservatively flag likely footer/annotation rows for user review."""

    populated = [value for value in values.values() if not _is_empty(value)]
    if len(populated) != 1:
        return False
    value = populated[0]
    if not isinstance(value, str):
        return False
    normalized = "".join(value.strip().casefold().split())
    return any(normalized.startswith(prefix) for prefix in _LAYOUT_NOTE_PREFIXES)


def _issue(
    *,
    table_name: str,
    row_index: int,
    code: str,
    field: str | None = None,
    message: str = "",
) -> dict[str, Any]:
    return {
        "code": code,
        "field": field,
        "message": message,
        "row_index": int(row_index),
        "severity": "error",
        "source_row_ref": {
            "contract": "file_import_admission_row/v1",
            "row_index": int(row_index),
        },
        "table_name": table_name,
    }


def _decision_request(
    *,
    total_row_count: int,
    problem_row_count: int,
    table_issues: list[dict[str, Any]],
) -> tuple[list[str], dict[str, Any]]:
    if table_issues:
        allowed_actions = [
            ACTION_USE_PHYSICAL_ROW_IDENTITY,
            ACTION_CANCEL_IMPORT,
        ]
        detail = (
            f"检测到 {len(table_issues)} 张表未声明业务身份字段。"
            "物理行号只能在你明确确认后作为临时身份使用。"
        )
        options = [
            {
                "value": ACTION_USE_PHYSICAL_ROW_IDENTITY,
                "label": "使用物理行号并隔离问题行",
                "description": "仅将没有行级异常的数据写入正式托管数据；原始文件和异常行定位保留。",
            },
            {
                "value": ACTION_CANCEL_IMPORT,
                "label": "停止本次入库",
                "description": "保留文件和问题依据，待补充业务主键或修正布局后重新扫描。",
            },
        ]
    else:
        allowed_actions = [ACTION_EXCLUDE_PROBLEM_ROWS, ACTION_CANCEL_IMPORT]
        detail = (
            f"共扫描 {total_row_count} 行，发现 {problem_row_count} 行需处理。"
            "问题行不会被静默作为正式数据导入。"
        )
        options = [
            {
                "value": ACTION_EXCLUDE_PROBLEM_ROWS,
                "label": "仅导入合格行",
                "description": "问题行进入隔离记录，原始文件和行定位保留，可修正后重新处理。",
            },
            {
                "value": ACTION_CANCEL_IMPORT,
                "label": "停止本次入库",
                "description": "保留文件和问题依据，先修正源文件或数据区布局。",
            },
        ]
    return allowed_actions, {
        "title": "文件数据导入需要确认",
        "questions": [
            {
                "id": "file_import_action",
                "header": "数据准入处理",
                "question": "请选择本次文件数据的处理方式",
                "detail": detail,
                "input_kind": "single_choice",
                "options": options,
                "required": True,
            },
        ],
    }


class FileImportAdmissionCollector:
    """有界内存的准入问题收集器（生产基于 PostgreSQL 会话临时表）。

    问题行与身份键写入当前连接的生命周期临时表（磁盘存储，内存有界），
    用户决策 pending 期间官方数据库不接收原始拒绝行或完整重复键映射；
    连接关闭后临时表自动清理。收集器是短生命周期（单次导入检查），
    不持久化业务行。
    """

    def __init__(self) -> None:
        self._connection = None  # AsyncConnection，懒初始化
        self._identity_fields: dict[str, list[str]] = {}
        self._table_issues: dict[str, dict[str, Any]] = {}
        self._total_row_count = 0
        self._fingerprint_hasher = hashlib.sha256()
        self._finalized = False
        self._closed = False

    async def _ensure_connection(self) -> Any:
        if self._connection is None:
            from sqlalchemy import text as sa_text

            from app.database import engine

            self._connection = await engine.connect()
            await self._connection.execute(
                sa_text(
                    "CREATE TEMP TABLE admission_row_issues ("
                    "table_name TEXT NOT NULL, row_index INTEGER NOT NULL, code TEXT NOT NULL, "
                    "field_name TEXT, message TEXT NOT NULL, "
                    "PRIMARY KEY (table_name, row_index, code, field_name)) ON COMMIT PRESERVE ROWS"
                )
            )
            await self._connection.execute(
                sa_text(
                    "CREATE TEMP TABLE admission_identity_rows ("
                    "table_name TEXT NOT NULL, identity_key TEXT NOT NULL, row_index INTEGER NOT NULL, "
                    "PRIMARY KEY (table_name, identity_key, row_index)) ON COMMIT PRESERVE ROWS"
                )
            )
        return self._connection

    @staticmethod
    def _schema_value(schema: Any, key: str, default: Any = None) -> Any:
        if isinstance(schema, Mapping):
            return schema.get(key, default)
        return getattr(schema, key, default)

    async def _flush_issues(self, issue_rows: list[dict[str, Any]]) -> None:
        if not issue_rows:
            return
        from sqlalchemy import text as sa_text

        connection = await self._ensure_connection()
        # PostgreSQL 复合主键强制 NOT NULL，字段级问题没有字段名时用空串占位，
        # 读取时由 _issue 回转为 None，保持对外契约一致。
        normalized = [
            {**row, "field_name": row.get("field_name") or ""}
            for row in issue_rows
        ]
        await connection.execute(
            sa_text(
                "INSERT INTO admission_row_issues (table_name, row_index, code, field_name, message) "
                "VALUES (:table_name, :row_index, :code, :field_name, :message) "
                "ON CONFLICT (table_name, row_index, code, field_name) DO NOTHING"
            ),
            normalized,
        )

    async def _flush_identity_rows(self, identity_rows: list[dict[str, Any]]) -> None:
        if not identity_rows:
            return
        from sqlalchemy import text as sa_text

        connection = await self._ensure_connection()
        await connection.execute(
            sa_text(
                "INSERT INTO admission_identity_rows (table_name, identity_key, row_index) "
                "VALUES (:table_name, :identity_key, :row_index) "
                "ON CONFLICT (table_name, identity_key, row_index) DO NOTHING"
            ),
            identity_rows,
        )

    async def add_rows(self, table_schema: Any, rows: Iterable[Mapping[str, Any]]) -> None:
        """Add one normalized parser batch without retaining raw row values."""

        # 说明/报告类 Sheet **不建表**（导入侧 `_document_sheet_reason` 已按同一规则跳过），
        # 但它们仍会被解析器喂进来 → 计入 `total_row_count` 就把来源行数**系统性抬高**，
        # 导入体检据此判出假"少行"（2026-10-15 真机：ds 33/41/61/81 的来源 3341 = 真实业务行 3327
        # + 辅助 Sheet「数据质量检查」14 行）。计数口径必须与"实际会落库的表"一致。
        table_name = _text(getattr(table_schema, "table_name", ""))
        if table_name and _is_document_sheet(table_name):
            return
        if self._closed:
            raise RuntimeError("文件导入准入收集器已关闭")
        if self._finalized:
            raise RuntimeError("文件导入准入收集器已完成，不能继续写入")
        table_name = _text(self._schema_value(table_schema, "table_name")) or "default"
        columns = [
            column
            for column in (self._schema_value(table_schema, "columns", []) or [])
            if isinstance(column, Mapping)
        ]
        schema = {
            "table_name": table_name,
            "columns": columns,
            "primary_key": self._schema_value(table_schema, "primary_key"),
        }
        key_fields = primary_key_fields(schema)
        self._identity_fields[table_name] = key_fields
        if not key_fields:
            self._table_issues.setdefault(table_name, {
                "code": "identity_not_declared",
                "table_name": table_name,
            })
        schema_view = SimpleNamespace(columns=columns)
        issue_rows: list[dict[str, Any]] = []
        identity_rows: list[dict[str, Any]] = []
        for fallback_index, raw_row in enumerate(rows):
            row = dict(raw_row or {})
            row_index = int(row.get("row_index", fallback_index))
            values = row.get("row_data")
            values = dict(values) if isinstance(values, Mapping) else {}
            self._total_row_count += 1
            self._fingerprint_hasher.update(
                json.dumps(
                    {
                        "row_data": values,
                        "row_index": row_index,
                        "table_name": table_name,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            )
            self._fingerprint_hasher.update(b"\n")

            # 2026-10-15 真机（20 万行 CSV 静默丢 133,334 行）：文件源的 `nullable` 是平台按采样
            # **推断**出来的（文件无法声明 NOT NULL），把它当必填约束会让"正常有空值的行"被判成
            # 问题行，在"问题行自动排除"口径下直接丢数据。因此文件源准入**不因空值排除行**
            # （enforce_required=False）；真正的必填语义由身份字段检查（identity_value_missing）兜。
            for validation in validate_row_values(schema_view, values, enforce_required=False):
                issue_rows.append({
                    "table_name": table_name,
                    "row_index": row_index,
                    "code": _text(validation.get("code")) or "invalid_value",
                    "field_name": _text(validation.get("field")) or None,
                    "message": _text(validation.get("message")),
                })

            if key_fields:
                missing_fields = [field for field in key_fields if _is_empty(values.get(field))]
                if missing_fields:
                    issue_rows.append({
                        "table_name": table_name,
                        "row_index": row_index,
                        "code": "identity_value_missing",
                        "field_name": missing_fields[0],
                        "message": f"业务身份字段 {missing_fields[0]} 不能为空",
                    })
                else:
                    identity_rows.append({
                        "table_name": table_name,
                        "identity_key": json.dumps(
                            [_text(values.get(field)) for field in key_fields],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        "row_index": row_index,
                    })

            if _looks_like_layout_note(values):
                issue_rows.append({
                    "table_name": table_name,
                    "row_index": row_index,
                    "code": "possible_layout_note",
                    "field_name": None,
                    "message": "该行疑似说明、备注或尾注，应确认数据区边界后再导入",
                })
        await self._flush_issues(issue_rows)
        await self._flush_identity_rows(identity_rows)

    async def _record_duplicate_identity_issues(self) -> None:
        from sqlalchemy import text as sa_text

        connection = await self._ensure_connection()
        duplicate_rows = (
            await connection.execute(
                sa_text(
                    "SELECT table_name, identity_key FROM admission_identity_rows "
                    "GROUP BY table_name, identity_key HAVING COUNT(*) > 1"
                )
            )
        ).fetchall()
        issue_rows: list[dict[str, Any]] = []
        for table_name, identity_key in duplicate_rows:
            key_fields = self._identity_fields.get(str(table_name), [])
            fields_text = ", ".join(key_fields)
            values = json.loads(str(identity_key))
            message = (
                f"业务身份字段 {fields_text} 的组合值重复，"
                f"重复值：{' | '.join(str(value) for value in values)}"
            )
            field = key_fields[0] if len(key_fields) == 1 else None
            row_indexes = (
                await connection.execute(
                    sa_text(
                        "SELECT row_index FROM admission_identity_rows "
                        "WHERE table_name = :table_name AND identity_key = :identity_key ORDER BY row_index"
                    ),
                    {"table_name": table_name, "identity_key": identity_key},
                )
            ).scalars().all()
            for row_index in row_indexes:
                issue_rows.append({
                    "table_name": str(table_name),
                    "row_index": int(row_index),
                    "code": "duplicate_identity",
                    "field_name": field,
                    "message": message,
                })
        await self._flush_issues(issue_rows)

    async def _issue_records(self, limit: int | None = None) -> list[dict[str, Any]]:
        from sqlalchemy import text as sa_text

        connection = await self._ensure_connection()
        sql = (
            "SELECT table_name, row_index, code, field_name, message "
            "FROM admission_row_issues ORDER BY table_name, row_index, code, field_name"
        )
        params: dict[str, Any] = {}
        if limit is not None:
            sql += " LIMIT :limit"
            params["limit"] = max(0, int(limit))
        rows = (await connection.execute(sa_text(sql), params)).fetchall()
        return [
            _issue(
                table_name=str(table_name),
                row_index=int(row_index),
                code=str(code),
                field=_text(field_name) or None,
                message=str(message),
            )
            for table_name, row_index, code, field_name, message in rows
        ]

    async def finalize(self, *, issue_limit: int | None = None) -> dict[str, Any]:
        """Complete duplicate checks and return a durable-decision summary."""

        if self._closed:
            raise RuntimeError("文件导入准入收集器已关闭")
        if not self._finalized:
            await self._record_duplicate_identity_issues()
            self._finalized = True
        from sqlalchemy import text as sa_text

        connection = await self._ensure_connection()
        row_issue_count = int(
            (await connection.execute(
                sa_text(
                    "SELECT COUNT(*) FROM (SELECT table_name, row_index FROM admission_row_issues "
                    "GROUP BY table_name, row_index) t"
                )
            )).scalar()
            or 0
        )
        # 阻断性问题行：排除掉"疑似说明/尾注行"这类用户无可处置动作的启发式判定。
        # 只有它才是"要不要人工确认"的依据；总数仍按全部问题行记录（审计与隔离用）。
        blocking_row_issue_count = int(
            (await connection.execute(
                sa_text(
                    "SELECT COUNT(*) FROM (SELECT table_name, row_index FROM admission_row_issues "
                    "WHERE NOT (code = ANY(:non_blocking)) GROUP BY table_name, row_index) t"
                ),
                {"non_blocking": sorted(NON_BLOCKING_ROW_ISSUE_CODES)},
            )).scalar()
            or 0
        )
        # 聚合必须直接覆盖临时表全量记录，不能从限量样例反推数量。
        aggregate_rows = (await connection.execute(sa_text(
            "SELECT table_name, code, field_name, COUNT(DISTINCT row_index) "
            "FROM admission_row_issues GROUP BY table_name, code, field_name "
            "ORDER BY table_name, code, field_name"
        ))).fetchall()
        issue_summary = [
            {"table_name": str(table), "code": str(code), "field": _text(field) or None,
             "row_count": int(count)}
            for table, code, field, count in aggregate_rows
        ]
        issue_count = sum(item["row_count"] for item in issue_summary)
        issue_samples = await self._issue_records(50)
        table_issues = [self._table_issues[name] for name in sorted(self._table_issues)]
        status = (
            ADMISSION_STATUS_AUTO_ACCEPTED
            if row_issue_count == 0 and not table_issues
            else ADMISSION_STATUS_AWAITING_DECISION
        )
        if status == ADMISSION_STATUS_AUTO_ACCEPTED:
            allowed_actions: list[str] = []
            decision_request = None
            accepted_row_count = self._total_row_count
        else:
            # 2026-10-14（S6）：不再生成"给用户的选择题"——`decision_request` 恒为 None。
            # 仍要算出 allowed_actions：自动处置靠它决定"排除问题行"还是"用合成身份兜底"。
            allowed_actions, _retired_decision_request = _decision_request(
                total_row_count=self._total_row_count,
                problem_row_count=row_issue_count,
                table_issues=table_issues,
            )
            decision_request = None
            accepted_row_count = (
                0
                if table_issues
                else self._total_row_count - row_issue_count
            )
        return {
            "accepted_row_count": accepted_row_count,
            "allowed_actions": allowed_actions,
            "blocking_problem_row_count": blocking_row_issue_count,
            "decision_request": decision_request,
            "issues": await self._issue_records(issue_limit),
            "issue_samples": issue_samples,
            "issue_summary": issue_summary,
            "issue_count": issue_count,
            "issues_truncated": issue_count > len(issue_samples),
            "problem_row_count": row_issue_count,
            "status": status,
            "source_fingerprint": f"sha256:{self._fingerprint_hasher.hexdigest()}",
            "table_issues": table_issues,
            "total_row_count": self._total_row_count,
        }

    async def filter_import_rows(self, table_name: str, rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """Return only rows without a recorded blocking issue after finalize."""

        if not self._finalized:
            raise RuntimeError("文件导入准入检查尚未完成")
        from sqlalchemy import text as sa_text

        normalized_rows = [dict(row or {}) for row in rows]
        if not normalized_rows:
            return []
        indexes = [int(row.get("row_index", -1)) for row in normalized_rows]
        connection = await self._ensure_connection()
        rejected_rows = (
            await connection.execute(
                sa_text(
                    "SELECT row_index FROM admission_row_issues "
                    "WHERE table_name = :table_name AND row_index = ANY(:indexes)"
                ),
                {"table_name": table_name, "indexes": indexes},
            )
        ).scalars().all()
        rejected = {int(row_index) for row_index in rejected_rows}
        return [row for row in normalized_rows if int(row.get("row_index", -1)) not in rejected]

    async def close(self) -> None:
        if self._closed:
            return
        if self._connection is not None:
            await self._connection.close()
            self._connection = None
        self._closed = True


async def inspect_file_import_rows(tables: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Classify parsed file rows without persisting business data."""

    collector = FileImportAdmissionCollector()
    try:
        for raw_table in tables:
            table = dict(raw_table or {})
            table_name = _text(table.get("table_name") or table.get("name")) or "default"
            schema = SimpleNamespace(
                table_name=table_name,
                columns=list(table.get("columns") or []),
                primary_key=table.get("primary_key"),
            )
            await collector.add_rows(schema, table.get("rows") or [])
        return await collector.finalize()
    finally:
        await collector.close()


def normalize_file_import_decision(
    inspection: Mapping[str, Any],
    action: str,
) -> dict[str, Any]:
    """Validate a user's persisted choice against the inspection contract."""

    normalized_action = _text(action)
    allowed_actions = {
        _text(value)
        for value in (inspection.get("allowed_actions") or [])
        if _text(value)
    }
    if normalized_action not in allowed_actions:
        raise ValueError("当前导入检查不支持该处理方式")
    return {
        "action": normalized_action,
        "exclude_problem_rows": normalized_action in {
            ACTION_EXCLUDE_PROBLEM_ROWS,
            ACTION_USE_PHYSICAL_ROW_IDENTITY,
        },
        "use_physical_row_identity": normalized_action == ACTION_USE_PHYSICAL_ROW_IDENTITY,
    }


def decision_accepted_row_count(
    inspection: Mapping[str, Any],
    decision: Mapping[str, Any],
) -> int:
    """Return the formal-row count permitted by an approved decision."""

    action = _text(decision.get("action"))
    if action == ACTION_CANCEL_IMPORT:
        return 0
    total = max(0, int(inspection.get("total_row_count") or 0))
    problems = max(0, int(inspection.get("problem_row_count") or 0))
    return max(0, total - problems)


__all__ = [
    "ACTION_CANCEL_IMPORT",
    "ACTION_EXCLUDE_PROBLEM_ROWS",
    "ACTION_USE_PHYSICAL_ROW_IDENTITY",
    "ADMISSION_STATUS_AUTO_ACCEPTED",
    "ADMISSION_STATUS_AWAITING_DECISION",
    "FileImportAdmissionCollector",
    "decision_accepted_row_count",
    "file_import_formal_data_block_reason",
    "inspect_file_import_rows",
    "normalize_file_import_decision",
    "primary_key_fields",
]
