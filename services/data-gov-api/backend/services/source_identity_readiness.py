"""身份就绪（主键候选键）**全量扫描**：非关系型/文件型数据源接入后自动定候选身份。

为什么单独做（用户 2026-10-11）：
- 文件型数据源**经常没有主键**，而"没有可执行身份规则"会在发布/同步阶段以
  `missing_identity_rule` 硬阻断（对象无法识别每一条记录），属于和"列类型"同一类
  **源侧前置契约**问题，应该前置到接入阶段解决；
- 平台现状是"**文件源不推断主键**"（`template_excel` 注释：主键由用户接入后手动指定）——
  沿的是"样本唯一 ≠ 全量唯一"的谨慎口径。但**文件源的行数据是全量落库的**
  （`datasource_rows`），所以全量唯一性可以**确定性算出来**，比关系源（只有受控采样）更可证。

本模块只做**证据扫描与结论**（不改任何数据）：声明主键 > 单列全量唯一 > 小基数组合唯一 > 无稳定身份。
自动定稿由调用方按口径决定（只对"全量证明唯一"的候选生效；已发布过的表只报警不自动改）。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Mapping

from sqlalchemy import func, literal, select

from app.models import DatasourceRow, TableSchema

logger = logging.getLogger(__name__)

# 组合键搜索上限：只在高基数列里试组合，避免组合爆炸（C(8,2)=28 / C(8,3)=56 次 count distinct）。
MAX_COMBINATION_COLUMNS = 8
MAX_COMBINATION_SIZE = 3
# 单表扫描的列数上限（极宽表只扫前面的列 + 高基数列）。
MAX_SCANNED_COLUMNS = 40

# 可用于身份的治理类型族（数值/文本/时间都可作标识；布尔、超低基数不适合）
_IDENTITY_FRIENDLY_FAMILIES = frozenset({"text", "numeric", "date", "timestamp"})

# **平台内部列不能当身份**（2026-10-11 真机发现）：`__datagov_row_key` 是平台给每行生成的
# 内部行键，天然全量唯一；若被当成业务身份，会让"每张表都有身份"变成假象，
# 并生成毫无业务含义的身份规则。以 `__datagov` 前缀的列一律排除在候选之外。
_INTERNAL_COLUMN_PREFIXES = ("__datagov",)


def _is_internal_column(name: str) -> bool:
    lowered = _text(name).lower()
    return any(lowered.startswith(prefix) for prefix in _INTERNAL_COLUMN_PREFIXES)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _column_semantics(schema: Any) -> dict[str, str]:
    """列名 → 它的中文名/说明拼接（判定"像不像身份"时要看语义名，不能只看技术名）。"""
    return {
        _text(column.get("name") or column.get("field_name") or ""): " ".join(
            _text(column.get(key))
            for key in ("display_name", "semantic_name", "name_zh", "comment", "semantic_description")
        )
        for column in (getattr(schema, "columns", None) or [])
        if isinstance(column, Mapping)
    }


def _column_names(schema: Any) -> list[str]:
    names: list[str] = []
    for column in [item for item in (getattr(schema, "columns", None) or []) if isinstance(item, Mapping)]:
        name = _text(column.get("name") or column.get("field_name") or column.get("column_name"))
        if name and name not in names and not _is_internal_column(name):
            names.append(name)
    return names


#: 裸词形式的身份名（`IDENTITY_NAME_PATTERN` 要求有前缀字符，`code` 这种整词要单独认）
_BARE_IDENTITY_NAMES = frozenset({"id", "pk", "code", "no", "key", "uuid", "guid"})

#: 中文/拼音技术名场景下的"像身份"关键词：真机（2026-10-15，项目 117 的税务源）里
#: `nsrsbh`（统一社会信用代码）、`tdbh`（土地编号）这类拼音技术名不含英文身份词，
#: 但**中文名/说明**里明明白白写着"代码/编号/识别号"。只看技术名会漏掉这些真实业务键。
_IDENTITY_SEMANTIC_TOKENS = (
    "唯一标识",
    "统一社会信用代码",
    "识别号",
    "证件号",
    "编号",
    "编码",
    "代码",
    "号码",
    "账户号",
    "主键",
)


def _identity_name_like(name: str, *, semantic: str = "") -> bool:
    """列名是否"像身份"。

    判据（任一命中即可）：① 技术名命中 `services.file_onboarding.IDENTITY_NAME_PATTERN`
    或裸词；② **中文名/说明**里含身份关键词（`代码/编号/识别号/唯一标识/主键` 等）。
    """
    text = str(name or "").strip()
    if text:
        if text.lower() in _BARE_IDENTITY_NAMES:
            return True
        try:
            from services.file_onboarding import IDENTITY_NAME_PATTERN

            if IDENTITY_NAME_PATTERN.search(text):
                return True
        except Exception:  # noqa: BLE001 —— 拿不到模式时继续看中文名
            pass
    semantic_text = _text(semantic)
    return bool(semantic_text) and any(token in semantic_text for token in _IDENTITY_SEMANTIC_TOKENS)


def _column_family(schema: Any, name: str) -> str:
    from services.source_type_adjudication import semantic_family

    for column in [item for item in (getattr(schema, "columns", None) or []) if isinstance(item, Mapping)]:
        column_name = _text(column.get("name") or column.get("field_name") or column.get("column_name"))
        if column_name != name:
            continue
        return semantic_family(column.get("data_type") or column.get("type")) or _text(
            (column.get("type_semantics") or {}).get("family")
            if isinstance(column.get("type_semantics"), Mapping)
            else ""
        )
    return ""


def _jsonb_column(column_name: str):
    """`row_data` 是 JSON 列：转 JSONB 后按 key 取文本（Postgres 全量统计用）。"""

    from sqlalchemy import cast
    from sqlalchemy.dialects.postgresql import JSONB

    return cast(DatasourceRow.row_data, JSONB)[column_name].astext


async def _column_stats(
    db: Any,
    *,
    datasource_id: int,
    table_name: str,
    column: str,
    where_extra: Any = None,
) -> dict[str, int]:
    """单列全量统计（行数 / 非空 / 去重）——文件源行数据全量落库，所以这是确定性事实。

    `where_extra`：数据源级行范围（排除条件编译成的保留谓词）。候选键判定必须
    与读取同口径，否则软删行里的重复编码会让"唯一"变成"不唯一"。
    """

    value = _jsonb_column(column)
    row = (
        await db.execute(
            select(
                func.count().label("total"),
                func.count(value).label("non_null"),
                func.count(func.distinct(value)).label("distinct_count"),
            ).where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == table_name,
                DatasourceRow.row_state == "active",
                *([where_extra] if where_extra is not None else []),
            )
        )
    ).one()
    return {
        "total": int(row.total or 0),
        "non_null": int(row.non_null or 0),
        "distinct_count": int(row.distinct_count or 0),
    }


async def _combination_stats(
    db: Any,
    *,
    datasource_id: int,
    table_name: str,
    columns: Iterable[str],
    where_extra: Any = None,
) -> dict[str, int]:
    """组合键全量统计：参与列用 `||` 拼成一条键再去重。

    用 `||`（不是 `concat`）是因为 **NULL 会向上传播**：任一参与列为 NULL 时整条键为 NULL，
    于是 `count(key)` 自然把这类行排除在"非空"之外，避免把 NULL 当成有效键值。
    """

    parts = [_jsonb_column(column) for column in columns]
    key = parts[0]
    for part in parts[1:]:
        key = key.op("||")(literal("\u0001")).op("||")(part)
    row = (
        await db.execute(
            select(
                func.count().label("total"),
                func.count(key).label("non_null"),
                func.count(func.distinct(key)).label("distinct_count"),
            ).where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == table_name,
                DatasourceRow.row_state == "active",
                *([where_extra] if where_extra is not None else []),
            )
        )
    ).one()
    return {
        "total": int(row.total or 0),
        "non_null": int(row.non_null or 0),
        "distinct_count": int(row.distinct_count or 0),
    }


async def _table_has_mappings(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
) -> bool:
    """该表是否已被字段映射引用（= 已进入建模/可能已发布）。"""

    from app.models import OntologyFieldMapping

    row = (
        await db.execute(
            select(OntologyFieldMapping.id)
            .where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.datasource_id == int(datasource_id),
                OntologyFieldMapping.table_name == table_name,
            )
            .limit(1)
        )
    ).first()
    return row is not None


async def auto_confirm_identity_candidates(
    db: Any,
    *,
    datasource: Any,
    schema: Any,
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """接入收尾的**身份自动定稿**（默认开，但边界很硬）。

    口径（用户 2026-10-11 拍板）：
    - 只对"**全量扫描证明唯一**"的候选生效（单列或小基数组合），不猜；
    - **已经被映射引用（= 已进入建模，可能已发布）的表只报警不自动改** —— 改身份会导致对象合并/丢行，
      且已发布身份不可回改；
    - 每次定稿写 `AuditLog(action=identity_adjudication)`，old/new 齐全可回滚；
    - 声明主键（模板/AI/人工）永远优先，本函数不覆盖声明。
    - `readiness` 可以传入**已算好的一次全量扫描结果**（整库收尾时避免"每表扫一遍"）。
    """

    from app.models import AuditLog
    from app.time_utils import local_now

    project_id = int(getattr(datasource, "project_id", 0) or 0)
    datasource_id = int(getattr(datasource, "id", 0) or 0)
    table_name = _text(getattr(schema, "table_name", ""))
    # 身份口径统一走 table_identity：用户确认的业务键也算"已声明"（此前只认表级
    # primary_key，于是页面/对话里配了业务键，身份就绪仍判"没有身份依据"）。
    from services.table_identity import resolve_table_identity

    identity = resolve_table_identity(
        schema,
        config=datasource.config if isinstance(datasource.config, dict) else {},
    )
    if identity["excluded"]:
        return {"status": "excluded", "table_name": table_name, "note": identity["exclusion_note"]}
    declared = identity["fields"]
    if declared:
        return {
            "status": "declared",
            "table_name": table_name,
            "primary_key": declared,
            "identity_source": identity["source"],
        }
    if not (project_id and datasource_id and table_name):
        return {"status": "skipped", "reason": "missing_scope", "table_name": table_name}

    payload = readiness if isinstance(readiness, dict) and readiness.get("tables") is not None else None
    if payload is None:
        payload = await build_identity_readiness(
            db, project_id=project_id, datasource_id=datasource_id, scan=True
        )
    table = next((item for item in payload["tables"] if item["table_name"] == table_name), None)
    if table is None:
        return {"status": "skipped", "reason": "table_not_found", "table_name": table_name}
    conclusion = _text(table.get("conclusion"))
    if conclusion not in ("candidate_single", "candidate_composite"):
        return {
            "status": "no_candidate",
            "table_name": table_name,
            "conclusion": conclusion,
            "candidates": table.get("candidates") or [],
        }
    if await _table_has_mappings(
        db, project_id=project_id, datasource_id=datasource_id, table_name=table_name
    ):
        # 已进入建模：只报警，不自动改身份（用户口径：不要更改已发布身份）
        return {
            "status": "needs_review",
            "reason": "table_already_mapped",
            "table_name": table_name,
            "candidates": table.get("candidates") or [],
        }

    candidate = (table.get("candidates") or [])[0]
    columns = [str(item) for item in (candidate.get("columns") or []) if str(item)]
    if not columns:
        return {"status": "no_candidate", "table_name": table_name}
    # 2026-10-15（真机数据源 486，客户名单 11 行）：只按"全量唯一"就定稿，会把**业务属性**升成业务键
    # —— `industry`（所属行业）在 11 行里恰好唯一，于是被定稿成主键，下游身份/合并/发布全按它走。
    # 加一道"像身份"的门槛：技术名命中身份命名模式，**或中文名/说明含身份关键词**（真机 117 的
    # 税务源里 `nsrsbh`=统一社会信用代码、`tdbh`=土地编号 都属于这类），否则只报告候选、不自动改。
    semantic_by_name = _column_semantics(schema)
    if not any(
        _identity_name_like(name, semantic=semantic_by_name.get(name, "")) for name in columns
    ):
        return {
            "status": "needs_review",
            "reason": "candidate_name_not_identity_like",
            "table_name": table_name,
            "candidates": table.get("candidates") or [],
        }
    previous = list(getattr(schema, "primary_key", None) or [])
    schema.primary_key = columns
    db.add(AuditLog(
        user_id=None,
        action="identity_adjudication",
        module="data_access",
        resource_type="table_schema",
        resource_id=int(getattr(schema, "id", 0) or 0) or None,
        old_value={"primary_key": previous},
        new_value={
            "primary_key": columns,
            "datasource_id": datasource_id,
            "table_name": table_name,
            "reason": "全量扫描证明该键唯一且非空，自动定稿为主键候选",
            "evidence": {
                "rows": (table.get("evidence") or {}).get("scanned_rows"),
                "kind": candidate.get("kind"),
                "distinct_count": candidate.get("distinct_count"),
            },
        },
        created_at=local_now(),
    ))
    await db.flush()
    logger.info(
        "[IdentityAdjudication] 数据源 %s 表 %s 自动定稿主键 %s（全量唯一）",
        datasource_id,
        table_name,
        columns,
    )
    return {
        "status": "confirmed",
        "table_name": table_name,
        "primary_key": columns,
        "candidate": candidate,
    }


async def adopt_identity_candidate(
    db: Any,
    *,
    datasource: Any,
    table_name: str,
    columns: list[str] | None = None,
) -> dict[str, Any]:
    """人工采用候选键（写主键声明 + 审计）。人工动作不受"是否已建模"限制，但会被审计留痕。"""

    from app.models import AuditLog
    from app.time_utils import local_now

    datasource_id = int(getattr(datasource, "id", 0) or 0)
    project_id = int(getattr(datasource, "project_id", 0) or 0)
    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == datasource_id,
                TableSchema.table_name == table_name,
            )
        )
    ).scalars().first()
    if schema is None:
        return {"status": "not_found", "table_name": table_name}
    chosen = [str(item) for item in (columns or []) if str(item)]
    if not chosen:
        payload = await build_identity_readiness(
            db, project_id=project_id, datasource_id=datasource_id, scan=True
        )
        table = next((item for item in payload["tables"] if item["table_name"] == table_name), None)
        candidate = ((table or {}).get("candidates") or [{}])[0]
        chosen = [str(item) for item in (candidate.get("columns") or []) if str(item)]
    if not chosen:
        return {"status": "no_candidate", "table_name": table_name, "message": "没有可用候选键"}
    previous = list(getattr(schema, "primary_key", None) or [])
    schema.primary_key = chosen
    db.add(AuditLog(
        user_id=None,
        action="identity_adjudication",
        module="data_access",
        resource_type="table_schema",
        resource_id=int(getattr(schema, "id", 0) or 0) or None,
        old_value={"primary_key": previous},
        new_value={
            "primary_key": chosen,
            "datasource_id": datasource_id,
            "table_name": table_name,
            "reason": "人工采用候选键（身份就绪复核）",
        },
        created_at=local_now(),
    ))
    await db.flush()
    return {
        "status": "applied",
        "table_name": table_name,
        "primary_key": chosen,
        "message": f"已把 {'、'.join(chosen)} 设为该表主键",
    }


# 采样提示的最低样本量：样本太小时"非空且唯一"几乎必然成立（例如 7 行字典表里
# 所有列都"唯一"），此时给主键提示只会误导人。低于阈值时如实说明"样本量不足"。
MIN_SAMPLE_ROWS_FOR_HINT = 20
# 每表最多给几条提示（提示级信息，不该淹没用户）
MAX_SAMPLE_HINTS_PER_TABLE = 3


async def build_identity_readiness(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    max_combination_columns: int = MAX_COMBINATION_COLUMNS,
    max_combination_size: int = MAX_COMBINATION_SIZE,
    scan: bool = True,
) -> dict[str, Any]:
    """逐表给出身份就绪结论（含候选键与依据）。

    `scan=False` 时只回传声明主键与列清单（供徽标轻量调用）。

    **采样型来源（关系型/在线）**：平台不落业务行 ⇒ 不能做"全量唯一性"扫描，
    但**受控采样画像**（`columns[].value_profile`，basis=controlled_sample）里有
    空率与去重率，可以给出"**样本内唯一**"的提示级候选（2026-10-11）：
    - 绝不自动定稿（样本唯一 ≠ 全量唯一）；
    - 结论用 `sampled_source`（而不是此前误报的 `empty_table`——那是在说"表里没数据"，
      而真实情况是"平台不存这些行"）。
    """

    from app.models import DataSource
    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    datasource = await db.get(DataSource, int(datasource_id))
    datasource_type = _text(getattr(datasource, "type", "")).lower()
    sampled_source = bool(datasource_type) and datasource_type not in LOCAL_STRUCTURED_SOURCE_TYPES

    # 数据源级行范围（排除条件）：候选键/唯一性统计必须与读取同口径。
    from services.source_row_scope import build_keep_jsonb_expression, resolve_row_scope_from_config

    _row_scope = resolve_row_scope_from_config(getattr(datasource, "config", None))
    keep_where = (
        build_keep_jsonb_expression(
            DatasourceRow.row_data,
            _row_scope.get("exclusions") or [],
            match_mode=_row_scope.get("match_mode") or "any",
        )
        if _row_scope
        else None
    )

    schemas = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == int(datasource_id))
            .order_by(TableSchema.table_name.asc())
        )
    ).scalars().all()

    tables: list[dict[str, Any]] = []
    candidate_count = 0
    declared_count = 0
    no_identity_count = 0
    empty_count = 0
    sample_hint_count = 0
    # 身份口径统一走 table_identity：用户确认业务键 > 表级声明主键 > 列级标记；
    # 用户排除身份校验的表直接判 excluded，不再报"缺身份依据"。
    from services.table_identity import resolve_table_identity

    identity_config = (
        datasource.config if isinstance(getattr(datasource, "config", None), dict) else {}
    )
    for schema in schemas:
        table_name = _text(getattr(schema, "table_name", ""))
        resolved = resolve_table_identity(schema, config=identity_config)
        declared_columns = resolved["fields"]
        entry: dict[str, Any] = {
            "table_name": table_name,
            "table_ref": _text(getattr(schema, "table_ref", "")),
            "row_count": int(getattr(schema, "row_count", 0) or 0),
            "declared_primary_key": declared_columns,
            "identity_source": resolved["source"],
            "candidates": [],
            "conclusion": "",
            "evidence": {},
        }
        if resolved["excluded"]:
            entry["conclusion"] = "excluded"
            entry["decision_source"] = "user_excluded"
            entry["excluded_note"] = resolved["exclusion_note"]
            tables.append(entry)
            continue
        if resolved["dropped_fields"]:
            # 配置里的业务键字段已不存在（列被删/改名）：如实带出，别静默降级
            entry["dropped_identity_fields"] = resolved["dropped_fields"]
        if declared_columns:
            entry["conclusion"] = "declared"
            entry["decision_source"] = "declared"
            declared_count += 1
            tables.append(entry)
            continue
        if not scan:
            entry["conclusion"] = "unscanned"
            tables.append(entry)
            continue

        if sampled_source:
            # 采样型来源：不落业务行 ⇒ 用受控采样画像给"样本内唯一"的**提示级**候选。
            hints: list[dict[str, Any]] = []
            for column in [item for item in (schema.columns or []) if isinstance(item, Mapping)]:
                name = _text(column.get("name") or column.get("field_name") or column.get("column_name"))
                if not name or _is_internal_column(name):
                    continue
                profile = column.get("value_profile")
                profile = profile if isinstance(profile, Mapping) else {}
                if not profile:
                    continue
                null_rate = profile.get("null_rate")
                distinct_ratio = profile.get("distinct_ratio")
                sampled_rows = int(profile.get("sampled_rows") or 0)
                # 样本量门槛：达标才提示（否则"唯一"没有说服力，例如 7 行字典表）
                if sampled_rows < MIN_SAMPLE_ROWS_FOR_HINT:
                    continue
                if null_rate in (None, 0, 0.0) and distinct_ratio is not None and float(distinct_ratio) >= 1.0:
                    hints.append({
                        "columns": [name],
                        "kind": "sample_single",
                        "basis": _text(profile.get("basis")) or "controlled_sample",
                        "sampled_rows": sampled_rows,
                        "distinct_count": int(profile.get("distinct_count") or 0),
                    })
            entry["candidates"] = hints[:MAX_SAMPLE_HINTS_PER_TABLE]
            entry["conclusion"] = "sampled_source_hint" if hints else "sampled_source"
            entry["decision_source"] = "sample_profile"
            entry["evidence"] = {
                "basis": "controlled_sample",
                "note": (
                    "样本内非空且唯一，可作主键提示；**必须在发布前用全量数据确认**"
                    "（平台对采样型来源不落业务行，无法做全量唯一性校验）。"
                ) if hints else (
                    f"受控样本不足 {MIN_SAMPLE_ROWS_FOR_HINT} 行，或没有'非空且唯一'的列，"
                    "因此不给主键提示；请按来源 DDL 的主键声明处理。"
                ),
                "min_sample_rows": MIN_SAMPLE_ROWS_FOR_HINT,
            }
            if hints:
                sample_hint_count += 1
            tables.append(entry)
            continue

        names = _column_names(schema)
        if not names:
            entry["conclusion"] = "no_columns"
            tables.append(entry)
            continue
        stats_by_column: dict[str, dict[str, int]] = {}
        for name in names[:MAX_SCANNED_COLUMNS]:
            stats_by_column[name] = await _column_stats(
                db,
                datasource_id=datasource_id,
                table_name=table_name,
                column=name,
                where_extra=keep_where,
            )
        total_rows = max((item["total"] for item in stats_by_column.values()), default=0)
        entry["evidence"]["scanned_rows"] = total_rows
        entry["evidence"]["scanned_columns"] = len(stats_by_column)
        if total_rows == 0:
            entry["conclusion"] = "empty_table"
            empty_count += 1
            tables.append(entry)
            continue

        single_candidates = [
            name
            for name, item in stats_by_column.items()
            if item["non_null"] == total_rows and item["distinct_count"] == total_rows
        ]
        if single_candidates:
            # 优先挑"像标识"的列（技术名命中身份命名模式、或中文名含身份关键词 → 语义族友好 → 列序）。
            # 2026-10-15 真机：只看"语义族友好"时 `industry` 会被定稿成主键；只看英文技术名又会漏掉
            # `nsrsbh`（统一社会信用代码）这类拼音技术名，所以两边都要看。
            semantic_names = _column_semantics(schema)
            ranked = sorted(
                single_candidates,
                key=lambda name: (
                    0 if _identity_name_like(name, semantic=semantic_names.get(name, "")) else 1,
                    0 if _column_family(schema, name) in _IDENTITY_FRIENDLY_FAMILIES else 1,
                    names.index(name),
                ),
            )
            entry["candidates"] = [
                {
                    "columns": [name],
                    "kind": "single",
                    "non_null": stats_by_column[name]["non_null"],
                    "distinct_count": stats_by_column[name]["distinct_count"],
                    "family": _column_family(schema, name),
                }
                for name in ranked
            ]
            entry["conclusion"] = "candidate_single"
            candidate_count += 1
            tables.append(entry)
            continue

        # 组合键：只在高基数列里试，避免组合爆炸
        high_cardinality = sorted(
            (
                name
                for name, item in stats_by_column.items()
                if item["distinct_count"] > 1 and item["non_null"] == total_rows
            ),
            key=lambda name: stats_by_column[name]["distinct_count"],
            reverse=True,
        )[:max_combination_columns]
        found: list[dict[str, Any]] = []
        from itertools import combinations

        for size in range(2, max_combination_size + 1):
            for combo in combinations(high_cardinality, size):
                stats = await _combination_stats(
                    db,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    columns=combo,
                    where_extra=keep_where,
                )
                if stats["distinct_count"] == total_rows and stats["non_null"] == total_rows:
                    found.append({
                        "columns": list(combo),
                        "kind": "composite",
                        "non_null": stats["non_null"],
                        "distinct_count": stats["distinct_count"],
                    })
                    if len(found) >= 3:
                        break
            if found:
                break
        if found:
            entry["candidates"] = found
            entry["conclusion"] = "candidate_composite"
            candidate_count += 1
        else:
            entry["conclusion"] = "no_stable_identity"
            no_identity_count += 1
        tables.append(entry)

    return {
        "datasource_id": int(datasource_id),
        "project_id": int(project_id),
        "tables": tables,
        "summary": {
            "table_count": len(tables),
            "declared_count": declared_count,
            "candidate_count": candidate_count,
            "no_identity_count": no_identity_count,
            "empty_table_count": empty_count,
            # 采样型来源里"样本内唯一"的表数：**提示级**，不参与任何自动定稿
            "sample_hint_table_count": sample_hint_count,
            "source_kind": "sampled_source" if sampled_source else "local_rows",
            "scanned": bool(scan),
        },
    }
