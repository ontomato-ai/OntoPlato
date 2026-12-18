"""向量嵌入器 - 使用系统设置中的向量模型配置"""
import asyncio
from typing import List, Optional, Dict, Any
from abc import ABC, abstractmethod
from app.log_config import get_logger
from app.config import settings
from utils.llm.manager import llm_manager

logger = get_logger(__name__)


class EmbeddingUnavailableError(RuntimeError):
    """Raised when no real embedding provider can generate vectors."""


class Embedder(ABC):
    """嵌入器基类"""

    @abstractmethod
    async def embed(self, texts: List[str]) -> List[List[float]]:
        """生成文本嵌入向量"""
        pass

    @abstractmethod
    async def embed_batch(
        self,
        texts: List[str],
        batch_size: int = 32
    ) -> List[List[float]]:
        """批量生成嵌入向量"""
        pass

    @abstractmethod
    def get_dimensions(self) -> int:
        """获取向量维度"""
        pass


class RemoteConfiguredEmbedder(Embedder):
    """远端向量嵌入器。

    远端模型只从系统设置的「向量嵌入模型」读取，不按厂商分支选择。
    """

    def __init__(
        self,
        provider: str = "auto",
        model: Optional[str] = None,
        dimensions: int = 1536,
        allow_placeholder: bool = False,
    ):
        """
        Args:
            provider: 保留兼容参数；远端调用统一使用系统设置的 embedding 场景
            model: 本地模型名或维度提示
            dimensions: 向量维度
        """
        self.provider = provider
        self.model = model
        self.dimensions = dimensions
        self._local_model = None
        self.allow_placeholder = allow_placeholder

    async def embed(self, texts: List[str]) -> List[List[float]]:
        """生成文本嵌入向量"""
        if not texts:
            return []

        from services.platform_model_runtime import (
            PlatformModelError,
            embed_texts_for_domain,
            is_platform_model_mode,
            resolve_verified_domain_id,
        )

        if is_platform_model_mode():
            try:
                domain_id = await resolve_verified_domain_id()
                embeddings = await embed_texts_for_domain(domain_id, texts)
                if embeddings and embeddings[0]:
                    self.dimensions = len(embeddings[0])
                return embeddings
            except PlatformModelError as exc:
                raise EmbeddingUnavailableError(str(exc)) from exc

        failures: List[str] = []

        try:
            embeddings = await llm_manager.embed(texts, "embedding")
            if embeddings:
                if embeddings[0]:
                    self.dimensions = len(embeddings[0])
                return embeddings
        except Exception as e:
            logger.warning(f"Configured embedding model failed: {e}")
            failures.append(str(e))

        # 回退到本地模型
        if self._local_model is None:
            await self._init_local_model()

        if self._local_model:
            return await self._local_embed(texts)

        if self.allow_placeholder:
            logger.warning("All embedding providers failed, using placeholder")
            return self._placeholder_embeddings(len(texts))

        if not failures:
            failures.append("sentence-transformers not installed or local model unavailable")
        elif not any("sentence-transformers" in item for item in failures):
            failures.append("sentence-transformers not installed or local model unavailable")
        raise EmbeddingUnavailableError("; ".join(failures))

    async def embed_batch(
        self,
        texts: List[str],
        batch_size: int = 32
    ) -> List[List[float]]:
        """批量生成嵌入向量（批内并发 + 单批重试）。

        2026-10-28：原实现逐批串行，98k 片要数千次远端调用；并发后按
        `EMBEDDING_CONCURRENCY`（默认 4）并行，返回顺序与输入一致。
        """
        effective_batch_size = max(1, min(int(batch_size or 32), 32))
        batches = [
            texts[index:index + effective_batch_size]
            for index in range(0, len(texts), effective_batch_size)
        ]
        if not batches:
            return []
        concurrency = max(1, int(getattr(settings, "EMBEDDING_CONCURRENCY", 4) or 1))
        semaphore = asyncio.Semaphore(concurrency)

        async def _embed_one(batch: List[str]) -> List[List[float]]:
            async with semaphore:
                last_error: Optional[Exception] = None
                for attempt in range(2):
                    try:
                        return await self.embed(batch)
                    except Exception as exc:  # noqa: BLE001 - 单批失败重试一次再上抛
                        last_error = exc
                        if attempt == 0:
                            await asyncio.sleep(0.5)
                raise last_error or RuntimeError("embedding batch failed")

        results = await asyncio.gather(*(_embed_one(batch) for batch in batches))
        flattened: List[List[float]] = []
        for batch_result in results:
            flattened.extend(batch_result)
        return flattened

    def get_dimensions(self) -> int:
        """获取向量维度"""
        return self.dimensions

    async def _init_local_model(self):
        """初始化本地模型"""
        try:
            from sentence_transformers import SentenceTransformer
            import torch

            device = "cuda" if torch.cuda.is_available() else "cpu"
            model_name = self.model or "all-MiniLM-L6-v2"

            self._local_model = SentenceTransformer(model_name, device=device)
            self.dimensions = self._local_model.get_sentence_embedding_dimension()
            logger.info(f"Local embedder initialized: {model_name}, dimensions={self.dimensions}")
        except ImportError:
            logger.warning("sentence-transformers not installed")
        except Exception as e:
            logger.error(f"Failed to initialize local embedder: {e}")

    async def _local_embed(self, texts: List[str]) -> List[List[float]]:
        """本地嵌入"""
        if not self._local_model:
            if self.allow_placeholder:
                return self._placeholder_embeddings(len(texts))
            raise EmbeddingUnavailableError("local embedding model unavailable")

        import asyncio
        import numpy as np

        try:
            # 在线程中执行以避免阻塞
            def _encode():
                return self._local_model.encode(
                    texts,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                    normalize_embeddings=True
                )

            embeddings = await asyncio.to_thread(_encode)
            return embeddings.tolist()
        except Exception as e:
            logger.error(f"Local embedding failed: {e}")
            if self.allow_placeholder:
                return self._placeholder_embeddings(len(texts))
            raise EmbeddingUnavailableError(str(e)) from e

    def _placeholder_embeddings(self, count: int) -> List[List[float]]:
        """生成占位符嵌入（用于测试）"""
        import random
        return [
            [random.random() * 2 - 1 for _ in range(self.dimensions)]
            for _ in range(count)
        ]


class LocalEmbedder(Embedder):
    """本地嵌入器（使用 Sentence Transformers）"""

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
        device: Optional[str] = None,
        allow_placeholder: bool = False,
    ):
        self.model_name = model_name
        self._model = None
        self._dimensions = 384
        self.allow_placeholder = allow_placeholder

        if device is None:
            try:
                import torch
                self.device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                self.device = "cpu"

    async def initialize(self):
        """初始化模型"""
        if self._model is not None:
            return

        try:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.model_name, device=self.device)
            self._dimensions = self._model.get_sentence_embedding_dimension()
            logger.info(f"Local embedder initialized: {self.model_name}, dimensions={self._dimensions}")
        except ImportError:
            logger.warning("sentence-transformers not installed")
        except Exception as e:
            logger.error(f"Failed to initialize local embedder: {e}")

    async def embed(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []

        if self._model is None:
            await self.initialize()

        if not self._model:
            if self.allow_placeholder:
                return self._placeholder_embeddings(len(texts))
            raise EmbeddingUnavailableError("sentence-transformers not installed or local model unavailable")

        import asyncio

        def _encode():
            return self._model.encode(
                texts,
                convert_to_numpy=True,
                show_progress_bar=False,
                normalize_embeddings=True
            )

        try:
            embeddings = await asyncio.to_thread(_encode)
            return embeddings.tolist()
        except Exception as e:
            logger.error(f"Local embedding failed: {e}")
            if self.allow_placeholder:
                return self._placeholder_embeddings(len(texts))
            raise EmbeddingUnavailableError(str(e)) from e

    async def embed_batch(self, texts: List[str], batch_size: int = 32) -> List[List[float]]:
        return await self.embed(texts)

    def get_dimensions(self) -> int:
        return self._dimensions

    def _placeholder_embeddings(self, count: int) -> List[List[float]]:
        import random
        return [
            [random.random() * 2 - 1 for _ in range(self._dimensions)]
            for _ in range(count)
        ]


def create_embedder(
    provider: str = "auto",
    model: Optional[str] = None,
    **kwargs
) -> Embedder:
    """创建嵌入器实例

    Args:
        provider: local 表示本地模型；其他值统一使用系统设置中的 embedding 配置
        model: Model name
        **kwargs: Additional arguments

    Returns:
        Embedder instance
    """
    provider = provider.lower()

    if provider == "local":
        return LocalEmbedder(model_name=model or "all-MiniLM-L6-v2", **kwargs)
    return RemoteConfiguredEmbedder(provider=provider, model=model, **kwargs)


# 全局默认实例
default_embedder = create_embedder()


# 全局实例（兼容旧代码）
embedder = default_embedder
