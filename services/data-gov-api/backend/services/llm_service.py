"""LLM 场景路由服务 - 根据场景选择合适的 LLM 配置和客户端"""
from typing import Optional, Dict, List, Any
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from app.log_config import get_logger

logger = get_logger(__name__)


SCENE_TIMEOUT_SECONDS = {
    "default": 300,
    "lightweight": 60,
    "embedding": 30,
}


class LLMConfigSceneConflictError(ValueError):
    """Raised when a managed model scene already has a persisted slot."""

    def __init__(self, scene: str) -> None:
        self.scene = scene
        super().__init__(f"LLM config scene already exists: {scene}")


class LLMProviderInUseError(ValueError):
    """连接仍被模型档案引用，不能删除。"""

    def __init__(self, provider_id: int) -> None:
        self.provider_id = provider_id
        super().__init__(f"LLM provider still referenced by model configs: {provider_id}")


class LLMProviderDuplicateError(ValueError):
    """同一端点 + 同一密钥的连接已存在（唯一索引 `uq_llm_providers_credential`）。

    判等用的是**解密后密钥的 sha256 指纹**，不是密文：Fernet 加密带随机 IV，
    同一密钥每次加密的密文都不同，按密文判等会让同一个端点裂成多条连接
    （2026-10-08 真机把一个端点裂成了 3 条，见 `20261008_llm_provider_merge`）。
    """

    def __init__(self, provider_name: Optional[str] = None) -> None:
        self.provider_name = provider_name
        if provider_name:
            message = f"这个端点和密钥已经有一条连接了：{provider_name}"
        else:
            message = "这个端点和密钥已经有一条连接了"
        super().__init__(message)


DEFAULT_RUNTIME_PARAMS: Dict[str, Dict[str, Any]] = {
    "default": {
        "max_tokens": 4000,
        "temperature": 0.7,
        "timeout": SCENE_TIMEOUT_SECONDS["default"],
        "recursion_limit": 6,
        "max_iterations": 5,
        "provider": "openai_compat",
        "model_name": "",
        "reasoning_enabled": False,
        "reasoning_effort": "none",
        "stream_usage": True,
        "parallel_tool_calls": True,
        "tool_choice_mode": "auto",
        "api_mode": "chat_completions",
        "max_retries": 3,
    },
    "lightweight": {
        "max_tokens": 1200,
        "temperature": 0.2,
        "timeout": SCENE_TIMEOUT_SECONDS["lightweight"],
        "recursion_limit": 1,
        "max_iterations": 1,
        "provider": "openai_compat",
        "model_name": "",
        "reasoning_enabled": False,
        "reasoning_effort": "none",
        "stream_usage": True,
        "parallel_tool_calls": False,
        "tool_choice_mode": "none",
        "api_mode": "chat_completions",
        "max_retries": 2,
    },
    "embedding": {
        "max_tokens": 100,
        "temperature": 0.0,
        "timeout": SCENE_TIMEOUT_SECONDS["embedding"],
        "recursion_limit": 1,
        "max_iterations": 1,
        "provider": "openai_compat",
        "model_name": "",
        "reasoning_enabled": False,
        "reasoning_effort": "none",
        "stream_usage": False,
        "parallel_tool_calls": False,
        "tool_choice_mode": "none",
        "api_mode": "embeddings",
        "max_retries": 1,
    },
}


class LLMScene(str, Enum):
    """LLM 使用场景枚举"""
    DEFAULT = "default"           # 默认场景
    LIGHTWEIGHT = "lightweight"   # 轻量调用
    EMBEDDING = "embedding"       # 向量嵌入


# 场景与模型能力映射
SCENE_CAPABILITIES = {
    LLMScene.DEFAULT: {"chat": True, "embedding": False, "reasoning": True},
    LLMScene.LIGHTWEIGHT: {"chat": True, "embedding": False, "reasoning": True},
    LLMScene.EMBEDDING: {"chat": False, "embedding": True, "reasoning": False},
}


@dataclass
class SceneInfo:
    """场景信息"""
    id: str
    name: str
    description: str
    capabilities: Dict[str, bool]


# 可用场景列表
AVAILABLE_SCENES = [
    SceneInfo(
        id=LLMScene.DEFAULT.value,
        name="通用大模型",
        description="系统通用推理模型，适用于本体建模、知识提取、数据映射和 AI 对话",
        capabilities=SCENE_CAPABILITIES[LLMScene.DEFAULT]
    ),
    SceneInfo(
        id=LLMScene.LIGHTWEIGHT.value,
        name="轻量模型",
        description="用于 LLM 结构化、标题生成、关系名生成等轻量调用；未配置时使用通用大模型",
        capabilities=SCENE_CAPABILITIES[LLMScene.LIGHTWEIGHT]
    ),
    SceneInfo(
        id=LLMScene.EMBEDDING.value,
        name="向量嵌入模型",
        description="用于 RAG 检索、记忆召回和语义匹配",
        capabilities=SCENE_CAPABILITIES[LLMScene.EMBEDDING]
    ),
]


def normalize_llm_config_scene(scene: Optional[str]) -> str:
    """将模型配置场景收敛到通用、轻量和向量三个全局槽位。"""
    normalized = (scene or "").strip().lower()
    if normalized in {LLMScene.LIGHTWEIGHT.value, LLMScene.EMBEDDING.value}:
        return normalized
    return LLMScene.DEFAULT.value


def resolve_llm_timeout_seconds(
    config: Optional[Dict[str, Any]],
    *,
    scene: Optional[str] = "default",
    policy: Optional[Mapping[str, Any]] = None,
) -> int:
    """解析单次模型请求的超时（秒）——**这是唯一口径**。

    覆盖链（2026-10-08 起，超时与模型档案解耦）：

    1. **模型档案上的显式覆盖** `config.timeout_seconds`（旧键 `timeout` 兼容）
       —— 只有确有必要（如某个特别慢的模型）才填；
    2. **AI 运行策略** `ai_runtime.timeout_policy.model_request_timeout_seconds`
       —— 平台级统一旋钮；未设置（None）时跳过；
    3. **场景默认** `SCENE_TIMEOUT_SECONDS`（通用 300 / 轻量 60 / 嵌入 30）。

    结果统一 clamp 到 30..3600 秒。
    """
    payload = config if isinstance(config, dict) else {}
    raw_timeout = payload.get("timeout_seconds")
    if raw_timeout in (None, ""):
        raw_timeout = payload.get("timeout")
    if raw_timeout not in (None, ""):
        try:
            candidate = int(float(raw_timeout))
        except (TypeError, ValueError, OverflowError):
            candidate = 0
        if candidate > 0:
            return max(30, min(candidate, 3600))
    policy_timeout = (
        policy.get("model_request_timeout_seconds")
        if isinstance(policy, Mapping)
        else None
    )
    if policy_timeout not in (None, ""):
        try:
            candidate = int(float(policy_timeout))
        except (TypeError, ValueError, OverflowError):
            candidate = 0
        if candidate > 0:
            return max(30, min(candidate, 3600))
    return SCENE_TIMEOUT_SECONDS[normalize_llm_config_scene(scene)]


def validate_managed_llm_config_scene(scene: str) -> str:
    """校验持久化的大模型配置场景。

    ontology/generate/ai_diagnosis 等只能作为业务调用元数据，不能写入
    系统设置的大模型配置 scene。
    """
    scene_id = (scene or "").strip()
    valid_scenes = {
        LLMScene.DEFAULT.value,
        LLMScene.LIGHTWEIGHT.value,
        LLMScene.EMBEDDING.value,
    }
    if scene_id not in valid_scenes:
        raise ValueError(f"Invalid LLM config scene: {scene_id}")
    return scene_id


def normalize_llm_base_url(base_url: Optional[str]) -> Optional[str]:
    """Normalize persisted model endpoint values."""
    if base_url is None:
        return None
    normalized = base_url.strip()
    return normalized or None


def build_llm_credential_fingerprint(base_url: Optional[str], api_key: Optional[str]) -> str:
    """连接凭据指纹：`sha256(base_url + "\\n" + 解密后的 api_key)` 的十六进制摘要。

    用途：`llm_providers.credential_fingerprint` + 唯一索引
    `uq_llm_providers_credential` —— "同一端点 + 同一密钥"只允许一条连接，
    防止重复连接再长出来。

    **为什么不能拿 `api_key_encrypted` 判等**：Fernet 加密带随机 IV，同一密钥
    每次加密得到的密文都不同，比密文必然把同一端点拆成多条（2026-10-08 真机踩过）。
    指纹输入是**解密后的明文密钥**，所以这里绝不能被用于反查明文（单向哈希，且
    摘要不落日志）。

    端点统一走 `normalize_llm_base_url`（去首尾空格），保证"服务层写入的指纹"与
    "迁移回填的指纹"对同一份数据得到同一个值；密钥缺失（内网免鉴权）按空串参与，
    即"同端点 + 都没有密钥"视为同一条连接。
    """
    import hashlib

    normalized_base_url = normalize_llm_base_url(base_url) or ""
    raw = f"{normalized_base_url}\n{api_key or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class EndpointTemplate:
    """端点模板信息（仅作为参考）"""
    id: str
    name: str
    base_url: str
    description: str
    auth_type: str  # 'api_key' | 'bearer' | 'none'


# 通用端点模板（仅作参考，用户可自定义）
ENDPOINT_TEMPLATES = [
    EndpointTemplate(
        id="custom_openai_compat", name="OpenAI-compatible 端点",
        base_url="",
        description="使用系统设置中配置的兼容接口地址、模型名称和 API Key",
        auth_type="api_key",
    ),
]


def _candidate_db_scenes(scene: str) -> tuple[str, ...]:
    """返回配置查询顺序；轻量槽位缺失时确定性回退到通用槽位。"""
    normalized = normalize_llm_config_scene(scene)
    if normalized == LLMScene.LIGHTWEIGHT.value:
        return (LLMScene.LIGHTWEIGHT.value, LLMScene.DEFAULT.value)
    return (normalized,)


def _default_runtime_params(scene: str) -> Dict[str, Any]:
    """返回三类模型的运行时默认参数。普通业务模块名统一归一到 default。"""
    normalized = normalize_llm_config_scene(scene)
    return dict(DEFAULT_RUNTIME_PARAMS[normalized])


class LLMService:
    """统一 LLM 服务，从系统设置读取通用、轻量与向量嵌入模型配置。

    使用优先级（从高到低）：
    1. 数据库 llm_configs 表中 default / lightweight / embedding 配置
    2. 轻量配置缺失时回退 default
    3. 当前服务内的三类模型运行时默认参数

    用法:
        # 无 DB 模式：
        service = LLMService()
        params = service.get_llm_params("ontology_modeling")

        # DB 模式（从 llm_configs 表读取）：
        service = LLMService(db_session=db)
        params = await service.get_llm_params("ontology_modeling")

        # 便捷调用：
        result = await service.invoke("default", messages=[...])
        async for chunk in service.stream("default", messages=[...]):
            ...
    """

    def __init__(self, db_session=None):
        """初始化 LLMService。

        Args:
            db_session: 异步数据库会话（可选）。为 None 时仅使用三类模型运行时默认参数。
        """
        self._db = db_session
        self._clients: Dict[str, Any] = {}
        # DB 配置缓存（同一 db_session 生命周期内有效）
        self._db_config_cache: Dict[str, Optional[Dict[str, Any]]] = {}

    def _cache_key(self, scene: str, project_id: Optional[int] = None) -> str:
        normalized = normalize_llm_config_scene(scene)
        return normalized

    async def get_config(self, scene: str = "default", project_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """读取系统设置中的全局生效模型配置，并解密运行时 API Key。

        project_id 仅保留为历史调用参数，模型配置不再存在项目级覆盖。
        """
        if self._db is None:
            return None
        config = await self._fetch_db_config(scene)
        if not config:
            return None
        return await self._with_decrypted_key(config)

    async def get_config_by_id(self, config_id: int) -> Optional[Dict[str, Any]]:
        """按档案 id 读取一条模型配置（含解密 Key），供**会话级模型绑定**解析。

        与 `get_config(scene)` 同一返回形状；`scene='embedding'` 的档案不能服务
        交互式对话，调用方（`llm_factory`）负责拒绝。
        """
        if self._db is None:
            return None
        try:
            resolved_id = int(config_id)
        except (TypeError, ValueError):
            return None
        cache_key = f"id:{resolved_id}"
        if cache_key in self._db_config_cache:
            cached = self._db_config_cache[cache_key]
            return await self._with_decrypted_key(cached) if cached else None
        config_model = await self.get_config_model(resolved_id)
        if config_model is None:
            self._db_config_cache[cache_key] = None
            return None
        config = {
            "id": config_model.id,
            "name": config_model.name,
            "scene": config_model.scene,
            "model_name": config_model.model_name,
            "base_url": normalize_llm_base_url(config_model.base_url),
            "provider_id": getattr(config_model, "provider_id", None),
            "is_active": config_model.is_active,
            "priority": config_model.priority,
            "config": config_model.config or {},
        }
        self._db_config_cache[cache_key] = config
        return await self._with_decrypted_key(config)

    async def _with_decrypted_key(self, config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """补上**连接**（端点 + 解密后的 API Key）。

        分辨率（2026-10-08 连接拆表后）：
        - 档案关联了 `provider_id` → 以**连接**为准（端点/密钥都从 `llm_providers` 取）；
          连接被删（外键 SET NULL）或没配密钥时，回退到档案行自己的兼容快照；
        - 档案没有 `provider_id`（存量/未迁移）→ 用档案行自己的端点与密钥，行为与拆分前一致。
        档案已被删除时返回 None（绑定失效即回退默认）。
        """
        from sqlalchemy import select
        from app.models import LLMConfig as LLMConfigModel
        from app.models import LLMProvider

        result = await self._db.execute(select(LLMConfigModel).where(LLMConfigModel.id == config["id"]))
        config_model = result.scalar_one_or_none()
        if config_model is None:
            return None
        base_url = normalize_llm_base_url(config_model.base_url)
        api_key = self._decrypt_key(config_model.api_key_encrypted) if config_model.api_key_encrypted else None
        provider_id = getattr(config_model, "provider_id", None)
        provider_payload: Optional[Dict[str, Any]] = None
        if provider_id is not None:
            provider = (
                await self._db.execute(select(LLMProvider).where(LLMProvider.id == provider_id))
            ).scalar_one_or_none()
            if provider is not None:
                provider_payload = {
                    "id": provider.id,
                    "name": provider.name,
                    "base_url": normalize_llm_base_url(provider.base_url),
                    "is_active": bool(provider.is_active),
                }
                base_url = provider_payload["base_url"] or base_url
                if provider.api_key_encrypted:
                    api_key = self._decrypt_key(provider.api_key_encrypted) or api_key
        return {
            **config,
            "base_url": base_url,
            "api_key": api_key,
            "provider_id": provider_id,
            # **不要叫 `provider`**：`RuntimeLLMConfig.from_db_config` 会读
            # `db_config["provider"]` 作为"兼容档/provider 名"喂给 litellm，撞名会把
            # 整个连接字典当成 provider 前缀（真机表现为
            # `LLM Provider NOT provided. You passed model={...}/deepseek-v4-pro`）。
            "connection": provider_payload,
        }

    async def list_providers(self) -> List[Any]:
        """列出全部模型连接（含密钥密文，供 API 层脱敏）。"""
        if self._db is None:
            return []
        from sqlalchemy import select
        from app.models import LLMProvider

        result = await self._db.execute(
            select(LLMProvider).order_by(LLMProvider.name.asc(), LLMProvider.id.asc())
        )
        return list(result.scalars().all())

    async def get_provider(self, provider_id: int) -> Optional[Any]:
        if self._db is None:
            return None
        from sqlalchemy import select
        from app.models import LLMProvider

        result = await self._db.execute(select(LLMProvider).where(LLMProvider.id == provider_id))
        return result.scalar_one_or_none()

    async def count_provider_configs(self, provider_id: int) -> int:
        """有多少条模型档案在用这个连接（删除保护与界面展示都要）。"""
        if self._db is None:
            return 0
        from sqlalchemy import func, select
        from app.models import LLMConfig as LLMConfigModel

        return int(
            (
                await self._db.execute(
                    select(func.count(LLMConfigModel.id)).where(
                        LLMConfigModel.provider_id == provider_id
                    )
                )
            ).scalar_one()
            or 0
        )

    async def _find_provider_by_fingerprint(
        self, fingerprint: str, *, exclude_id: Optional[int] = None
    ) -> Optional[Any]:
        """按凭据指纹找已有连接（唯一冲突的友好报错与写前预检共用）。"""
        if self._db is None:
            return None
        from sqlalchemy import select
        from app.models import LLMProvider

        query = select(LLMProvider).where(LLMProvider.credential_fingerprint == fingerprint)
        if exclude_id is not None:
            query = query.where(LLMProvider.id != exclude_id)
        query = query.order_by(LLMProvider.id.asc()).limit(1)
        return (await self._db.execute(query)).scalars().first()

    async def create_provider(self, provider_data: Dict[str, Any]) -> Any:
        """新建模型连接（端点 + 可选密钥）。

        2026-10-08 起写入 `credential_fingerprint`，并由唯一索引
        `uq_llm_providers_credential` 保证"同一端点 + 同一密钥只有一条连接"。
        先在写入前按指纹查一次，是为了给出**可读的**错误（"这个端点和密钥已经有一条
        连接了：<名字>"）；唯一索引仍要保留——并发插入时只有 DB 约束能兜住。
        """
        if self._db is None:
            raise ValueError("db_session is required")
        from sqlalchemy.exc import IntegrityError
        from app.models import LLMProvider

        payload = dict(provider_data)
        api_key = payload.pop("api_key", None)
        base_url = normalize_llm_base_url(payload.get("base_url"))
        fingerprint = build_llm_credential_fingerprint(base_url, api_key)
        duplicated = await self._find_provider_by_fingerprint(fingerprint)
        if duplicated is not None:
            raise LLMProviderDuplicateError(duplicated.name)
        provider = LLMProvider(
            name=str(payload.get("name") or "模型连接"),
            base_url=base_url,
            is_active=bool(payload.get("is_active", True)),
            api_key_encrypted=self._encrypt_key(api_key) if api_key else None,
            credential_fingerprint=fingerprint,
        )
        self._db.add(provider)
        try:
            await self._db.commit()
        except IntegrityError as exc:
            # 并发路径：预检时还没有这条，提交时撞上唯一索引。回滚后按指纹再查一次，
            # 尽量把"撞的是哪条连接"告诉调用方；查不到就给出不带名字的同类错误。
            await self._db.rollback()
            existing = await self._find_provider_by_fingerprint(fingerprint)
            raise LLMProviderDuplicateError(existing.name if existing else None) from exc
        await self._db.refresh(provider)
        self.clear_cache()
        return provider

    async def update_provider(self, provider_id: int, update_data: Dict[str, Any]) -> Optional[Any]:
        """更新连接；改了端点就同步档案上的兼容快照（运行时本以连接为准）。

        同时重算 `credential_fingerprint`：端点或密钥任一变化都要重算，撞上别的
        连接（同端点 + 同密钥）则抛 `LLMProviderDuplicateError`。`api_key` 留空表示
        **沿用已保存值**，所以重算时必须解密现存密钥，不能把"没传"当成"没有密钥"
        （否则会算出一个"空密钥"指纹，把两条不同密钥的连接误判成重复）。
        """
        provider = await self.get_provider(provider_id)
        if provider is None:
            return None
        from sqlalchemy import update
        from sqlalchemy.exc import IntegrityError
        from app.models import LLMConfig as LLMConfigModel

        payload = dict(update_data)
        api_key = payload.pop("api_key", None)
        next_base_url = (
            normalize_llm_base_url(payload["base_url"])
            if payload.get("base_url") is not None
            else provider.base_url
        )
        next_is_active = (
            bool(payload["is_active"]) if payload.get("is_active") is not None else provider.is_active
        )
        next_api_key_encrypted = self._encrypt_key(api_key) if api_key else provider.api_key_encrypted
        effective_key = api_key or (
            self._decrypt_key(provider.api_key_encrypted) if provider.api_key_encrypted else None
        )
        fingerprint = build_llm_credential_fingerprint(next_base_url, effective_key)
        if fingerprint != provider.credential_fingerprint:
            # 先查再改：把冲突挡在"改坏内存对象"之前，避免异常路径留下半改状态
            duplicated = await self._find_provider_by_fingerprint(fingerprint, exclude_id=provider.id)
            if duplicated is not None:
                raise LLMProviderDuplicateError(duplicated.name)

        if payload.get("name") is not None:
            provider.name = str(payload["name"])
        provider.base_url = next_base_url
        provider.is_active = next_is_active
        provider.api_key_encrypted = next_api_key_encrypted
        provider.credential_fingerprint = fingerprint
        try:
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            existing = await self._find_provider_by_fingerprint(fingerprint, exclude_id=provider.id)
            raise LLMProviderDuplicateError(existing.name if existing else None) from exc
        await self._db.refresh(provider)
        if payload.get("base_url") is not None:
            await self._db.execute(
                update(LLMConfigModel)
                .where(LLMConfigModel.provider_id == provider.id)
                .values(base_url=provider.base_url)
            )
            await self._db.commit()
        self.clear_cache()
        return provider

    async def delete_provider(self, provider_id: int) -> bool:
        """删除连接；仍有档案在用则拒绝（否则那些档案会失去端点）。"""
        provider = await self.get_provider(provider_id)
        if provider is None:
            return False
        if await self.count_provider_configs(provider_id) > 0:
            raise LLMProviderInUseError(provider_id)
        await self._db.delete(provider)
        await self._db.commit()
        self.clear_cache()
        return True

    async def get_client(self, scene: str = "default", project_id: Optional[int] = None) -> Optional[Any]:
        """基于系统设置全局配置创建 OpenAI-compatible 客户端。"""
        config_scene = normalize_llm_config_scene(scene)
        cache_key = self._cache_key(config_scene)
        if cache_key in self._clients:
            return self._clients[cache_key]

        config = await self.get_config(config_scene)
        if not config:
            if config_scene == "embedding":
                logger.warning("No embedding LLM config found; embedding will not fall back to default chat model")
                return None
            logger.warning("No LLM config found for default scene")
            return None

        try:
            from utils.llm.base import LLMConfig, BaseLLMClient

            llm_config = LLMConfig(
                provider="openai_compat",
                model_name=config["model_name"],
                api_endpoint=config.get("base_url"),
                api_key=config.get("api_key"),
                timeout=resolve_llm_timeout_seconds(
                    config.get("config"),
                    scene=config_scene,
                ),
                extra_params=dict(config.get("config") or {}),
            )
            client = BaseLLMClient.create_client(llm_config)
            await client.initialize()
            self._clients[cache_key] = client
            return client
        except Exception as exc:
            logger.error("Failed to create LLM client for scene '%s': %s", config_scene, exc)
            return None

    async def list_config_models(self, scene: Optional[str] = None, project_id: Optional[int] = None) -> List[Any]:
        """列出 LLMConfig ORM 对象，供 API 层统一格式化。"""
        if self._db is None:
            return []
        from sqlalchemy import select
        from app.models import LLMConfig as LLMConfigModel

        query = select(LLMConfigModel)
        if scene:
            query = query.where(LLMConfigModel.scene == validate_managed_llm_config_scene(scene))
        else:
            query = query.where(LLMConfigModel.scene.in_([
                LLMScene.DEFAULT.value,
                LLMScene.LIGHTWEIGHT.value,
                LLMScene.EMBEDDING.value,
            ]))
        if hasattr(LLMConfigModel, "project_id"):
            query = query.where(LLMConfigModel.project_id.is_(None))
        query = query.order_by(LLMConfigModel.scene, LLMConfigModel.priority, LLMConfigModel.id)
        result = await self._db.execute(query)
        return list(result.scalars().all())

    async def get_active_config_model(self, scene: str) -> Optional[Any]:
        """取该场景**当前生效**的档案（is_active=true；同场景由部分唯一索引保证唯一）。"""
        if self._db is None:
            return None
        from sqlalchemy import select
        from app.models import LLMConfig as LLMConfigModel

        managed_scene = validate_managed_llm_config_scene(scene)
        query = (
            select(LLMConfigModel)
            .where(
                LLMConfigModel.scene == managed_scene,
                LLMConfigModel.is_active.is_(True),
            )
            .order_by(LLMConfigModel.priority.asc(), LLMConfigModel.id.asc())
            .limit(1)
        )
        result = await self._db.execute(query)
        return result.scalars().first()

    async def list_scene_config_models(self, scene: str) -> List[Any]:
        """列出该场景的全部档案（生效的排最前），供候选池展示与晋升。"""
        if self._db is None:
            return []
        from sqlalchemy import select
        from app.models import LLMConfig as LLMConfigModel

        managed_scene = validate_managed_llm_config_scene(scene)
        query = (
            select(LLMConfigModel)
            .where(LLMConfigModel.scene == managed_scene)
            .order_by(
                LLMConfigModel.is_active.desc(),
                LLMConfigModel.priority.asc(),
                LLMConfigModel.id.asc(),
            )
        )
        result = await self._db.execute(query)
        return list(result.scalars().all())

    async def get_scene_config_model(self, scene: str) -> Optional[Any]:
        """兼容入口：等价于 `get_active_config_model`（历史调用点按"取该场景配置"使用）。"""
        return await self.get_active_config_model(scene)

    async def _ensure_scene_active(self, scene: str) -> None:
        """维持不变量：**同场景只要有档案，就必有一条生效**。

        停用 / 删除 / 改场景都可能让某个场景暂时没有生效配置（Harness 会直接报
        "统一 LLM 配置不可用"）。这里按 priority/id 晋升最优候选，避免留下空场景。
        """
        if self._db is None:
            return
        if await self.get_active_config_model(scene) is not None:
            return
        candidates = await self.list_scene_config_models(scene)
        if not candidates:
            return
        promoted = candidates[0]
        promoted.is_active = True
        await self._db.commit()
        await self._db.refresh(promoted)
        self.clear_cache(scene)
        logger.info(
            "LLMService: promoted candidate id=%s as scene=%s default", promoted.id, scene
        )

    async def get_config_model(self, config_id: int) -> Optional[Any]:
        if self._db is None:
            return None
        from sqlalchemy import select
        from app.models import LLMConfig as LLMConfigModel

        result = await self._db.execute(select(LLMConfigModel).where(LLMConfigModel.id == config_id))
        return result.scalar_one_or_none()

    async def create_config_model(self, config_data: Dict[str, Any]) -> Any:
        """新建一条模型档案。

        2026-10-08 起：同场景允许存在多条档案（候选池）。
        - 该场景**还没有**生效配置 → 新建的这条自动成为默认（`is_active=true`）；
        - 已有生效配置 → 新建的这条默认是**候选**（`is_active=false`），不静默顶掉默认；
          调用方显式传 `make_default=True` 时才把它设为该场景默认。
        """
        if self._db is None:
            raise ValueError("db_session is required")
        from app.models import LLMConfig as LLMConfigModel

        payload = dict(config_data)
        if payload.pop("project_id", None) is not None:
            raise ValueError("LLM configs are system-global only; project-level model configs are not supported")
        scene = validate_managed_llm_config_scene(payload.pop("scene", "default"))
        make_default = bool(payload.pop("make_default", False))
        payload.pop("is_active", None)
        provider_id = payload.pop("provider_id", None)
        if provider_id is not None:
            provider = await self.get_provider(int(provider_id))
            if provider is None:
                raise ValueError(f"LLM provider not found: {provider_id}")
            # 连接是端点/密钥的事实源；档案行保留快照（展示 + provider 被删时回退）。
            payload["provider_id"] = int(provider.id)
            payload["base_url"] = normalize_llm_base_url(provider.base_url)
            if not payload.get("api_key"):
                payload.pop("api_key", None)
        if "base_url" in payload:
            payload["base_url"] = normalize_llm_base_url(payload["base_url"])
        active = await self.get_active_config_model(scene)
        should_activate = make_default or active is None
        api_key = payload.pop("api_key", None)
        config = LLMConfigModel(
            **payload,
            scene=scene,
            is_active=should_activate,
            api_key_encrypted=self._encrypt_key(api_key) if api_key else None,
        )
        self._db.add(config)
        try:
            if should_activate:
                await self._deactivate_scene_configs(scene)
            await self._db.commit()
        except Exception:
            await self._db.rollback()
            raise
        await self._db.refresh(config)
        self.clear_cache(scene)
        return config

    async def _deactivate_scene_configs(self, scene: str, *, keep_id: Optional[int] = None) -> None:
        """把该场景其它档案置为非生效（同场景至多一条生效的部分唯一索引要求）。

        走 ORM 对象而不是 Core UPDATE：Core UPDATE 不会同步会话里已加载的对象，
        会让调用方（含 API 响应）读到过期的 `is_active`。
        """
        for row in await self.list_scene_config_models(scene):
            if keep_id is not None and row.id == keep_id:
                continue
            row.is_active = False

    async def update_config_model(self, config_id: int, update_data: Dict[str, Any]) -> Optional[Any]:
        config = await self.get_config_model(config_id)
        if config is None:
            return None
        if update_data.get("project_id") is not None:
            raise ValueError("LLM configs are system-global only; project-level model configs are not supported")
        update_data.pop("project_id", None)
        previous_scene = validate_managed_llm_config_scene(config.scene)
        if update_data.get("scene") is not None:
            update_data["scene"] = validate_managed_llm_config_scene(update_data["scene"])
        if "base_url" in update_data:
            update_data["base_url"] = normalize_llm_base_url(update_data["base_url"])
        if "provider_id" in update_data and update_data["provider_id"] is not None:
            provider = await self.get_provider(int(update_data["provider_id"]))
            if provider is None:
                raise ValueError(f"LLM provider not found: {update_data['provider_id']}")
            # 换连接：端点随连接走（密钥不用重填——运行时以连接为准）。
            update_data["provider_id"] = int(provider.id)
            update_data["base_url"] = normalize_llm_base_url(provider.base_url)
        if "api_key" in update_data and update_data["api_key"]:
            update_data["api_key_encrypted"] = self._encrypt_key(update_data.pop("api_key"))
        activate = update_data.get("is_active")
        # 解绑连接（配置页的「不使用连接（沿用档案自己的端点）」）：
        # API 层用 `model_dump(exclude_unset=True)`，所以**只有 key 存在且值为 None**
        # 才算"显式解绑"；key 不存在 = 调用方没传，连接保持不变。
        # 通用赋值循环会跳过 None（避免清空可选字段），因此解绑必须单独处理；
        # 档案行自己的 `base_url` / `api_key_encrypted` **保持不动**——它本来就是解绑后的回退源
        # （见 `_with_decrypted_key`：provider_id 为空时用档案快照）。
        unbind_provider = "provider_id" in update_data and update_data["provider_id"] is None
        for key, value in update_data.items():
            if value is not None and hasattr(config, key):
                setattr(config, key, value)
        if unbind_provider:
            config.provider_id = None
        target_scene = validate_managed_llm_config_scene(config.scene)
        if activate is True:
            # 显式设为生效：同场景其它档案让位（索引只允许一条 is_active）。
            await self._deactivate_scene_configs(target_scene, keep_id=config.id)
            config.is_active = True
        elif activate is False and config.is_active:
            # 停用生效配置：先把标记落库，再让 `_ensure_scene_active` 晋升候选。
            config.is_active = False
        if target_scene != previous_scene:
            # 改场景后不能让目标场景出现两条生效配置。
            active_in_target = await self.get_active_config_model(target_scene)
            if active_in_target is not None and active_in_target.id != config.id:
                config.is_active = False
        await self._db.commit()
        await self._db.refresh(config)
        self.clear_cache(previous_scene)
        self.clear_cache(target_scene)
        await self._ensure_scene_active(previous_scene)
        await self._ensure_scene_active(target_scene)
        return config

    async def delete_config_model(self, config_id: int) -> bool:
        config = await self.get_config_model(config_id)
        if config is None:
            return False
        scene = validate_managed_llm_config_scene(config.scene)
        was_active = bool(config.is_active)
        await self._db.delete(config)
        await self._db.commit()
        self.clear_cache(scene)
        if was_active:
            # 删掉生效配置后，同场景若还有候选就自动晋升，避免该场景没有可用模型。
            await self._ensure_scene_active(scene)
        return True

    async def set_default_config(self, config_id: int) -> Optional[Any]:
        """把某条档案设为**该场景的平台默认**（同场景其它档案置为候选）。"""
        config = await self.get_config_model(config_id)
        if config is None:
            return None

        if getattr(config, "project_id", None) is not None:
            return None
        scene = validate_managed_llm_config_scene(config.scene)
        await self._deactivate_scene_configs(scene, keep_id=config.id)
        # 先落盘"置假"，再置真：同场景有部分唯一索引
        # `uq_llm_configs_active_scene (scene) WHERE is_active`。若两条 UPDATE 在同一次
        # flush 里发出，SQLAlchemy 会**按主键升序**排序——从高 id 切到低 id 时"置真"
        # 先发、"置假"后发，直接撞索引 500（用户 2026-10-30 反馈切换默认大模型报错）。
        await self._db.flush()

        config.is_active = True
        await self._db.commit()
        await self._db.refresh(config)
        self.clear_cache(scene)
        return config

    def _encrypt_key(self, key: str) -> str:
        from app.config import settings

        if not key:
            return key
        try:
            from cryptography.fernet import Fernet
            import base64
            import hashlib

            key_bytes = settings.ENCRYPTION_KEY.encode() if settings.ENCRYPTION_KEY else b"default-llm-key"
            key_hash = hashlib.sha256(key_bytes).digest()
            cipher = Fernet(base64.urlsafe_b64encode(key_hash))
            return cipher.encrypt(key.encode()).decode()
        except Exception as exc:
            logger.warning("Failed to encrypt API key: %s", exc)
            return key

    def _decrypt_key(self, encrypted_key: str) -> Optional[str]:
        from app.config import settings

        if not encrypted_key:
            return None
        try:
            from cryptography.fernet import Fernet
            import base64
            import hashlib

            configured_key = str(settings.ENCRYPTION_KEY or "").encode()
            candidate_keys = [configured_key] if configured_key else []
            legacy_key = b"default-llm-key"
            if legacy_key not in candidate_keys:
                candidate_keys.append(legacy_key)

            for key_bytes in candidate_keys:
                try:
                    key_hash = hashlib.sha256(key_bytes).digest()
                    cipher = Fernet(base64.urlsafe_b64encode(key_hash))
                    return cipher.decrypt(encrypted_key.encode()).decode()
                except Exception:
                    continue
        except Exception as exc:
            logger.warning("Failed to decrypt API key: %s", exc)
        logger.warning("Failed to decrypt API key with configured or legacy encryption key")
        return None

    # ── 核心：参数解析 ─────────────────────────────────────

    async def get_llm_params(self, scene: str, project_id: int | None = None) -> Dict[str, Any]:
        """获取指定场景的 LLM 参数，优先从数据库读取。

        Args:
            scene: 业务场景标识；DB 配置统一归一到 default / lightweight / embedding。
            project_id: 历史调用参数；模型配置始终来自系统设置全局配置。

        Returns:
            字典包含: max_tokens, temperature, timeout, recursion_limit, max_iterations,
                     model_name, reasoning_enabled, stream_usage, parallel_tool_calls,
                     tool_choice_mode, api_mode, reasoning_effort, max_retries
        """
        # 1. 获取三类模型默认参数。普通业务 scene 仍统一使用 default。
        params = _default_runtime_params(scene)

        # 2. 尝试从数据库读取受管配置；lightweight 缺失时回退 default
        db_config = None
        if self._db is not None:
            db_config = await self._fetch_db_config(scene)

        # 3. 合并参数：数据库覆盖运行时默认值
        if db_config:
            db_config_json = db_config.get("config") or {}
            config_scene = str(db_config.get("scene") or scene)
            # 从 config JSON 字段提取 LLM 参数
            if "max_tokens" in db_config_json:
                params["max_tokens"] = int(db_config_json["max_tokens"])
            if "temperature" in db_config_json:
                params["temperature"] = float(db_config_json["temperature"])
            params["timeout"] = float(
                resolve_llm_timeout_seconds(db_config_json, scene=config_scene)
            )
            if "recursion_limit" in db_config_json:
                params["recursion_limit"] = int(db_config_json["recursion_limit"])
            if "max_iterations" in db_config_json:
                params["max_iterations"] = int(db_config_json["max_iterations"])
            if "reasoning_effort" in db_config_json:
                params["reasoning_effort"] = str(db_config_json["reasoning_effort"])
            if "stream_usage" in db_config_json:
                params["stream_usage"] = bool(db_config_json["stream_usage"])
            if "parallel_tool_calls" in db_config_json:
                params["parallel_tool_calls"] = bool(db_config_json["parallel_tool_calls"])
            if "tool_choice_mode" in db_config_json:
                params["tool_choice_mode"] = str(db_config_json["tool_choice_mode"])
            if "api_mode" in db_config_json:
                params["api_mode"] = str(db_config_json["api_mode"])
            if "model_name" in db_config and db_config["model_name"]:
                params["model_name"] = db_config["model_name"]

        if normalize_llm_config_scene(scene) != "embedding":
            from utils.llm.manager import normalize_runtime_llm_limits
            limits = normalize_runtime_llm_limits(
                str(params.get("model_name") or ""),
                {"max_tokens": params.get("max_tokens")},
            )
            params["max_tokens"] = limits["max_tokens"]
        from services.ai_runtime.reasoning import normalize_reasoning_effort

        params["reasoning_effort"] = normalize_reasoning_effort(
            params.get("reasoning_effort"),
            scene=normalize_llm_config_scene(scene),
        )
        params["reasoning_enabled"] = params["reasoning_effort"] != "none"

        return params

    async def _fetch_db_config(self, scene: str, project_id: int | None = None) -> Optional[Dict[str, Any]]:
        """从数据库 llm_configs 表查询全局场景配置。"""
        if self._db is None:
            return None

        cache_key = normalize_llm_config_scene(scene)
        if cache_key in self._db_config_cache:
            return self._db_config_cache[cache_key]

        from sqlalchemy import select
        from app.models import LLMConfig as LLMConfigModel

        # DB 只查询受管场景；普通业务场景统一使用 default。
        try_scenes = list(_candidate_db_scenes(scene))
        for try_scene in try_scenes:
            query = select(LLMConfigModel).where(
                LLMConfigModel.scene == try_scene,
                LLMConfigModel.is_active == True,
            )
            if hasattr(LLMConfigModel, "project_id"):
                query = query.where(LLMConfigModel.project_id.is_(None))
            query = query.order_by(LLMConfigModel.priority.asc(), LLMConfigModel.id.asc()).limit(1)

            result = await self._db.execute(query)
            config_model = result.scalars().first()

            if config_model is not None:
                config = {
            "id": config_model.id,
            "name": config_model.name,
            "scene": config_model.scene,
            "model_name": config_model.model_name,
            "base_url": normalize_llm_base_url(config_model.base_url),
            "provider_id": getattr(config_model, "provider_id", None),
            "is_active": config_model.is_active,
            "priority": config_model.priority,
            "config": config_model.config or {},
                }
                self._db_config_cache[cache_key] = config
                logger.debug(f"LLMService: 从 DB 加载 scene={try_scene} 配置 id={config_model.id}")
                return config

        self._db_config_cache[cache_key] = None
        return None

    def get_llm_params_sync(self, scene: str) -> Dict[str, Any]:
        """同步版本：仅使用三类模型运行时默认参数（无 DB 查询）。

        适用于无法使用 async/await 的场景。
        """
        params = _default_runtime_params(scene)
        if normalize_llm_config_scene(scene) != "embedding":
            from utils.llm.manager import normalize_runtime_llm_limits
            limits = normalize_runtime_llm_limits(
                str(params.get("model_name") or ""),
                {"max_tokens": params.get("max_tokens")},
            )
            params["max_tokens"] = limits["max_tokens"]
        from services.ai_runtime.reasoning import normalize_reasoning_effort

        params["reasoning_effort"] = normalize_reasoning_effort(
            params.get("reasoning_effort"),
            scene=normalize_llm_config_scene(scene),
        )
        params["reasoning_enabled"] = params["reasoning_effort"] != "none"
        return params

    # ── 便捷调用 ───────────────────────────────────────────

    async def invoke(
        self,
        scene: str,
        messages: List[Dict[str, str]],
        tools: Optional[List[Dict[str, Any]]] = None,
        **overrides,
    ) -> Any:
        """调用 LLM 并返回完整结果。

        Args:
            scene: 场景标识。
            messages: 消息列表 [{"role": "user", "content": "..."}, ...]。
            tools: 可选的工具定义列表。
            **overrides: 覆盖参数（如 max_tokens=500）。

        Returns:
            LLMResult（来自 llm_manager.chat）。
        """
        from utils.llm.manager import llm_manager, LLMRequest

        params = await self.get_llm_params(scene)
        # 用 overrides 覆盖参数
        max_tokens = overrides.pop("max_tokens", params["max_tokens"])
        temperature = overrides.pop("temperature", params["temperature"])

        request = LLMRequest(
            prompt="",
            messages=list(messages),
            temperature=temperature,
            max_tokens=max_tokens,
            metadata={"scene": scene, **overrides},
        )
        return await llm_manager.chat(request)

    async def stream(
        self,
        scene: str,
        messages: List[Dict[str, str]],
        tools: Optional[List[Dict[str, Any]]] = None,
        **overrides,
    ) -> Any:
        """流式调用 LLM，返回异步生成器逐个产出 token。

        Args:
            scene: 场景标识。
            messages: 消息列表。
            tools: 可选的工具定义列表。
            **overrides: 覆盖参数。

        Yields:
            str: 流式 token 块。
        """
        import asyncio as _asyncio
        from utils.llm.manager import llm_manager, LLMRequest

        params = await self.get_llm_params(scene)
        max_tokens = overrides.pop("max_tokens", params["max_tokens"])
        temperature = overrides.pop("temperature", params["temperature"])

        request = LLMRequest(
            prompt="",
            messages=list(messages),
            temperature=temperature,
            max_tokens=max_tokens,
            metadata={"scene": scene, "stream": True, **overrides},
        )

        queue: _asyncio.Queue = _asyncio.Queue()

        def _on_token(token: str) -> None:
            try:
                queue.put_nowait(token)
            except _asyncio.QueueFull:
                pass

        # 后台运行 stream_chat
        task = _asyncio.ensure_future(
            llm_manager.stream_chat(request, on_token=_on_token)
        )

        try:
            while True:
                try:
                    token = await _asyncio.wait_for(queue.get(), timeout=0.1)
                    yield token
                except _asyncio.TimeoutError:
                    if task.done():
                        # 消费队列中剩余 token
                        while not queue.empty():
                            yield queue.get_nowait()
                        break
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except Exception:
                    pass

    def clear_cache(self, scene: Optional[str] = None) -> None:
        """清除 DB 配置缓存。"""
        if scene:
            normalized = normalize_llm_config_scene(scene)
            keys_to_del = [k for k in self._db_config_cache if k.startswith(f"{normalized}::") or k == normalized]
            for k in keys_to_del:
                del self._db_config_cache[k]
            client_keys = [k for k in self._clients if k.startswith(f"{normalized}::") or k == normalized]
            for k in client_keys:
                del self._clients[k]
        else:
            self._db_config_cache.clear()
            self._clients.clear()


# 全局单例（无 DB 模式，供快速启动使用）
_llm_service_instance: Optional[LLMService] = None


def get_llm_service(db_session=None) -> LLMService:
    """获取 LLMService 实例。

    Args:
        db_session: 可选，异步数据库会话。传入后会自动从 DB 加载配置。

    Returns:
        LLMService 实例。有 db_session 时每次新建（避免会话生命周期问题），
        无 db_session 时返回全局单例。
    """
    global _llm_service_instance
    if db_session is not None:
        return LLMService(db_session=db_session)
    if _llm_service_instance is None:
        _llm_service_instance = LLMService()
    return _llm_service_instance
