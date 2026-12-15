"""Query Engine API - 对外暴露的查询接口"""
from typing import Optional

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.api_platform import APIClient, APIKey
from app.schemas.api_platform import (
    QuerySQLRequest, QuerySQLResponse, QueryMeta,
    QueryOntologyRequest, QueryOntologyResponse, EntityNode,
    QueryVectorRequest, QueryVectorResponse,
    EntityListResponse, EntitySchema, EntityColumn,
    PaginationMeta)
from app.middleware.api_platform import (
    verify_api_key, TenantContext, check_quota, increment_usage,
    require_scope, get_current_tenant,
)
from app.services.query_engine import get_query_engine
from app.log_config import get_logger

router = APIRouter(prefix="/query", tags=["Query Engine"])
logger = get_logger(__name__)


# ============ SQL 查询 ============

@router.post("/sql", response_model=QuerySQLResponse)
async def query_sql(
    request: QuerySQLRequest,
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope("query:sql")),
    db: AsyncSession = Depends(get_db),
):
    """执行 SQL 查询（结构化数据）"""
    client, api_key = client_and_key

    # 配额检查
    within_quota = await check_quota(db, client, "query")
    if not within_quota:
        raise BadRequestException(f"Monthly query quota exceeded ({client.query_quota_monthly}). "
                   f"Contact support to update your plan."
        )

    engine = get_query_engine()
    try:
        result, next_cursor = await engine.execute_sql(
            sql=request.sql,
            params=request.params,
            page_size=request.page_size,
            cursor=request.cursor,
            timeout_seconds=request.timeout_seconds,
        )

        # 增加用量
        await increment_usage(db, client, "query")

        return QuerySQLResponse(
            data=result.data,
            meta=QueryMeta(
                columns=result.columns,
                types=result.types,
                row_count=result.row_count,
                execution_ms=result.execution_ms,
            ),
            pagination=PaginationMeta(
                next_cursor=next_cursor,
                has_more=next_cursor is not None,
            ),
        )

    except ValueError as e:
        logger.warning(f"SQL validation failed: {e}")
        raise BadRequestException(str(e))
    except Exception as e:
        logger.error(f"SQL query failed: {e}")
        raise BadRequestException(f"Query execution failed: {str(e)}")


# ============ 本体查询 ============

@router.post("/ontology", response_model=QueryOntologyResponse)
async def query_ontology(
    request: QueryOntologyRequest,
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope("query:ontology")),
    db: AsyncSession = Depends(get_db),
):
    """执行本体语义查询"""
    client, api_key = client_and_key

    within_quota = await check_quota(db, client, "query")
    if not within_quota:
        raise BadRequestException("Monthly query quota exceeded.")

    engine = get_query_engine()
    try:
        result, next_cursor = await engine.query_ontology(
            entity_type=request.entity_type,
            filters=request.filters,
            include_relations=request.include_relations,
            depth=request.depth,
            page_size=request.page_size,
            cursor=request.cursor,
        )

        await increment_usage(db, client, "query")

        # 转换为 EntityNode
        entities = []
        for row in result.data:
            entity = EntityNode(
                id=str(row.get("id", "")),
                type=request.entity_type,
                properties={k: v for k, v in row.items() if k != "id"},
                relations={},
            )
            entities.append(entity)

        return QueryOntologyResponse(
            entities=entities,
            meta=QueryMeta(
                columns=result.columns,
                types=result.types,
                row_count=result.row_count,
                execution_ms=result.execution_ms,
            ),
            pagination=PaginationMeta(
                next_cursor=next_cursor,
                has_more=next_cursor is not None,
            ),
        )

    except ValueError as e:
        raise BadRequestException(str(e))
    except Exception as e:
        logger.error(f"Ontology query failed: {e}")
        raise BadRequestException(str(e))


# ============ 向量检索 ============

@router.post("/vector", response_model=QueryVectorResponse)
async def query_vector(
    request: QueryVectorRequest,
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope("query:vector")),
    db: AsyncSession = Depends(get_db),
):
    """执行向量语义搜索"""
    client, api_key = client_and_key

    within_quota = await check_quota(db, client, "query")
    if not within_quota:
        raise BadRequestException("Monthly query quota exceeded.")

    engine = get_query_engine()
    try:
        result = await engine.query_vector(
            collection=request.collection,
            query_text=request.query_text,
            top_k=request.top_k,
            filter=request.filter,
        )

        await increment_usage(db, client, "query")

        return QueryVectorResponse(
            results=result.data,
            meta=QueryMeta(
                columns=result.columns,
                types=result.types,
                row_count=result.row_count,
                execution_ms=result.execution_ms,
            ),
        )

    except Exception as e:
        logger.error(f"Vector query failed: {e}")
        raise BadRequestException(str(e))


# ============ 可用实体列表 ============

@router.get("/entities", response_model=EntityListResponse)
async def list_entities(
    client_and_key: tuple[APIClient, APIKey] = Depends(require_scope("query:sql", "query:ontology")),
    db: AsyncSession = Depends(get_db),
):
    """列出当前 tenant 可查询的实体（表）"""
    tenant = get_current_tenant()
    if not tenant:
        raise BadRequestException("Tenant context not set")

    engine = get_query_engine()
    try:
        entities = await engine.list_entities(tenant.schema_name)

        entity_schemas = [
            EntitySchema(
                name=e["name"],
                display_name=e["name"].replace("_", " ").title(),
                columns=[
                    EntityColumn(
                        name=c["name"],
                        type=c.get("type", "TEXT"),
                        nullable=c.get("nullable", True),
                    )
                    for c in e.get("columns", [])
                ],
            )
            for e in entities
        ]

        return EntityListResponse(entities=entity_schemas, total=len(entity_schemas))

    except Exception as e:
        logger.error(f"List entities failed: {e}")
        raise BadRequestException(str(e))
