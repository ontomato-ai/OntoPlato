"""只读 SQL 数据集：把一条受控查询物化成项目内的可建模来源（P1-a 第一块，2026-10-10）。

为什么需要
----------
平台原本只认"表/视图"作来源（视图支持 2026-10-10 才补上），而真实场景里：
- 源库**不给建视图的权限**（跨库 join、口径拼装只能在查询里表达）；
- 同一逻辑表被**按时间/地域分片**成多张物理表，需要 UNION 成一份再建模；
- 需要"先 DISTINCT 再建对象"这类必须在查询里做的收敛。
这些形态过去只能靠用户回源库改结构（把平台契约缺口转嫁给用户）。

做法
----
把一条**只读 SELECT** 在源库执行 → 物化进项目托管源（`datasource_rows`，与文件源同一套：
稳定行键 + `table_schemas`）→ 下游建模 / 身份 / 映射 / 发布 / 同步**全部复用既有链路**
（包括 P0-2 的 `__datagov_row_key`，所以无唯一键的查询结果也能有确定性身份）。

安全口径（硬约束，缺一不可）
--------------------------
1. 只允许**单条** `SELECT` / `WITH` 查询：禁分号（多语句）、禁注释、禁任何 DDL/DML/事务/COPY/存储过程关键字；
2. 行数上限由服务**强制追加**（不信任 SQL 里自带的 LIMIT），默认 20000、上限 200000；
3. 只读连接由数据源账号承担（平台约定只读账号）；本服务自身不执行任何写操作，
   只写平台自己的 `datasource_rows` / `table_schemas` / 数据修订。
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DataSource,
    DatasourceRow,
    SourceDataChangeBatch,
    SourceDataRevision,
    TableSchema,
)
from services.managed_file_data_service import build_row_key, canonical_row_hash
from services.synthetic_row_identity import with_row_key_column

# 承载数据集的托管源配置标记（一个项目一个容器，表名即数据集名）
DATASET_HOST_CONFIG_KEY = "sql_dataset_host"
DATASET_HOST_NAME = "SQL 数据集"
DATASET_SOURCE_KIND = "sql_dataset"
DEFAULT_ROW_LIMIT = 20_000
MAX_ROW_LIMIT = 200_000

_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(insert|update|delete|merge|upsert|replace|drop|alter|create|truncate|grant|revoke|"
    r"comment|copy|call|do|vacuum|analyze|refresh|set|reset|begin|commit|rollback|savepoint|"
    r"lock|execute|prepare|deallocate|into)\b",
    re.IGNORECASE,
)
_ALLOWED_START = re.compile(r"^(select|with)\b", re.IGNORECASE)
_TECHNICAL_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,60}$")
_QUALIFIED_COLUMN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,60}\.[A-Za-z][A-Za-z0-9_]{0,60}$")


class SqlDatasetError(ValueError):
    """数据集定义/执行不合法（报文直接面向用户，必须可执行）。"""


def normalize_dataset_sql(sql: Any) -> str:
    """校验并归一化一条只读查询（唯一入口，创建与刷新都走它）。"""

    text = str(sql or "").strip().rstrip(";").strip()
    if not text:
        raise SqlDatasetError("SQL 不能为空")
    if ";" in text:
        raise SqlDatasetError("只允许单条查询：SQL 里不能出现分号（多语句会被拒绝）")
    if "--" in text or "/*" in text:
        raise SqlDatasetError("SQL 里不能带注释（-- 或 /* */），请去掉后重试")
    if not _ALLOWED_START.match(text):
        raise SqlDatasetError("只允许只读查询：SQL 必须以 SELECT 或 WITH 开头")
    forbidden = _FORBIDDEN_KEYWORDS.search(text)
    if forbidden:
        raise SqlDatasetError(
            f"只允许只读查询：SQL 里出现了写操作/DDL 关键字 {forbidden.group(0).upper()}"
        )
    return text


def build_merge_dataset_sql(
    *,
    primary: Mapping[str, Any],
    extensions: Sequence[Mapping[str, Any]],
    join_type: str = "left",
) -> str:
    """把「主表 + 若干扩展表」的多表合一**物化成一条只读 SELECT**（目标 ④ / ⑤ 派生数据集）。

    为什么需要它：`multi_table_merge` 的 `source_key_mappings` 只声明了**各表自己的本地键字段**，
    **没有 join 条件**；而执行层（`MappingIRExecutor`）只能拿到"当前这一行"（`rows_by_table`），
    所以跨表身份**算不出来**——现状是明确阻断（不再静默 0 行）。把 join 先物化成一张数据集后，
    对象的身份就回到"单表 + 行键"这条已真机验证过的路径上，**不必改 data-sync 的执行模型**。

    表规格：``{table_name, alias?, key_fields: [..], on: [{left: "t1.a", right: "t2.b"}]}``
    - `on` 描述**该表怎么连到已列出的表**（主表不需要 `on`）。
    - 输出列 = 主表键字段（原名）+ 各扩展表键字段（`{alias}_{字段}`，避免同名冲突，身份表达式可直接引用）。
    - 表名/别名/字段名一律按技术名白名单校验，`on` 必须是 `别名.字段` 形式 → 不拼用户原文，杜绝注入。
    - 生成的 SQL 会**再过一遍 `normalize_dataset_sql`**（只读校验），保证调用方拿到的一定可执行。
    """

    normalized_join = str(join_type or "left").strip().lower()
    if normalized_join not in {"left", "inner"}:
        raise SqlDatasetError("只支持 left / inner 两种连接方式")
    if not isinstance(extensions, Sequence) or not list(extensions):
        raise SqlDatasetError("多表合一至少需要一个扩展表")

    def _table_spec(spec: Any, *, index: int) -> tuple[str, str, list[str], list[tuple[str, str]]]:
        if not isinstance(spec, Mapping):
            raise SqlDatasetError(f"第 {index} 个表规格必须是对象")
        table_name = str(spec.get("table_name") or "").strip()
        if not _TECHNICAL_NAME.match(table_name):
            raise SqlDatasetError(f"表名不合法：{table_name or '<empty>'}")
        alias = str(spec.get("alias") or ("p" if index == 0 else f"e{index}")).strip()
        if not _TECHNICAL_NAME.match(alias):
            raise SqlDatasetError(f"表别名不合法：{alias or '<empty>'}")
        key_fields = [str(item or "").strip() for item in (spec.get("key_fields") or [])]
        if not key_fields:
            raise SqlDatasetError(f"表 {table_name} 缺少 key_fields（本地键字段）")
        for field in key_fields:
            if not _TECHNICAL_NAME.match(field):
                raise SqlDatasetError(f"键字段不合法：{field or '<empty>'}")
        joins: list[tuple[str, str]] = []
        for condition in spec.get("on") or []:
            if not isinstance(condition, Mapping):
                raise SqlDatasetError("on 条件必须是对象（left/right）")
            left = str(condition.get("left") or "").strip()
            right = str(condition.get("right") or "").strip()
            if not _QUALIFIED_COLUMN.match(left) or not _QUALIFIED_COLUMN.match(right):
                raise SqlDatasetError(
                    f"on 条件必须写成 别名.字段 形式：{left or '<empty>'} / {right or '<empty>'}"
                )
            joins.append((left, right))
        if index > 0 and not joins:
            raise SqlDatasetError(f"扩展表 {table_name} 缺少 on 连接条件（没有 join 条件就算不出跨表身份）")
        return table_name, alias, key_fields, joins

    primary_table, primary_alias, primary_keys, _ = _table_spec(primary, index=0)
    extension_specs = [
        _table_spec(spec, index=index + 1) for index, spec in enumerate(extensions)
    ]
    aliases = [primary_alias] + [item[1] for item in extension_specs]
    if len(set(aliases)) != len(aliases):
        raise SqlDatasetError(f"表别名重复：{aliases}")

    columns = [f"{primary_alias}.{field} as {field}" for field in primary_keys]
    for _table, alias, key_fields, _joins in extension_specs:
        columns.extend(f"{alias}.{field} as {alias}_{field}" for field in key_fields)

    sql = f"select {', '.join(columns)} from {primary_table} {primary_alias}"
    for table_name, alias, _key_fields, joins in extension_specs:
        conditions = " and ".join(f"{left} = {right}" for left, right in joins)
        sql += f" {normalized_join} join {table_name} {alias} on {conditions}"
    # 自检：生成物必须能过只读校验（否则调用方会拿到一条注定被拒的 SQL）
    return normalize_dataset_sql(sql)


def build_merge_spec_from_identity_rule(identity_rule: Mapping[str, Any]) -> dict[str, Any]:
    """从 `multi_table_merge` 身份规则推导多表合一规格（目标 ④ 的收官件）。

    **join 条件不用外键也能推**：`source_key_mappings` 按"主表在前、扩展表随后"的顺序，逐表给出
    **本地键字段**；多表合一的语义就是"各表本地键彼此相等"（真机样例：
    `session.DialogueID` ↔ `af_customer_service_session.dialogue_id`），因此
    `on = e{i}.{扩展表第 j 个键} = p.{主表第 j 个键}`。

    返回
    ----
    ``{"route": "single_source_sql", "sql": ..., "primary": {...}, "extensions": [...]}``
        —— 所有表都在**同一个数据源**里：可以直接物化成 SQL 数据集（`create_sql_dataset`）。
    ``{"route": "cross_source", "primary": {...}, "extensions": [...]}``
        —— 表分散在多个数据源：**一条 SQL 跑不了**（SQL 只能在单个源库执行）。
        真机现实：现存 `multi_table_merge` 对象几乎都是"库表 + 文件表"跨源形态
        （如项目 4/6/32 的 `session` + `af_*`，两边 `datasource_id` 不同）。
        跨源要么把扩展表先接入同一库，要么走平台侧物化（读多源、按本地键匹配后写成数据集行）。
        这里**如实返回 cross_source 并给出各源本地键**，不假装能生成 SQL。
    """

    if not isinstance(identity_rule, Mapping):
        raise SqlDatasetError("身份规则必须是对象")
    strategy = str(identity_rule.get("strategy") or identity_rule.get("rule_type") or "").strip().lower()
    if strategy != "multi_table_merge":
        raise SqlDatasetError(
            f"只有 multi_table_merge 需要多表合一物化，当前策略是 {strategy or '<empty>'}"
        )
    mappings = identity_rule.get("source_key_mappings")
    if not isinstance(mappings, Sequence) or len(list(mappings)) < 2:
        raise SqlDatasetError("multi_table_merge 至少需要两个 source_key_mappings（主表 + 扩展表）")

    specs: list[dict[str, Any]] = []
    for index, mapping in enumerate(mappings):
        if not isinstance(mapping, Mapping):
            raise SqlDatasetError(f"第 {index + 1} 个 source_key_mappings 必须是对象")
        if mapping.get("materialize_rows") is True:
            raise SqlDatasetError("独立记录来源通过各表身份键生成对象，不能按相同键连接成扩展列")
        table_name = str(mapping.get("table_name") or mapping.get("table") or "").strip()
        key_fields = [
            str(item or "").strip() for item in (mapping.get("source_key_fields") or [])
        ]
        if not _TECHNICAL_NAME.match(table_name):
            raise SqlDatasetError(f"source_key_mappings 表名不合法：{table_name or '<empty>'}")
        if not key_fields:
            raise SqlDatasetError(f"表 {table_name} 的 source_key_mappings 缺少 source_key_fields")
        try:
            datasource_id = int(mapping.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        specs.append(
            {
                "datasource_id": datasource_id,
                "table_name": table_name,
                "key_fields": key_fields,
                "alias": "p" if index == 0 else f"e{index}",
            }
        )

    primary = specs[0]
    extensions = specs[1:]
    if not primary["datasource_id"] or any(not item["datasource_id"] for item in extensions):
        raise SqlDatasetError("source_key_mappings 必须带 datasource_id（否则不知道该去哪个源取数）")
    for index, extension in enumerate(extensions):
        if len(extension["key_fields"]) != len(primary["key_fields"]):
            raise SqlDatasetError(
                "各表的本地键个数必须一致（身份是这些键值的确定性哈希）："
                f"主表 {len(primary['key_fields'])} 个 / {extension['table_name']} {len(extension['key_fields'])} 个"
            )
        extension["on"] = [
            {
                "left": f"{extension['alias']}.{extension_key}",
                "right": f"{primary['alias']}.{primary_key}",
            }
            for primary_key, extension_key in zip(primary["key_fields"], extension["key_fields"])
        ]

    same_source = len({item["datasource_id"] for item in specs}) == 1
    if not same_source:
        return {"route": "cross_source", "primary": primary, "extensions": extensions, "sql": None}
    sql = build_merge_dataset_sql(primary=primary, extensions=extensions)
    return {
        "route": "single_source_sql",
        "primary": primary,
        "extensions": extensions,
        "sql": sql,
    }


def build_json_expand_dataset_sql(
    *,
    from_sql: str | None = None,
    table_name: str | None = None,
    alias: str = "t",
    json_column: str,
    columns: Mapping[str, str],
    key_fields: Sequence[str],
    dialect: str = "postgresql",
    element_alias: str | None = None,
) -> str:
    """半结构化**多值行展开** → 派生数据集 SQL（目标 ⑥，方案①：交给源库展开）。

    为什么走源库：JSON 数组展开会**改变行基数**（一行 → N 行）。在平台侧做就要改流水线的行基数契约
    （身份唯一性判定、失败分类都受影响）；而源库一行 SQL 就能展开，展开后就是一张普通表——
    行键、身份、映射、发布全走**已验证的路径**。

    约定：
    - 数据来源二选一：`table_name`（物理表）或 `from_sql`（**只读子查询**，会被 `normalize_dataset_sql` 校验；
      便于先算再展开，如 `select id, jsonb_build_array(a,b) as tags from t`）。
    - `json_column`：要展开的 JSON 数组列；`columns`：数组元素里要取出的字段 → 目标列名。
    - `key_fields`：**展开后每行仍唯一的列**（通常 = 原行键 + 元素内某个唯一字段），必须在输出列里存在。
    - `dialect ∈ {postgresql, mysql}`：
      - PostgreSQL：`jsonb_array_elements(t.col::jsonb) el` + `el->>'field'`；
      - MySQL：`json_table(t.col, '$[*]' columns (...)) el`（MySQL 必须声明列类型，所以 `columns` 里的
        类型会直接落进 `columns(...)` 子句；`text`/`varchar` 一律写 `varchar(512)`）。
    """

    normalized_dialect = str(dialect or "postgresql").strip().lower()
    if normalized_dialect not in {"postgresql", "mysql"}:
        raise SqlDatasetError(f"JSON 展开目前支持 postgresql / mysql，收到 {normalized_dialect or '<empty>'}")
    table = str(table_name or "").strip()
    subquery = str(from_sql or "").strip()
    if bool(table) == bool(subquery):
        raise SqlDatasetError("JSON 展开需要二选一：table_name 或 from_sql（只读子查询）")
    if table and not _TECHNICAL_NAME.match(table):
        raise SqlDatasetError(f"表名不合法：{table}")
    if not _TECHNICAL_NAME.match(str(alias or "")):
        raise SqlDatasetError(f"表别名不合法：{alias or '<empty>'}")
    json_field = str(json_column or "").strip()
    if not _TECHNICAL_NAME.match(json_field):
        raise SqlDatasetError(f"JSON 列名不合法：{json_field or '<empty>'}")
    if not isinstance(columns, Mapping) or not columns:
        raise SqlDatasetError("JSON 展开至少要声明一个要取出的字段（columns）")
    for source_field, target_column in columns.items():
        if not _TECHNICAL_NAME.match(str(source_field or "")):
            raise SqlDatasetError(f"JSON 字段名不合法：{source_field or '<empty>'}")
        if not _TECHNICAL_NAME.match(str(target_column or "")):
            raise SqlDatasetError(f"目标列名不合法：{target_column or '<empty>'}")
    key_list = [str(item).strip() for item in (key_fields or []) if str(item).strip()]
    if not key_list:
        raise SqlDatasetError("JSON 展开必须给 key_fields（展开后每行唯一的列）")
    produced = {str(item) for item in columns.values()}
    element = str(element_alias or f"{json_field}_item").strip()
    if not _TECHNICAL_NAME.match(element):
        raise SqlDatasetError(f"元素别名不合法：{element or '<empty>'}")

    if subquery:
        inner = normalize_dataset_sql(subquery)
        source = f"({inner}) {alias}"
    else:
        source = f"{table} {alias}"

    # key_fields 里的列：要么由 JSON 取值产出（在 columns 里），要么是外层列（原样带出）。
    # 外层列无法静态校验是否存在（子查询模式更不行），交由源库报错——错误原样回报给用户。
    select_parts: list[str] = [
        f"{alias}.{key} as {key}" for key in key_list if key not in produced
    ]
    if normalized_dialect == "postgresql":
        select_parts.extend(
            f"{element}->>'{source_field}' as {target_column}"
            for source_field, target_column in columns.items()
        )
        sql = (
            f"select {', '.join(select_parts)} from {source}, "
            f"jsonb_array_elements({alias}.{json_field}::jsonb) as {element}"
        )
    else:
        json_columns = ", ".join(
            f"{target_column} varchar(512) path '$.{source_field}'"
            for source_field, target_column in columns.items()
        )
        select_parts.extend(
            f"{element}.{target_column} as {target_column}" for target_column in columns.values()
        )
        sql = (
            f"select {', '.join(select_parts)} from {source}, "
            f"json_table({alias}.{json_field}, '$[*]' columns ({json_columns})) as {element}"
        )
    return normalize_dataset_sql(sql)


DOCUMENT_DATASET_SOURCE_KIND = "document_dataset"

# 文档分块数据集**默认**对外暴露的列：只给"文档对象当属性用得上"的业务列。
# 为什么不把整表列都摊开（真机踩点，2026-10-10 第 52 轮）：`file_id/datasource_id/token_count/
# char_count/source_ref` 是**平台记账列**，摊开后发布候选的「来源字段覆盖」门禁会要求逐列处置
# （13 列已映射 5、未处置 8 → 候选被拦），而它们本来就不该成为对象属性。
# 需要更多列（如 token_count 做统计属性）时用 `columns=` 显式追加。
_DOCUMENT_DATASET_DEFAULT_COLUMNS: tuple[str, ...] = (
    "document_id",
    "chapter_no",
    "chapter_title",
    "chunk_index",
    "chunk_key",
    "content",
    "summary",
    "keywords",
)

# 允许显式追加的列（含平台记账列——调用方明确要才给，避免默认摊开触发覆盖门禁）
_DOCUMENT_CHUNK_KNOWN_COLUMNS: frozenset[str] = frozenset(
    set(_DOCUMENT_DATASET_DEFAULT_COLUMNS)
    | {"file_id", "datasource_id", "token_count", "char_count", "source_ref"}
)


async def upsert_document_dataset(
    db: AsyncSession,
    *,
    project_id: int,
    name: str,
    document_ids: Sequence[int] | None = None,
    datasource_id: int | None = None,
    key_fields: Sequence[str] | None = None,
    row_limit: int | None = None,
    actor_id: int | None = None,
    columns: Sequence[str] | None = None,
) -> dict[str, Any]:
    """把**文档分块**物化成数据集（目标 ⑧ 的"文档对象物化"）。

    为什么走数据集：文档对象过去只有 `document_concept` 这种纯语义形态，
    **结构上不可物化**（没有行）。而 `document_chunks` 本来就有行——
    一块一行，天然带稳定键（`chunk_key`）与层级信息（章节/块序）。
    物化成数据集后，文档对象就能像表一样：写身份（行键）、映射属性、发布同步。

    口径：
    - 只取 `document_chunks` 里该项目的块；可用 `document_ids` / `datasource_id` 缩小范围；
    - 每块一行，列见 `_DOCUMENT_DATASET_COLUMNS`（含 `chunk_key`/章节/内容/摘要/关键词/字数）；
    - 默认 `key_fields=["chunk_key"]`（块级稳定键）；**不唯一时**由 `_assert_unique_dataset_keys`
      给出可执行报错（不静默合并）；
    - 复用 `_persist_dataset_rows`：整表替换 + 行键 + schema 注册 + 数据修订（与 SQL 数据集**同一条写路径**）。
    """

    from app.models import DocumentChunk

    limit = int(row_limit or DEFAULT_ROW_LIMIT)
    if limit <= 0 or limit > MAX_ROW_LIMIT:
        raise SqlDatasetError(f"行数上限必须在 1 ~ {MAX_ROW_LIMIT} 之间")
    key_fields_clean = [str(item).strip() for item in (key_fields or ["chunk_key"]) if str(item).strip()]

    query = select(DocumentChunk).where(DocumentChunk.project_id == int(project_id))
    if document_ids:
        query = query.where(DocumentChunk.document_id.in_([int(item) for item in document_ids]))
    if datasource_id:
        query = query.where(DocumentChunk.datasource_id == int(datasource_id))
    chunks = (
        await db.execute(
            query.order_by(DocumentChunk.document_id.asc(), DocumentChunk.chunk_index.asc()).limit(limit)
        )
    ).scalars().all()
    if not chunks:
        raise SqlDatasetError(
            "该项目下没有可物化的文档分块（documents 还没解析成块，或筛选条件没命中）"
        )

    rows: list[dict[str, Any]] = []
    exposed_columns = [
        str(item).strip() for item in (columns or _DOCUMENT_DATASET_DEFAULT_COLUMNS) if str(item).strip()
    ]
    unknown = [item for item in exposed_columns if item not in _DOCUMENT_CHUNK_KNOWN_COLUMNS]
    if unknown:
        raise SqlDatasetError(
            f"文档数据集不认识的列：{unknown}；可选：{sorted(_DOCUMENT_CHUNK_KNOWN_COLUMNS)}"
        )
    for chunk in chunks:
        rows.append({column: getattr(chunk, column, None) for column in exposed_columns})

    host = await _dataset_host(db, project_id=int(project_id))
    table_name = dataset_table_name(name)
    dataset_meta = {
        "source_object_kind": DOCUMENT_DATASET_SOURCE_KIND,
        "dataset": {
            "kind": "document_chunks",
            "document_count": len(
                {str(getattr(item, "document_id", "") or "") for item in chunks} - {""}
            ),
            "chunk_count": len(rows),
            "filters": {
                "document_ids": [int(item) for item in (document_ids or [])],
                "datasource_id": int(datasource_id) if datasource_id else None,
            },
            "key_fields": key_fields_clean,
            "row_limit": limit,
            "name": str(name).strip(),
        },
    }
    persisted = await _persist_dataset_rows(
        db,
        project_id=int(project_id),
        host=host,
        table_name=table_name,
        name=name,
        rows=rows,
        key_fields=key_fields_clean,
        dataset_meta=dataset_meta,
        content_source=json.dumps(dataset_meta["dataset"], ensure_ascii=False, sort_keys=True),
        actor_id=actor_id,
    )
    return {
        **persisted,
        "route": "document_chunks",
        "document_count": dataset_meta["dataset"]["document_count"],
    }


async def delete_dataset(
    db: AsyncSession,
    *,
    project_id: int,
    table_name: str,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """删除一个数据集（SQL / 文档 / 合并通用）：删行 → 删 schema → **把依赖它的字段映射标失效**。

    为什么必须标失效（真机踩点，2026-10-10 第 52 轮）：删除端点起初只删行与 schema 行，
    依赖该数据集的字段映射仍留在库里。之后建发布候选时，这些映射会报
    `source_schema_not_found：字段映射引用的来源表 … 不存在`——**残留映射变成发布阻断项**，
    用户看到的是"我明明删了数据集，候选却过不去"。
    这正是 `docs/architecture/2026-10-09-删除联动与依赖清理口径.md` 的 **B 类"标记失效"**：
    保留行有追溯价值，但不得再被当成活跃事实 → 写 `scope_suppressed=True`（与
    `services/datasource_purge.py` 同口径）。
    """

    from sqlalchemy import update as sa_update

    from app.models import OntologyFieldMapping
    from app.time_utils import utc_now

    target = str(table_name or "").strip()
    if not target:
        raise SqlDatasetError("缺少数据集表名")
    hosts = (
        await db.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.type == "staging",
            )
        )
    ).scalars().all()
    host_ids = [
        int(item.id)
        for item in hosts
        if isinstance(item.config, dict) and item.config.get(DATASET_HOST_CONFIG_KEY)
    ]
    if not host_ids:
        raise SqlDatasetError("当前项目还没有数据集宿主")
    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id.in_(host_ids),
                TableSchema.table_name == target,
            )
        )
    ).scalars().first()
    if schema is None:
        raise SqlDatasetError(f"数据集不存在：{target}")

    host_id = int(schema.data_source_id)
    deleted = await db.execute(
        delete(DatasourceRow).where(
            DatasourceRow.datasource_id == host_id,
            DatasourceRow.table_name == target,
        )
    )
    await db.delete(schema)

    suppressed = await db.execute(
        sa_update(OntologyFieldMapping)
        .where(
            OntologyFieldMapping.project_id == int(project_id),
            OntologyFieldMapping.datasource_id == host_id,
            OntologyFieldMapping.table_name == target,
            OntologyFieldMapping.scope_suppressed.is_(False),
        )
        .values(
            scope_suppressed=True,
            scope_suppressed_reason=f"数据集已删除：{target}",
            scope_suppressed_by=int(actor_id) if actor_id is not None else None,
            scope_suppressed_at=utc_now(),
        )
    )
    await db.flush()
    return {
        "table_name": target,
        "datasource_id": host_id,
        "deleted_rows": max(0, int(getattr(deleted, "rowcount", 0) or 0)),
        "suppressed_mappings": max(0, int(getattr(suppressed, "rowcount", 0) or 0)),
    }


def build_union_dataset_sql(
    *,
    shards: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    include_shard: bool = True,
    shard_column: str = "source_shard",
) -> str:
    """**分片表 UNION ALL** → 派生数据集 SQL（目标 ⑤）。

    真实形态：同构表按时间/地域分片（`order_2024` / `order_2025`），或同一张表按条件切成多个逻辑分片。
    过去用户必须自己手写 `union all` 并保证列序一致；这里把这件确定性的事做掉。

    分片规格（二选一）：
    - `{"table_name": "order_2024", "label"?: "2024"}`；
    - `{"source_sql": "select id, amount from order where created_at < '2025-01-01'", "label"?: "2024"}`
      （只读子查询，便于"同一张表按条件切片"；同样过 `normalize_dataset_sql`）。
    - `include_shard=True`（默认）时每行带 `source_shard` 列＝该行来自哪个分片——
      **分片表常见"各分片内键唯一、跨分片可能重号"**，行键要唯一就得把它一起算进 key_fields。
    """

    items = [item for item in (shards or []) if isinstance(item, Mapping)]
    if len(items) < 2:
        raise SqlDatasetError("分片 UNION 至少需要两个分片")
    column_list = [str(item).strip() for item in (columns or []) if str(item).strip()]
    if not column_list:
        raise SqlDatasetError("分片 UNION 必须声明要输出的列（columns）")
    seen_columns: set[str] = set()
    for column in column_list:
        if not _TECHNICAL_NAME.match(column):
            raise SqlDatasetError(f"列名不合法：{column}")
        if column in seen_columns:
            raise SqlDatasetError(f"列名重复：{column}")
        seen_columns.add(column)
    shard_name = str(shard_column or "source_shard").strip()
    if include_shard and not _TECHNICAL_NAME.match(shard_name):
        raise SqlDatasetError(f"分片标识列名不合法：{shard_name or '<empty>'}")
    if include_shard and shard_name in seen_columns:
        raise SqlDatasetError(f"分片标识列与业务列重名：{shard_name}")

    labels: list[str] = []
    selects: list[str] = []
    for index, item in enumerate(items):
        table = str(item.get("table_name") or "").strip()
        subquery = str(item.get("source_sql") or "").strip()
        if bool(table) == bool(subquery):
            raise SqlDatasetError(f"第 {index + 1} 个分片需要二选一：table_name 或 source_sql")
        if table and not _TECHNICAL_NAME.match(table):
            # 先校验分片自身字段，再算标识——否则报错会指向"标识不合法"而看不出是表名写错
            raise SqlDatasetError(f"分片表名不合法：{table}")
        label = str(item.get("label") or table or f"shard_{index + 1}").strip()
        if not _TECHNICAL_NAME.match(label):
            raise SqlDatasetError(f"分片标识不合法：{label or '<empty>'}")
        if label in labels:
            raise SqlDatasetError(f"分片标识重复：{label}")
        labels.append(label)
        if table:
            projection = ", ".join(column_list)
            selects.append(f"select {projection} from {table}")
        else:
            inner = normalize_dataset_sql(subquery)
            projection = ", ".join(column_list)
            selects.append(f"select {projection} from ({inner}) {label}")
    if include_shard:
        selects = [
            f"select '{label}' as {shard_name}, " + statement.split("select ", 1)[1]
            for label, statement in zip(labels, selects)
        ]
    return normalize_dataset_sql(" union all ".join(selects))


def dataset_table_name(name: Any) -> str:
    """数据集名 → 物理表名：可读前缀 + 短哈希（同名稳定、改名新建）。"""

    raw = str(name or "").strip()
    if not raw:
        raise SqlDatasetError("数据集名称不能为空")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_").lower() or "dataset"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    table_name = f"ds_{slug[:40]}_{digest}"
    if not _TECHNICAL_NAME.match(table_name):
        raise SqlDatasetError(f"数据集名称无法生成合法表名：{raw}")
    return table_name


def _column_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "bigint"
    if isinstance(value, float):
        return "double"
    if isinstance(value, Decimal):
        return "decimal"
    if hasattr(value, "isoformat"):
        return "timestamp"
    return "string"


def json_safe_row(row: Mapping[str, Any] | None) -> dict[str, Any]:
    """把源库返回值规整成 JSON 可序列化形态。

    真机缺陷（2026-10-10）：MySQL 的 DECIMAL 列返回 `decimal.Decimal`，直接塞进
    `datasource_rows.row_data`（JSON 列）会在 flush 时报
    `Object of type Decimal is not JSON serializable` → 整个数据集创建 500。

    口径与平台既有实现一致（`file_onboarding._json_safe_cell` /
    `data_sync_publication_plan._json_safe` / `ontology_mapping.support._json_safe_value`）：
    Decimal → **精确十进制字符串**（不转 float，避免金额精度漂移；映射层需要数值时用 type_cast），
    日期时间 → ISO 字符串，bytes → hex 字符串，dict/list 递归规整，其余非标量 → str。
    """

    if row is None:
        return {}
    result: dict[str, Any] = {}
    for key, value in dict(row).items():
        result[str(key)] = _json_safe_value(value)
    return result


def _json_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (list, tuple, set)):
        return [_json_safe_value(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    return str(value)


def _infer_columns(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    ordered: list[str] = []
    types: dict[str, str] = {}
    for row in rows:
        for key, value in dict(row or {}).items():
            name = str(key)
            if name not in types:
                ordered.append(name)
                types[name] = "string"
            if value is not None and types[name] == "string":
                types[name] = _column_type(value)
    return [
        {
            "name": name,
            "field_name": name,
            "type": types[name],
            "data_type": types[name],
            "display_name": name,
            "semantic_description": f"SQL 数据集列 {name}",
        }
        for name in ordered
    ]


RowFetcher = Callable[[DataSource, str, int], Awaitable[list[dict[str, Any]]]]
# 跨源合并取数钩子：`(datasource_id, table_name, limit) -> rows`（测试注入用）
TableRowFetcher = Callable[..., Awaitable[list[dict[str, Any]]]]


async def _default_fetch_rows(
    db: AsyncSession,
    datasource: DataSource,
    sql: str,
    limit: int,
) -> list[dict[str, Any]]:
    """默认取数：用该数据源的连接器执行只读查询（在线关系型源）。"""

    from services.connector_manager import connector_manager
    from services.datasource_secret_service import hydrate_datasource_config

    source_type = str(datasource.type or "").strip().lower()
    config = await hydrate_datasource_config(
        db,
        project_id=int(datasource.project_id),
        connector_key=source_type,
        config=datasource.config or {},
        datasource_id=int(datasource.id),
    )
    connector = connector_manager.get_connector(source_type, config)
    if not hasattr(connector, "execute_query"):
        raise SqlDatasetError(
            f"数据源类型 {source_type or '<空>'} 不支持执行只读查询（SQL 数据集需要关系型数据源）"
        )
    try:
        rows = await connector.execute_query(sql, limit=limit)
    except SqlDatasetError:
        raise
    except Exception as exc:  # 源库报错原样带出，用户要看得懂
        raise SqlDatasetError(f"源库执行失败：{exc}") from exc
    finally:
        close = getattr(connector, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # 关闭失败不影响结果
                pass
    return [dict(row) for row in (rows or [])]


async def _dataset_host(db: AsyncSession, *, project_id: int) -> DataSource:
    """取（或建）项目里的数据集托管源。"""

    existing = (
        await db.execute(
            select(DataSource)
            .where(
                DataSource.project_id == int(project_id),
                DataSource.type == "staging",
            )
            .order_by(DataSource.id.asc())
        )
    ).scalars().all()
    for item in existing:
        config = item.config if isinstance(item.config, dict) else {}
        if config.get(DATASET_HOST_CONFIG_KEY):
            return item
    host = DataSource(
        project_id=int(project_id),
        name=DATASET_HOST_NAME,
        type="staging",
        config={DATASET_HOST_CONFIG_KEY: True, "source_kind": DATASET_SOURCE_KIND},
        status="connected",
    )
    db.add(host)
    await db.flush()
    return host


async def upsert_sql_dataset(
    db: AsyncSession,
    *,
    project_id: int,
    source_datasource_id: int,
    name: str,
    sql: str,
    key_fields: Iterable[str] | None = None,
    row_limit: int | None = None,
    actor_id: int | None = None,
    fetch_rows: RowFetcher | None = None,
    composition_provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """创建或刷新一个 SQL 数据集（同名即刷新：整表替换 + 新数据修订）。"""

    if re.fullmatch(r"composition_[0-9]+_[A-Za-z_][A-Za-z0-9_]*", str(name or "").strip()) and composition_provenance is None:
        raise SqlDatasetError("画布组合的数据集名称受保护，仅能按已保存的组合计划刷新，不允许用手写 SQL 替换。")
    normalized_sql = normalize_dataset_sql(sql)
    table_name = dataset_table_name(name)
    limit = int(row_limit or DEFAULT_ROW_LIMIT)
    if limit <= 0 or limit > MAX_ROW_LIMIT:
        raise SqlDatasetError(f"行数上限必须在 1 ~ {MAX_ROW_LIMIT} 之间")
    key_fields_clean = [str(item).strip() for item in (key_fields or []) if str(item).strip()]

    source = await db.get(DataSource, int(source_datasource_id))
    if source is None or int(source.project_id) != int(project_id):
        raise SqlDatasetError("源数据源不存在或不属于当前项目")

    rows = (
        await fetch_rows(source, normalized_sql, limit)
        if fetch_rows is not None
        else await _default_fetch_rows(db, source, normalized_sql, limit)
    )
    if len(rows) > limit:
        rows = rows[:limit]

    host = await _dataset_host(db, project_id=int(project_id))
    dataset_meta = {
        "source_object_kind": DATASET_SOURCE_KIND,
        "dataset": {
            "sql": normalized_sql,
            "source_datasource_id": int(source.id),
            "source_datasource_name": str(source.name or ""),
            "key_fields": key_fields_clean,
            "row_limit": limit,
            "name": str(name).strip(),
        },
    }
    if composition_provenance is not None:
        dataset_meta["composition"] = composition_provenance
    persisted = await _persist_dataset_rows(
        db,
        project_id=int(project_id),
        host=host,
        table_name=table_name,
        name=name,
        rows=rows,
        key_fields=key_fields_clean,
        dataset_meta=dataset_meta,
        content_source=f"sql:{normalized_sql}",
        actor_id=actor_id,
    )
    return {**persisted, "sql": normalized_sql, "source_datasource_id": int(source.id)}


def _assert_unique_dataset_keys(
    rows: Sequence[Mapping[str, Any]], key_fields: Sequence[str]
) -> None:
    """声明的业务键必须在结果里唯一，否则**当场给可执行的报错**。

    真机事故（2026-10-10，项目 12）：用 `key_fields=['customer_id']` 建数据集，
    而一个客户有多张订单 → 两行算出同一个行键 → 撞 `datasource_rows` 的
    `(datasource_id, table_name, row_key)` 唯一索引，用户看到的是 **asyncpg 的
    IntegrityError 原文（含 SQL 与参数）**，既看不懂也不知道怎么办。

    这里提前拦下并给出两条可执行选择：① 补上能唯一标识一行的字段；
    ② 留空 `key_fields`（行键退化为 `physical:<表>:row:<n>`，仍然稳定、可建模、可同步）。
    **不自动降级**——静默换掉身份语义比报错更糟。
    """

    fields = [str(item).strip() for item in (key_fields or []) if str(item).strip()]
    if not fields or not rows:
        return
    seen: dict[tuple[str, ...], int] = {}
    duplicates: list[str] = []
    for row in rows:
        key = tuple(str(row.get(field) if row.get(field) is not None else "").strip() for field in fields)
        seen[key] = seen.get(key, 0) + 1
    duplicate_count = sum(1 for count in seen.values() if count > 1)
    if not duplicate_count:
        return
    for key, count in seen.items():
        if count > 1 and len(duplicates) < 3:
            duplicates.append("/".join(key) or "<空>")
    raise SqlDatasetError(
        f"声明的键字段 {fields} 在 {len(rows)} 行里有 {duplicate_count} 个重复值"
        f"（例如 {'、'.join(duplicates)}），行键必须唯一。"
        "请补上能唯一标识一行的字段，或把 key_fields 留空"
        "（行键会退化为物理行号，仍然稳定、可建模、可同步）。"
    )


async def _persist_dataset_rows(
    db: AsyncSession,
    *,
    project_id: int,
    host: DataSource,
    table_name: str,
    name: str,
    rows: Sequence[Mapping[str, Any]],
    key_fields: list[str],
    dataset_meta: dict[str, Any],
    content_source: str,
    actor_id: int | None,
    output_columns: list[str] | None = None,
    preserve_types: bool = False,
    keys_validated: bool = False,
) -> dict[str, Any]:
    """把一批行写成数据集（**整表替换 + 行键 + schema 注册 + 数据修订**）。

    SQL 数据集与跨源合并数据集共用这一段——**只有一份写入实现**，
    否则"幂等替换/行键/修订"三处口径迟早会漂移（本项目已多次踩过双实现漂移）。
    """

    from services.source_data_change_batch_service import APPROVAL_APPROVED

    if not keys_validated:
        _assert_unique_dataset_keys(rows, key_fields)

    # 整表替换：同一数据集的刷新必须幂等（不留旧行、不堆积重复行）
    await db.execute(
        delete(DatasourceRow).where(
            DatasourceRow.datasource_id == int(host.id),
            DatasourceRow.table_name == table_name,
        )
    )
    from services.typed_values import encode_persisted_row

    row_count = len(rows)
    pending_rows = []
    for index, row in enumerate(rows):
        if preserve_types:
            row_data, types = encode_persisted_row(row)
        else:
            row_data, types = json_safe_row(row), None
        physical_key = f"{table_name}:row:{index + 1}"
        pending_rows.append(
            dict(
                datasource_id=int(host.id),
                table_name=table_name,
                row_index=index,
                row_key=build_row_key(
                    row_data,
                    key_fields=key_fields,
                    source_row_ref={"physical_key": physical_key},
                    fallback=physical_key,
                ),
                row_data=row_data,
                row_state="active",
                row_version=1,
                row_hash=canonical_row_hash(dict(row_data)),
                source_row_ref={
                    "contract": "source_row_ref/v1",
                    "source_kind": DATASET_SOURCE_KIND,
                    "row_index": index,
                    "row_number": index + 1,
                    "physical_key": physical_key,
                    **({"typed_values": types} if types is not None else {}),
                },
            )
        )
        if len(pending_rows) >= 1000:
            await db.execute(insert(DatasourceRow), pending_rows)
            pending_rows.clear()
    if pending_rows:
        await db.execute(insert(DatasourceRow), pending_rows)
    await db.flush()

    inferred = _infer_columns(rows)
    if output_columns is not None and not rows:
        inferred = _infer_columns([dict.fromkeys(output_columns)])
    columns = with_row_key_column(inferred)
    composition = dataset_meta.get("composition") if isinstance(dataset_meta.get("composition"), dict) else {}
    table_comment = f"合并中间表 · {composition.get('target')}" if composition.get("target") else str(name).strip()
    existing_schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(host.id),
                TableSchema.table_name == table_name,
            )
        )
    ).scalars().first()
    if existing_schema is None:
        existing_schema = TableSchema(
            data_source_id=int(host.id),
            schema_name="staging",
            table_name=table_name,
            table_ref=table_name,
            table_comment=table_comment,
            columns=columns,
            primary_key=[],
            foreign_keys=[],
            indexes=[],
            semantic_metadata=dict(dataset_meta),
            row_count=row_count,
        )
        db.add(existing_schema)
    else:
        existing_schema.columns = columns
        existing_schema.table_comment = table_comment
        existing_schema.semantic_metadata = {
            **(existing_schema.semantic_metadata or {}),
            **dataset_meta,
        }
        existing_schema.row_count = row_count
    await db.flush()
    from services.source_type_profile_refresh import invalidate_local_source_type_profiles

    await invalidate_local_source_type_profiles(db, datasource_id=int(host.id), table_names=[table_name])

    # 数据修订：没有 revision 时数据源 current_data_revision_id 为空，
    # 发布来源的「数据版本/指纹」维度就是空的、变更永远判不出 stale
    # （同 bugs.md「无源建模骨架数据没有数据版本」的坑）。平台自己产生的数据
    # 不堆待处理变更事件、也不需要二次审批。
    previous_revision_id = await db.scalar(
        select(SourceDataRevision.id)
        .where(SourceDataRevision.datasource_id == int(host.id))
        .order_by(SourceDataRevision.id.desc())
        .limit(1)
    )
    active_total = int(
        (
            await db.scalar(
                select(func.count(DatasourceRow.id)).where(
                    DatasourceRow.datasource_id == int(host.id),
                    DatasourceRow.row_state == "active",
                )
            )
        )
        or 0
    )
    fingerprint = hashlib.sha256(
        f"{DATASET_SOURCE_KIND}:{int(host.id)}:{table_name}:{row_count}:{content_source}".encode(
            "utf-8"
        )
    ).hexdigest()
    revision = SourceDataRevision(
        project_id=int(project_id),
        datasource_id=int(host.id),
        parent_revision_id=int(previous_revision_id) if previous_revision_id else None,
        schema_snapshot_id=getattr(host, "current_schema_snapshot_id", None),
        content_fingerprint=fingerprint,
        row_count=active_total,
        origin=DATASET_SOURCE_KIND,
        status="accepted",
        created_by=actor_id,
    )
    db.add(revision)
    await db.flush()
    host.current_data_revision_id = revision.id
    await db.execute(update(DatasourceRow).where(
        DatasourceRow.datasource_id == int(host.id), DatasourceRow.table_name == table_name,
    ).values(data_revision_id=revision.id))
    await db.flush()
    db.add(
        SourceDataChangeBatch(
            batch_id=f"{DATASET_SOURCE_KIND}:{uuid.uuid4().hex}",
            project_id=int(project_id),
            datasource_id=int(host.id),
            revision_before_id=int(previous_revision_id) if previous_revision_id else None,
            revision_after_id=revision.id,
            idempotency_key=f"{DATASET_SOURCE_KIND}:{int(host.id)}:{table_name}:{revision.id}",
            origin=DATASET_SOURCE_KIND,
            summary={
                "insert": row_count,
                "update": 0,
                "delete": 0,
                "row_count": row_count,
                "tables": [{"table_name": table_name}],
                "event_ids": [],
                "completeness": "complete",
            },
            approval_status=APPROVAL_APPROVED,
            created_by=actor_id,
        )
    )
    await db.flush()

    return {
        "datasource_id": int(host.id),
        "datasource_name": str(host.name or ""),
        "table_name": table_name,
        "table_ref": table_name,
        "dataset_name": str(name).strip(),
        "source_object_kind": DATASET_SOURCE_KIND,
        "row_count": row_count,
        "columns": [column["name"] for column in columns],
        "key_fields": list(key_fields),
        "data_revision_id": revision.id,
    }


async def _read_table_rows(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
    limit: int,
) -> list[dict[str, Any]]:
    """按项目内已保存 Schema 读一张表的行（本地托管源走持久行，在线源走受控样本）。"""

    from services.source_data_reader import SourceDataReader

    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(datasource_id),
                TableSchema.table_name == table_name,
            )
        )
    ).scalars().first()
    read_result = await SourceDataReader(db).read_table_sample(
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        table_name=table_name,
        schema_name=str(getattr(schema, "schema_name", "") or ""),
        table_ref=str(getattr(schema, "table_ref", "") or table_name),
        limit=max(1, int(limit)),
        purpose="cross_source_merge_materialization",
        strategy="spread",
    )
    return [dict(row or {}) for row in list(read_result.rows or [])]


async def materialize_cross_source_merge(
    db: AsyncSession,
    *,
    project_id: int,
    name: str,
    identity_rule: Mapping[str, Any],
    row_limit: int | None = None,
    actor_id: int | None = None,
    fetch_table_rows: "TableRowFetcher | None" = None,
    key_fields: Sequence[str] | None = None,
) -> dict[str, Any]:
    """把**跨数据源**的多表合一物化成数据集（目标 ④ 的跨源路线）。

    为什么需要它：`multi_table_merge` 的扩展表可能与主表**不在同一个数据源**
    （真机 24 条多表规则里有 9 条如此，典型形态是"库表 + 文件表"）。
    一条 SQL 只能在单个源库执行，所以这种形态**没法用 SQL 数据集表达**；
    这里改为平台侧：逐源读行 → 按各表本地键匹配 → 写成一张带行键的数据集。
    之后对象的身份就回到"单表 + 行键"这条已真机验证的路径（不必改 data-sync 执行模型）。

    口径（不静默）：
    - 只接受 `cross_source` 规格；同源请走 `upsert_sql_dataset`（那样能在源库直接 join，更省）。
    - 扩展表在本地键上**必须唯一**：重复会让"一行主表 ↔ 多行扩展表"产生歧义，
      直接报错并给出重复键数量，**不猜、不丢行**。
    - 合并是**左连接**语义：主表每行出一条；扩展表无匹配时其列全空（并在 meta 里计数）。
    - `key_fields` 默认取主表本地键；**主表键在结果里不唯一时必须显式给一组唯一键**
      （真机样例：订单按 `customer_id` 合并时一个客户多张单 → 需 `['customer_id','order_code']`），
      否则报错说明"多表合一的身份必须唯一"，不静默降级。
    """

    spec = build_merge_spec_from_identity_rule(identity_rule)
    # 路由判定的**第二条**：即便所有表同源，只要那个源**不能执行 SQL**（staging 数据集宿主、
    # 文件型 Excel/CSV/JSON/Parquet），"在源库 join"这条路线就走不通——必须走平台侧读行合并。
    # 真机踩点（2026-10-10 项目 359）：两个数据集同属 staging 宿主 → 生成的 SQL 无处执行，
    # 报"数据源类型 staging 不支持执行只读查询"。
    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    primary_source = (
        await db.execute(
            select(DataSource).where(DataSource.id == int(spec["primary"]["datasource_id"]))
        )
    ).scalars().first()
    primary_type = str(getattr(primary_source, "type", "") or "").strip().lower()
    source_cannot_run_sql = primary_type in LOCAL_STRUCTURED_SOURCE_TYPES
    if spec["route"] != "cross_source" and not source_cannot_run_sql:
        raise SqlDatasetError(
            "所有表都在同一数据源内，请用 SQL 数据集物化（在源库直接 join 更省资源）"
        )
    limit = int(row_limit or DEFAULT_ROW_LIMIT)
    if limit <= 0 or limit > MAX_ROW_LIMIT:
        raise SqlDatasetError(f"行数上限必须在 1 ~ {MAX_ROW_LIMIT} 之间")

    tables = [spec["primary"], *spec["extensions"]]
    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for item in tables:
        key = str(item["table_name"])
        fetched = (
            await fetch_table_rows(
                datasource_id=item["datasource_id"],
                table_name=item["table_name"],
                limit=limit,
            )
            if fetch_table_rows is not None
            else await _read_table_rows(
                db,
                project_id=int(project_id),
                datasource_id=item["datasource_id"],
                table_name=item["table_name"],
                limit=limit,
            )
        )
        rows_by_table[key] = [dict(row or {}) for row in fetched][:limit]

    primary = spec["primary"]
    primary_keys = list(primary["key_fields"])
    primary_rows = rows_by_table[str(primary["table_name"])]
    if not primary_rows:
        raise SqlDatasetError(
            f"主表 {primary['table_name']} 没有可读取的行（源里没有数据，或还没有物化）"
        )

    def _key(row: Mapping[str, Any], fields: Sequence[str]) -> tuple[str, ...]:
        return tuple(str(row.get(field) if row.get(field) is not None else "").strip() for field in fields)

    unmatched = 0
    merged_rows: list[dict[str, Any]] = []
    for extension in spec["extensions"]:
        extension_rows = rows_by_table[str(extension["table_name"])]
        index: dict[tuple[str, ...], dict[str, Any]] = {}
        duplicates = 0
        for row in extension_rows:
            key = _key(row, list(extension["key_fields"]))
            if key in index:
                duplicates += 1
                continue
            index[key] = row
        if duplicates:
            raise SqlDatasetError(
                f"扩展表 {extension['table_name']} 在本地键 {extension['key_fields']} 上有 {duplicates} 个重复键；"
                "跨源合一会产生一对多歧义，请先在来源侧确认键唯一（或改用 SQL 数据集自行表达聚合）"
            )
        # 主表行的键位置与扩展表键位置一一对应（build_merge_spec 已校验个数一致）
        for primary_row in primary_rows:
            match = index.get(_key(primary_row, primary_keys))
            merged = dict(primary_row)
            for column, value in (match or {}).items():
                merged[f"{extension['alias']}_{column}"] = value
            if match is None:
                unmatched += 1
            merged_rows.append(merged)

    host = await _dataset_host(db, project_id=int(project_id))
    table_name = dataset_table_name(name)
    dataset_meta = {
        "source_object_kind": DATASET_SOURCE_KIND,
        "dataset": {
            "merge": {
                "route": "cross_source",
                "tables": [
                    {
                        "datasource_id": item["datasource_id"],
                        "table_name": item["table_name"],
                        "key_fields": list(item["key_fields"]),
                        "alias": item["alias"],
                    }
                    for item in tables
                ],
            },
            "key_fields": primary_keys,
            "row_limit": limit,
            "name": str(name).strip(),
        },
    }
    persisted = await _persist_dataset_rows(
        db,
        project_id=int(project_id),
        host=host,
        table_name=table_name,
        name=name,
        rows=merged_rows,
        key_fields=list(key_fields or primary_keys),
        dataset_meta=dataset_meta,
        content_source=json.dumps(dataset_meta["dataset"], ensure_ascii=False, sort_keys=True),
        actor_id=actor_id,
    )
    return {
        **persisted,
        "route": "cross_source",
        "unmatched_primary_rows": unmatched,
        "sources": [
            {"datasource_id": item["datasource_id"], "table_name": item["table_name"]}
            for item in tables
        ],
    }


__all__ = [
    "DATASET_HOST_CONFIG_KEY",
    "DATASET_SOURCE_KIND",
    "DEFAULT_ROW_LIMIT",
    "DOCUMENT_DATASET_SOURCE_KIND",
    "MAX_ROW_LIMIT",
    "SqlDatasetError",
    "build_json_expand_dataset_sql",
    "build_merge_dataset_sql",
    "build_merge_spec_from_identity_rule",
    "dataset_table_name",
    "delete_dataset",
    "json_safe_row",
    "materialize_cross_source_merge",
    "normalize_dataset_sql",
    "upsert_document_dataset",
    "upsert_sql_dataset",
]
