"""记忆服务模块"""
from services.memory.embedder import Embedder, embedder, create_embedder, default_embedder
from services.memory.persistent_store import (
    PersistentMemoryStore,
    memory_store as persistent_memory_store,
    MemoryQuery,
)
from services.memory.multi_dimension_retriever import (
    MultiDimensionMemoryRetriever,
    MemoryDimension,
    MemoryType,
    MemoryEntry,
    MemorySearchResult,
)

__all__ = [
    # 嵌入器
    "Embedder",
    "embedder",
    "create_embedder",
    "default_embedder",
    # 持久化存储
    "PersistentMemoryStore",
    "persistent_memory_store",
    "MemoryQuery",
    # 多维度检索
    "MultiDimensionMemoryRetriever",
    "MemoryDimension",
    "MemoryType",
    "MemoryEntry",
    "MemorySearchResult",
]
