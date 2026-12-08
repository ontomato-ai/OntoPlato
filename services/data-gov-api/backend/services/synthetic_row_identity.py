"""文件型数据源合成身份字段（平台合成键）。

**2026-10-10（P0-2）复活形态说明**：本模块历史上在行物化时把 md5 写进 `row_data`
（2026-09-14 因"无运行时读取方"退役）。现在不做那件事——真实行身份始终是
`DatasourceRow.row_key`（有业务键 `key:<sha256>`，否则 `physical:<表>:row:<文件行号>`）。
P0-2 做的是：把 `row_key` 登记成 `table_schemas.columns` 里的保留合成列
（`with_row_key_column`）+ 读取器按声明回填（`source_data_reader`）/ data-sync 读取器
放进行数据（`__datagov_row_key`），让**无主键表**也能有确定性、可复现的对象身份。
`ensure_synthetic_row_identity` 仍是 no-op（不再往 row_data 写 md5）。

无主键/联合键文件在行物化时物化一个合成身份字段 ``__datagov_row_key``：
- 已确认业务键（quality_identity_keys[表].fields）→ md5(各字段值按 \\x01 连接)
- 无业务键（临时身份）→ md5(整行内容 JSON 序列化)

组合键关系确认后，再为关系两侧物化连接合成字段 ``__datagov_join_<hash>``，
使多字段关系可以按单字段来源事实落库（SourceRelationshipFact 契约不变）。

字段元数据标注 synthetic/identity/join/composite_source，供 UI 展示
「平台合成身份」并让下游过滤，不参与业务字段映射。
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models import DatasourceRow, TableSchema

logger = logging.getLogger(__name__)

SYNTHETIC_ROW_KEY_FIELD = "__datagov_row_key"
JOIN_FIELD_PREFIX = "__datagov_join_"
JOIN_SEPARATOR = "\u0001"


ROW_KEY_COLUMN_METADATA: Dict[str, Any] = {
    "name": SYNTHETIC_ROW_KEY_FIELD,
    "field_name": SYNTHETIC_ROW_KEY_FIELD,
    "type": "varchar",
    "data_type": "varchar",
    "display_name": "平台行键",
    "semantic_description": (
        "平台持久化的稳定行身份：有业务键时为业务键的确定性哈希（key:<sha256>），"
        "否则为文件物理行号（physical:<表>:row:<n>）。无主键表的对象身份应引用它。"
    ),
    "synthetic": True,
    "is_synthetic": True,
}


def with_row_key_column(columns: Any) -> List[Dict[str, Any]]:
    """把「平台行键」保留列追加到列清单（缺则补，已在则原样返回）。

    为什么需要（用户 2026-10-10 目标 ②）：`datasource_rows.row_key` 是文件/托管源唯一
    稳定、可复现的行身份，但**建模侧看不到它**（合成列 2026-09-14 因"无运行时读取方"
    退役），于是 1297 张无主键表没有可声明的确定性身份。现在数据同步读取器会把它作为
    保留列放进行数据（`data_sync-service/app/sources/postgres.py`），平台侧只需把它登记
    进 `table_schemas.columns`，身份规则、样本校验、映射、UI 下拉就都能引用到它。
    """

    result: List[Dict[str, Any]] = []
    seen = False
    for column in columns or []:
        if not isinstance(column, dict):
            result.append(column)
            continue
        result.append(column)
        if synthetic_field_name(column).strip().lower() == SYNTHETIC_ROW_KEY_FIELD:
            seen = True
    if not seen:
        result.append(dict(ROW_KEY_COLUMN_METADATA))
    return result


def synthetic_field_name(column: Any) -> str:
    """从列元数据（dict）或裸字段名里取字段名。"""

    if isinstance(column, dict):
        return str(
            column.get("name")
            or column.get("field_name")
            or column.get("column_name")
            or column.get("key")
            or "",
        ).strip()
    return str(column or "").strip()


def is_synthetic_source_field(column: Any) -> bool:
    """平台合成身份/连接列判定（唯一口径）。

    ``__datagov_row_key`` / ``__datagov_join_*`` 由行物化阶段计算，是存储簿记字段：
    没有业务含义、通常也没有 display_name/semantic_description，名字还不符合英文
    技术名规则。任何「把源字段当业务字段用」的链路（提案、批量归属展开、覆盖统计、
    语义完整性校验）都必须先按这里过滤，否则平台自己的列会把用户的手动建模整批
    拒写（真实事故：项目 119 手动建模报「批量源字段归属未通过 Schema 与本体对象
    校验，未写入。」）。
    """

    if isinstance(column, dict):
        if column.get("synthetic") is True or column.get("is_synthetic") is True:
            return True
    name = synthetic_field_name(column)
    if not name:
        return False
    return name == SYNTHETIC_ROW_KEY_FIELD or name.startswith(JOIN_FIELD_PREFIX)


def md5_hex(value: str) -> str:
    return hashlib.md5(value.encode("utf-8")).hexdigest()


def _attribute_source_field_names(attribute: Any) -> List[str]:
    """属性的来源字段名（`source_field_refs` 的两种历史形状都认）。"""

    refs = getattr(attribute, "source_field_refs", None)
    if refs is None and isinstance(attribute, dict):
        refs = attribute.get("source_field_refs")
    items: List[Any] = []
    if isinstance(refs, dict):
        nested = refs.get("fields")
        items = list(nested) if isinstance(nested, list) else [refs]
    elif isinstance(refs, list):
        items = list(refs)
    names: List[str] = []
    for item in items:
        if isinstance(item, dict):
            name = str(
                item.get("field_name") or item.get("name") or item.get("field") or ""
            ).strip()
        else:
            name = str(item or "").strip()
        if name:
            names.append(name)
    return names


def is_platform_synthetic_attribute(attribute: Any) -> bool:
    """属性是否只挂在**平台合成列**上（平台簿记，不是业务属性）。

    判据只看确定性事实，不猜名字：
    · 属性的来源字段全部是合成列（`__datagov_row_key` / `__datagov_join_*`）；或
    · 属性键本身就是合成列名（建模侧曾把 `__datagov_row_key` 写成 `datagov_row_key` 属性）。

    `__datagov_row_key` 是平台保留列（见 `with_row_key_column`）：「非业务属性，不参与业务
    字段映射」。因此这种属性**不该要求映射**，也不该出现在发布检查与用户可见的属性清单里
    （用户 2026-10-12：发布检查列了 3 个「平台行键」属性要求补映射，用户不该感知到它）。
    """

    names = _attribute_source_field_names(attribute)
    if names:
        return all(is_synthetic_source_field(name) for name in names)

    def raw_value(source: Any, key: str) -> str:
        if isinstance(source, dict):
            return str(source.get(key) or "").strip()
        return str(getattr(source, key, "") or "").strip()

    for key in ("attr_key", "name_en", "name"):
        token = raw_value(attribute, key).lstrip("_")
        if token in {SYNTHETIC_ROW_KEY_FIELD.lstrip("_"), "datagov_row_key"}:
            return True
        if token.startswith(JOIN_FIELD_PREFIX.lstrip("_")):
            return True
    return False



def compute_row_key_value(
    row: Dict[str, Any],
    fields: List[str],
) -> Tuple[str, bool]:
    """计算单行合成身份：返回 (key, provisional)。

    - 有业务键字段且全部非空 → md5(字段值按 \\x01 连接)，provisional=False
    - 任一业务键字段缺失/为空，或无业务键 → md5(整行内容)，provisional=True
    """
    if fields:
        values: List[str] = []
        for field in fields:
            value = row.get(field)
            if value is None or str(value).strip() == "":
                return md5_hex(
                    json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
                ), True
            values.append(str(value).strip())
        return md5_hex(JOIN_SEPARATOR.join(values)), False
    return md5_hex(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)), True


def join_field_name(
    source_table: str,
    source_fields: List[str],
    target_table: str,
    target_fields: List[str],
) -> str:
    """组合键关系的连接合成字段名（两侧同名、同值）。"""
    raw = f"{source_table}|{','.join(source_fields)}|{target_table}|{','.join(target_fields)}"
    return f"{JOIN_FIELD_PREFIX}{md5_hex(raw)[:12]}"


def synthetic_key_column(fields: List[str], provisional: bool) -> Dict[str, Any]:
    return {
        "name": SYNTHETIC_ROW_KEY_FIELD,
        "display_name": "平台合成身份（临时）" if provisional else "平台合成身份",
        "type": "string",
        "synthetic": True,
        "identity": True,
        "provisional": bool(provisional),
        "composite_source": list(fields or []),
        "algorithm": "md5_hex_unit_separator",
        "description": (
            "平台生成的合成身份字段：由业务键组合值哈希而来，用于去重、"
            "增量对账与跨表关联；非业务属性，不参与业务字段映射"
        ),
    }


def join_key_column(
    source_fields: List[str],
    target_fields: List[str],
) -> Dict[str, Any]:
    return {
        "name": "",
        "display_name": "平台合成连接键",
        "type": "string",
        "synthetic": True,
        "join": True,
        "composite_source": list(source_fields or []),
        "composite_target": list(target_fields or []),
        "algorithm": "md5_hex_unit_separator",
        "description": (
            "平台为组合键关系物化的连接字段，两侧取值一致；非业务属性，"
            "不参与业务字段映射"
        ),
    }


def _safe_fields(fields: List[str]) -> List[str]:
    """字段名会进入 SQL 表达式：过滤空值与含引号/反斜杠的异常名。"""
    return [
        str(field).strip()
        for field in (fields or [])
        if str(field or "").strip()
        and "'" not in str(field)
        and "\\" not in str(field)
    ]


def _sql_row_key_expression(fields: List[str]) -> str:
    """生成 PostgreSQL 的行合成身份表达式（JSON 列上的 md5）。

    序列化口径与 Python 端一致：字段值之间用 \\x01 分隔，避免
    "1"+"23" 与 "12"+"3" 的拼接碰撞。
    """
    fields = _safe_fields(fields)
    if fields:
        parts = " || E'\\\\x01' || ".join(
            f"COALESCE(row_data->>'{field}', '')" for field in fields
        )
        return f"md5({parts})"
    return "md5(row_data::text)"


def _sql_join_key_expression(fields: List[str]) -> str:
    """连接合成键表达式：与行身份相同的序列化口径，保证两侧取值一致。"""
    fields = _safe_fields(fields)
    parts = " || E'\\\\x01' || ".join(
        f"COALESCE(row_data->>'{field}', '')" for field in fields
    )
    return f"md5({parts})"


async def _upsert_row_key_column(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    fields: List[str],
    only_missing: bool,
) -> int:
    """按字段组重算/补齐指定表的行合成身份字段，返回更新行数。"""
    expression = _sql_row_key_expression(fields)
    guard = (
        " AND NOT (row_data::jsonb ? :key_field)"
        if only_missing
        else ""
    )
    sql = (
        "UPDATE datasource_rows SET row_data = "
        "jsonb_set(row_data::jsonb, ARRAY[:key_field], to_jsonb("
        f"{expression}"
        "), true)::json "
        "WHERE datasource_id = :datasource_id AND table_name = :table_name"
        f"{guard}"
    )
    result = await db.execute(
        text(sql),
        {
            "datasource_id": int(datasource_id),
            "table_name": table_name,
            "key_field": SYNTHETIC_ROW_KEY_FIELD,
        },
    )
    return int(result.rowcount or 0)


async def _upsert_join_key_column(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    fields: List[str],
    join_field: str,
) -> int:
    expression = _sql_join_key_expression(fields)
    sql = (
        "UPDATE datasource_rows SET row_data = "
        "jsonb_set(row_data::jsonb, ARRAY[:join_field], to_jsonb("
        f"{expression}"
        "), true)::json "
        "WHERE datasource_id = :datasource_id AND table_name = :table_name"
    )
    result = await db.execute(
        text(sql),
        {
            "datasource_id": int(datasource_id),
            "table_name": table_name,
            "join_field": join_field,
        },
    )
    return int(result.rowcount or 0)


async def _register_column(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    column: Dict[str, Any],
) -> None:
    from sqlalchemy import select

    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(datasource_id),
                TableSchema.table_name == table_name,
            )
        )
    ).scalar_one_or_none()
    if schema is None:
        return
    columns = [
        item
        for item in list(schema.columns or [])
        if isinstance(item, dict) and str(item.get("name") or "") != column["name"]
    ]
    columns.append(column)
    # JSON 列原地修改不会被识别为脏数据，必须整体重新赋值
    schema.columns = columns
    await db.flush()


async def ensure_synthetic_row_identity(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_schemas: List[Any],
) -> Dict[str, Any]:
    """已退役：``__datagov_row_key`` 于 2026-09-14 停用。

    真实行身份是 ``DatasourceRow.row_key`` / ``row_hash``（按 ``table_schemas.primary_key``
    计算，独立于本字段）；``__datagov_row_key`` 是冗余簿记，全仓库无运行时读取方
    （唯一 SELECT 在 ``scripts/smoke_synthetic_identity.py``）。

    保留空实现避免旧调用点报错；``__datagov_join_*``（组合键关系连接字段）
    仍由 ``persist_composite_relationship_facts`` 维护，不受本次退役影响。

    退役依据：`docs/lessons/bugs.md` 条目「__datagov_row_key：无运行时读取方，
    模板导入仍给每张表补合成列，且不为有主键的表跳过」。
    """
    # ---- KEEP THIS LINE (retirement marker) ----
    return {"tables": []}


async def recompute_synthetic_row_identity(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    fields: List[str],
) -> int:
    """已退役（见 ``ensure_synthetic_row_identity`` 注释）：业务键变更后不再重算
    ``__datagov_row_key``；真实行身份 ``DatasourceRow.row_key`` 由行物化按
    ``table_schemas.primary_key`` 生成。保留空实现避免旧调用点报错。"""
    return 0


async def recompute_synthetic_row_identity_for_table(
    datasource_id: int,
    table_name: str,
    fields: List[str],
) -> None:
    """已退役（见 ``ensure_synthetic_row_identity`` 注释）：独立会话的后台重算入口，
    现在为空操作。"""
    logger.info(
        "synthetic row identity retired: no-op datasource=%s table=%s",
        datasource_id,
        table_name,
    )
    return None


async def persist_composite_relationship_facts(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    candidates: List[Dict[str, Any]],
    user_id: Optional[int] = None,
) -> int:
    """组合键关系落地：为关系两侧物化连接合成字段，并以合成字段为端点
    写入单字段来源事实（SourceRelationshipFact 契约不变）。返回确认数。"""
    from services.tools.adapters.data_access import (
        adapter_resolve_relationship_candidate_reviews,
    )

    decisions: List[Dict[str, Any]] = []
    for candidate in candidates:
        source = candidate.get("source") or {}
        target = candidate.get("target") or {}
        source_table = str(source.get("table_name") or "").strip()
        target_table = str(target.get("table_name") or "").strip()
        source_fields = [str(field) for field in (source.get("fields") or [])]
        target_fields = [str(field) for field in (target.get("fields") or [])]
        # 字段名直接进入 SQL 表达式：过滤含引号/反斜杠的异常名
        source_fields = [
            field for field in source_fields
            if field and "'" not in field and "\\" not in field
        ]
        target_fields = [
            field for field in target_fields
            if field and "'" not in field and "\\" not in field
        ]
        if not (source_table and target_table and source_fields and target_fields):
            continue
        join_field = join_field_name(source_table, source_fields, target_table, target_fields)
        await _upsert_join_key_column(
            db,
            datasource_id=int(datasource_id),
            table_name=source_table,
            fields=source_fields,
            join_field=join_field,
        )
        await _upsert_join_key_column(
            db,
            datasource_id=int(datasource_id),
            table_name=target_table,
            fields=target_fields,
            join_field=join_field,
        )
        column = {**join_key_column(source_fields, target_fields), "name": join_field}
        await _register_column(
            db,
            datasource_id=int(datasource_id),
            table_name=source_table,
            column=column,
        )
        await _register_column(
            db,
            datasource_id=int(datasource_id),
            table_name=target_table,
            column=column,
        )
        evidence = candidate.get("composite_evidence") or {}
        decisions.append({
            "source": {
                "datasource_id": int(datasource_id),
                "table_name": source_table,
                "field_name": join_field,
            },
            "target": {
                "datasource_id": int(datasource_id),
                "table_name": target_table,
                "field_name": join_field,
            },
            "action": "confirm",
            "semantic_reason": (
                f"组合键关联（{'、'.join(source_fields)} → {'、'.join(target_fields)}），"
                f"平台合成连接键 {join_field}"
            )[:300],
            "validation_evidence": dict(evidence or {}),
        })
    if not decisions:
        return 0
    resolve_result, _status, _success = await adapter_resolve_relationship_candidate_reviews(
        db,
        payload={
            "project_id": int(project_id),
            "decisions": decisions,
            "user_id": int(user_id) if user_id else None,
        },
        conversation=None,
    )
    return int((resolve_result or {}).get("confirmed_count") or 0)
