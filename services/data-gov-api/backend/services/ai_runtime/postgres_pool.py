"""为官方 LangGraph 状态后端提供可恢复的连接池，不缓存单条长连接。"""
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


def create_runtime_pool(database_url: str) -> AsyncConnectionPool:
    # 每次借出前探活；数据库重启后的旧连接由池淘汰并重连。
    # 不重放图或工具调用，避免写入动作被隐式重复执行。
    return AsyncConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=4,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        check=AsyncConnectionPool.check_connection,
        timeout=15,
    )
