"""AI Runtime 服务包。

新 Harness 主链路只暴露 DeepAgents、ToolGateway、SkillGuidanceRetriever 相关模块。
旧的意图路由器、模块执行器和技能执行器不再作为运行时入口。
"""

from .prompt_assets import (
    AssetConflictError,
    BuiltinPromptProvider,
    PromptAssetDescriptor,
    PromptAssetNotFoundError,
    PromptAssetRenderError,
    PromptAssetSnapshot,
    PromptSourceProvider,
)
from .asset_index import (
    PromptAssetIndexStore,
    PromptAssetSnapshotManager,
    default_prompt_snapshot_manager,
)

__all__ = [
    "AssetConflictError",
    "BuiltinPromptProvider",
    "PromptAssetDescriptor",
    "PromptAssetNotFoundError",
    "PromptAssetRenderError",
    "PromptAssetSnapshot",
    "PromptSourceProvider",
    "PromptAssetIndexStore",
    "PromptAssetSnapshotManager",
    "default_prompt_snapshot_manager",
]
