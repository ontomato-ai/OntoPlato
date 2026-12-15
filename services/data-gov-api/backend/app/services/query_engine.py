"""Query Engine 服务 - 执行结构化查询和本体查询"""
import json
import re
import time
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import text
from sqlalchemy.pool import NullPool

from app.log_config import get_logger
from app.middleware.api_platform import get_current_tenant, TenantContext

logger = get_logger(__name__)


# ============ SQL 安全限制 ============

ALLOWED_KEYWORDS = {
    "SELECT", "FROM", "WHERE", "AND", "OR", "NOT", "IN", "LIKE", "BETWEEN",
    "ORDER", "BY", "ASC", "DESC", "LIMIT", "OFFSET", "GROUP", "HAVING",
    "COUNT", "SUM", "AVG", "MIN", "MAX", "DISTINCT", "AS", "ON", "JOIN",
    "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "NULL", "IS", "TRUE", "FALSE",
    "CAST", "COALESCE", "CASE", "WHEN", "THEN", "ELSE", "END",
    "EXISTS", "ANY", "ALL", "UNION", "INTERSECT", "EXCEPT",
    # 聚合与表达式
    "ROUND", "FLOOR", "CEIL", "ABS", "LENGTH", "UPPER", "LOWER", "TRIM",
    "SUBSTRING", "CONCAT", "NOW", "CURRENT_DATE", "DATE",
}

DANGEROUS_PATTERNS = [
    r"\bDROP\b", r"\bDELETE\b", r"\bTRUNCATE\b", r"\bALTER\b", r"\bCREATE\b",
    r"\bINSERT\b", r"\bUPDATE\b", r"\bGRANT\b", r"\bREVOKE\b", r"\bEXEC\b",
    r"\bEXECUTE\b", r"\bINTO\s+OUTFILE\b", r"\bLOAD_FILE\b",
    r"\bINFORMATION_SCHEMA\b", r"\bPG_CATALOG\b", r"\bSYSTEM\b",
]

FORBIDDEN_TABLES = {"api_keys", "api_clients", "api_usage_logs", "api_audit_logs"}


@dataclass
class QueryResult:
    """查询结果"""
    data: List[Dict[str, Any]]
    columns: List[str]
    types: List[str]
    row_count: int
    execution_ms: int


@dataclass
class PaginationCursor:
    """游标分页信息"""
    offset: int
    sort_field: str
    sort_value: Any
    encoded: str


class QueryEngine:
    """Query Engine - 执行租户数据查询

    两种查询模式：
    1. 结构化查询（SQL）- 直接查询清洗后数据表
    2. 本体查询（Ontology）- 基于本体模型做语义化查询
    """

    def __init__(
        self,
        base_dsn: str,
        *,
        sensitive_columns: Optional[Dict[str, str]] = None,
    ):
        if not str(base_dsn or "").lower().startswith(
            ("postgresql://", "postgresql+asyncpg://")
        ):
            raise ValueError("Query engine requires PostgreSQL")
        self._base_dsn = base_dsn
        # 本体属性上的敏感标签（列名 → 标签）。由调用方从
        # `ontology_attributes.sensitivity_label` 聚合后注入；引擎本身不知道本体结构，
        # 只负责"这些列要脱敏"。这样"敏感"以字段级标签为准，而不是靠列名猜。
        self._sensitive_columns: Dict[str, str] = {
            str(name or "").strip().lower(): str(label or "").strip().lower()
            for name, label in (sensitive_columns or {}).items()
            if str(name or "").strip()
        }

    def _create_tenant_engine(self, schema_name: str):
        """创建绑定到特定 schema 的引擎"""
        separator = "&" if "?" in self._base_dsn else "?"
        dsn = f"{self._base_dsn}{separator}options=-csearch_path%3D{schema_name},public"
        return create_async_engine(dsn, poolclass=NullPool, echo=False)

    async def execute_sql(
        self,
        sql: str,
        params: Optional[Dict[str, Any]] = None,
        page_size: int = 100,
        cursor: Optional[str] = None,
        timeout_seconds: int = 30,
    ) -> Tuple[QueryResult, Optional[str]]:
        """执行 SQL 查询（结构化数据）"""
        tenant = get_current_tenant()
        if not tenant:
            raise ValueError("Tenant context not set")

        start_time = time.time()

        # 安全检查
        self._validate_sql(sql)

        engine = self._create_tenant_engine(tenant.schema_name)
        db_maker = async_sessionmaker(engine, expire_on_commit=False)
        db = db_maker()

        try:
            # 计算 offset
            offset = 0
            if cursor:
                offset = self._decode_cursor(cursor)
            else:
                # 解析 LIMIT/OFFSET
                sql, offset = self._ensure_limit(sql, page_size)

            # 执行计数查询
            count_sql = self._build_count_sql(sql)
            count_result = await db.execute(text(count_sql), params or {})
            total_count = count_result.scalar() or 0

            # 执行数据查询
            sql = self._add_offset(sql, offset)
            result = await db.execute(text(sql), params or {})
            rows = result.fetchall()
            columns = list(result.keys())

            # 序列化结果
            data = [dict(zip(columns, row)) for row in rows]

            # 脱敏处理
            data = self._mask_sensitive_fields(data, columns)

            execution_ms = int((time.time() - start_time) * 1000)

            # 生成下一页游标
            next_cursor = None
            if total_count > offset + len(data):
                next_cursor = self._encode_cursor(offset + page_size)

            query_meta = QueryResult(
                data=data,
                columns=columns,
                types=self._infer_types(data, columns),
                row_count=len(data),
                execution_ms=execution_ms,
            )

            return query_meta, next_cursor

        finally:
            await db.close()
            await engine.dispose()

    async def query_ontology(
        self,
        entity_type: str,
        filters: Optional[Dict[str, Any]] = None,
        include_relations: Optional[List[str]] = None,
        depth: int = 1,
        page_size: int = 50,
        cursor: Optional[str] = None,
    ) -> Tuple[QueryResult, Optional[str]]:
        """执行本体语义查询

        将本体查询转换为底层 SQL：
        1. 根据 entity_type 找到对应的数据表
        2. 将 filters 转换为 WHERE 条件
        3. 将 include_relations 转换为 JOIN
        4. 根据 depth 决定递归深度
        """
        tenant = get_current_tenant()
        if not tenant:
            raise ValueError("Tenant context not set")

        start_time = time.time()

        # 构建查询
        table_name = self._ontology_to_table(entity_type)

        # 构建 WHERE 条件
        where_parts = []
        params = {}
        if filters:
            for key, value in filters.items():
                if isinstance(value, dict):
                    for op, val in value.items():
                        col = key.split(".")[-1]
                        param_name = f"p_{len(params)}"
                        if op == "eq":
                            where_parts.append(f"{col} = :{param_name}")
                            params[param_name] = val
                        elif op == "gt":
                            where_parts.append(f"{col} > :{param_name}")
                            params[param_name] = val
                        elif op == "gte":
                            where_parts.append(f"{col} >= :{param_name}")
                            params[param_name] = val
                        elif op == "lt":
                            where_parts.append(f"{col} < :{param_name}")
                            params[param_name] = val
                        elif op == "lte":
                            where_parts.append(f"{col} <= :{param_name}")
                            params[param_name] = val
                        elif op == "contains":
                            where_parts.append(f"{col} LIKE :{param_name}")
                            params[param_name] = f"%{val}%"
                        elif op == "in":
                            where_parts.append(f"{col} IN :{param_name}")
                            params[param_name] = tuple(val)
                else:
                    param_name = f"p_{len(params)}"
                    where_parts.append(f"{key} = :{param_name}")
                    params[param_name] = value

        where_clause = "WHERE " + " AND ".join(where_parts) if where_parts else ""

        # 分页
        offset = self._decode_cursor(cursor) if cursor else 0

        engine = self._create_tenant_engine(tenant.schema_name)
        db_maker = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # 计数
            count_sql = f"SELECT COUNT(*) FROM {table_name} {where_clause}"
            async with db_maker() as db:
                count_result = await db.execute(text(count_sql), params)
                total_count = count_result.scalar() or 0

            # 主查询
            data_sql = f"""
                SELECT * FROM {table_name}
                {where_clause}
                LIMIT :limit OFFSET :offset
            """
            params["limit"] = page_size
            params["offset"] = offset

            async with db_maker() as db:
                result = await db.execute(text(data_sql), params)
                rows = result.fetchall()
                columns = list(result.keys())
        finally:
            await engine.dispose()

        data = [dict(zip(columns, row)) for row in rows]
        data = self._mask_sensitive_fields(data, columns)

        execution_ms = int((time.time() - start_time) * 1000)

        next_cursor = None
        if total_count > offset + len(data):
            next_cursor = self._encode_cursor(offset + page_size)

        return QueryResult(
            data=data,
            columns=columns,
            types=self._infer_types(data, columns),
            row_count=len(data),
            execution_ms=execution_ms,
        ), next_cursor

    async def query_vector(
        self,
        collection: str,
        query_text: str,
        top_k: int = 10,
        filter: Optional[Dict[str, Any]] = None,
    ) -> QueryResult:
        """向量语义搜索。

        使用统一的治理记忆事实源：PersistentMemoryStore + memories 表。
        """
        start_time = time.time()

        try:
            from services.memory.embedder import RemoteConfiguredEmbedder
            from services.memory.persistent_store import MemoryDimension, MemoryQuery, PersistentMemoryStore

            query_vector = await RemoteConfiguredEmbedder().embed_texts([query_text])
            if not query_vector:
                return QueryResult(
                    data=[],
                    columns=["id", "content", "score"],
                    types=["string", "string", "float"],
                    row_count=0,
                    execution_ms=int((time.time() - start_time) * 1000),
                )

            dimension = None
            if collection in {item.value for item in MemoryDimension}:
                dimension = MemoryDimension(collection)
            project_id = None
            user_id = None
            tags = None
            if isinstance(filter, dict):
                project_id = filter.get("project_id")
                user_id = filter.get("user_id")
                tags = filter.get("tags") if isinstance(filter.get("tags"), list) else None

            results, _total = await PersistentMemoryStore().retrieve(
                MemoryQuery(
                    dimension=dimension,
                    project_id=project_id,
                    user_id=user_id,
                    query_text=query_text,
                    keywords=[query_text] if query_text else None,
                    tags=tags,
                    limit=top_k,
                ),
                embeddings=query_vector[0],
            )

            data = [
                {
                    "id": r.get("memory_id", ""),
                    "content": r.get("content", ""),
                    "score": r.get("hybrid_score", 0.0),
                    "metadata": r.get("metadata", {}),
                }
                for r in results
            ]

            return QueryResult(
                data=data,
                columns=["id", "content", "score", "metadata"],
                types=["string", "string", "float", "object"],
                row_count=len(data),
                execution_ms=int((time.time() - start_time) * 1000),
            )

        except Exception as exc:
            logger.warning("Governed vector retrieval unavailable: %s", exc)
            return QueryResult(
                data=[],
                columns=["id", "content", "score"],
                types=["string", "string", "float"],
                row_count=0,
                execution_ms=int((time.time() - start_time) * 1000),
            )

    async def list_entities(self, schema_name: str) -> List[Dict[str, Any]]:
        """列出可查询的实体（表）"""
        engine = self._create_tenant_engine(schema_name)
        db_maker = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with db_maker() as db:
                result = await db.execute(text("""
                    SELECT table_name, column_name, data_type, is_nullable
                    FROM information_schema.columns
                    WHERE table_schema = :schema
                    ORDER BY table_name, ordinal_position
                """), {"schema": schema_name})
                rows = result.fetchall()

                entities = {}
                for row in rows:
                    table_name, col_name, data_type, nullable = row
                    if table_name not in entities:
                        entities[table_name] = {"name": table_name, "columns": []}
                    entities[table_name]["columns"].append({
                        "name": col_name,
                        "type": data_type,
                        "nullable": nullable == "YES",
                    })
                return list(entities.values())
        finally:
            await engine.dispose()

    # ============ 内部工具方法 ============

    def _validate_sql(self, sql: str) -> None:
        """SQL 安全验证"""
        sql_upper = sql.upper()

        # 检查危险关键字
        for pattern in DANGEROUS_PATTERNS:
            if re.search(pattern, sql, re.IGNORECASE):
                raise ValueError(f"SQL contains forbidden keyword: {pattern}")

        # 检查禁止访问的系统表
        for table in FORBIDDEN_TABLES:
            if re.search(rf"\b{table}\b", sql_upper):
                raise ValueError(f"Access to system table '{table}' is forbidden")

        # 检查多语句
        statements = [s.strip() for s in sql.split(";") if s.strip()]
        if len(statements) > 1:
            raise ValueError("Multiple SQL statements are not allowed")

    def _ensure_limit(self, sql: str, page_size: int) -> tuple[str, int]:
        """确保 SQL 有 LIMIT，返回 (sql, offset)"""
        if "LIMIT" in sql.upper():
            return sql, 0
        return f"{sql} LIMIT {page_size}", 0

    def _add_offset(self, sql: str, offset: int) -> str:
        """添加 OFFSET"""
        if offset <= 0:
            return sql
        if "OFFSET" in sql.upper():
            return sql  # 已有 OFFSET，保持原样
        if "LIMIT" in sql.upper():
            # LIMIT 在前，追加 OFFSET
            import re
            return re.sub(r"(LIMIT\s+\d+)", r"\1 OFFSET " + str(offset), sql, flags=re.IGNORECASE)
        else:
            return f"{sql} OFFSET {offset}"

    def _build_count_sql(self, sql: str) -> str:
        """构建 COUNT 查询"""
        # 移除 ORDER BY 和 LIMIT/OFFSET
        import re
        clean = re.sub(r"ORDER\s+BY.*", "", sql, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r"LIMIT.*", "", clean, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r"OFFSET.*", "", clean, flags=re.IGNORECASE | re.DOTALL)

        # 包裹为子查询
        return f"SELECT COUNT(*) FROM ({clean}) AS _count_query"

    def _ontology_to_table(self, entity_type: str) -> str:
        """将本体实体类型映射到数据表名"""
        # 命名转换：PascalCase -> snake_case
        import re
        table = re.sub(r"(?<!^)(?=[A-Z])", "_", entity_type).lower()
        return table

    def _mask_sensitive_fields(
        self, data: List[Dict[str, Any]], columns: List[str]
    ) -> List[Dict[str, Any]]:
        """对敏感字段进行脱敏。

        两级判据，本体标签优先：

        1. **本体敏感标签**（``self._sensitive_columns``）：列名命中即按标签脱敏
           （``pii`` 保留首尾各 2 位，``sensitive``/``confidential`` 全掩码）；
        2. **列名模式兜底**：没有本体标签时按原来的列名子串规则处理，保证存量行为不变。
        """
        sensitive_patterns = {
            "phone": "****",
            "mobile": "****",
            "email": "***@***.***",
            "id_card": "*************",
            "password": "********",
            "secret": "********",
            "token": "********",
            "api_key": "********",
            "credit_card": "****",
        }

        masked = []
        for row in data:
            new_row = {}
            for col, val in row.items():
                col_lower = col.lower()
                # ① 本体标签优先
                label = self._sensitive_columns.get(col_lower)
                if label and val is not None:
                    if label == "pii" and isinstance(val, str) and len(val) > 4:
                        new_row[col] = val[:2] + "****" + val[-2:]
                    else:
                        new_row[col] = "********"
                    continue
                # ② 列名模式兜底
                is_sensitive = any(
                    pattern in col_lower for pattern in sensitive_patterns
                )
                if is_sensitive and val is not None:
                    for pattern, mask in sensitive_patterns.items():
                        if pattern in col_lower:
                            if isinstance(val, str) and len(val) > 4:
                                new_row[col] = val[:2] + mask + val[-2:]
                            else:
                                new_row[col] = mask
                            break
                    else:
                        new_row[col] = "********"
                else:
                    new_row[col] = val
            masked.append(new_row)
        return masked

    def _infer_types(
        self, data: List[Dict[str, Any]], columns: List[str]
    ) -> List[str]:
        """推断列类型"""
        if not data:
            return ["unknown"] * len(columns)
        first_row = data[0]
        return [self._infer_type(first_row.get(col)) for col in columns]

    def _infer_type(self, value: Any) -> str:
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, int):
            return "integer"
        if isinstance(value, float):
            return "float"
        if isinstance(value, (list, dict)):
            return "object"
        return "string"

    def _encode_cursor(self, offset: int) -> str:
        """编码游标"""
        import base64
        return base64.urlsafe_b64encode(str(offset).encode()).decode()

    def _decode_cursor(self, cursor: str) -> int:
        """解码游标"""
        try:
            import base64
            decoded = base64.urlsafe_b64decode(cursor.encode()).decode()
            return int(decoded)
        except Exception:
            return 0


# 全局实例（延迟初始化）
_query_engine: Optional[QueryEngine] = None


def get_query_engine() -> QueryEngine:
    global _query_engine
    if _query_engine is None:
        from app.config import settings
        _query_engine = QueryEngine(settings.DATABASE_URL)
    return _query_engine
