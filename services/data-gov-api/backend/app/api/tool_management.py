"""Tool 工具管理 API — 远程查询与管理"""
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, Query

from app.log_config import get_logger
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, NotFoundException
from app.models import User
from app.schemas_base import BaseResponse
from services.ai_runtime.context_assembly import clear_context_assembly_cache
from services.ai_runtime.deepagents_tool_adapter import clear_tool_schema_cache
from services.tools.assets import clear_tool_asset_cache
from services.tools.registry import ToolRegistry

logger = get_logger(__name__)

router = APIRouter(prefix="/tools", tags=["工具管理"])

# 全局 registry 实例
_registry: Optional[ToolRegistry] = None


def get_registry() -> ToolRegistry:
    global _registry
    if _registry is None:
        _registry = ToolRegistry()
    return _registry


@router.get("")
async def list_tools(
    category: Optional[str] = Query(None, description="按分类过滤"),
    risk_level: Optional[str] = Query(None, description="按风险等级过滤 (low/medium/high)"),
    enabled: Optional[bool] = Query(None, description="按启用状态过滤"),
    include_internal: bool = Query(
        False,
        description="是否包含已收口/不可暴露给 AI 的内部工具；默认只返回当前 AI 工具目录",
    ),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    """获取工具列表。

    默认口径必须与 AI 实际看到的工具目录一致：已收口旧入口、停用工具和
    `enabled_for_harness=false` 的工具不应继续出现在「AI 工具」页。
    需要审计完整 Tool 资产时显式传 `include_internal=true`。
    """

    try:
        registry = get_registry()
        tools_map = registry.load_all()
        if not include_internal:
            harness_keys = set(
                registry.get_harness_tool_keys(
                    is_superuser=bool(getattr(current_user, "is_superuser", False))
                )
            )
            visible_keys = harness_keys
        else:
            visible_keys = set(tools_map)
        tools = []
        for tool_key, tool in tools_map.items():
            if tool_key not in visible_keys:
                continue
            if category and tool.category != category:
                continue
            if risk_level and tool.risk_level != risk_level:
                continue
            if enabled is not None and tool.enabled != enabled:
                continue
            tools.append(tool.to_summary())

        return BaseResponse.ok(
            message="工具列表已查询",
            data={
                "tools": tools,
                "total": len(tools),
                "include_internal": include_internal,
            },
        )
    except Exception as e:
        logger.error(f"Failed to list tools: {e}")
        raise BadRequestException(str(e))


@router.get("/categories")
async def list_categories(
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    """获取所有工具分类"""
    try:
        registry = get_registry()
        tools_map = registry.load_all()
        categories = sorted(set(tool.category for tool in tools_map.values() if tool.category))
        return BaseResponse.ok(
            message="工具分类已查询",
            data={"categories": categories},
        )
    except Exception as e:
        logger.error(f"Failed to list tool categories: {e}")
        raise BadRequestException(str(e))


@router.get("/toolsets")
async def list_toolsets(
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    """获取按 Tool 包分类聚合的工具集视图。"""
    try:
        registry = get_registry()
        grouped: dict[str, list[str]] = {}
        for tool in registry.load_all().values():
            grouped.setdefault(tool.category or "runtime", []).append(tool.tool_key)
        toolsets = [
            {
                "key": key,
                "name": key,
                "description": f"{key} 工具集",
                "tool_count": len(tool_keys),
                "tools": sorted(tool_keys),
            }
            for key, tool_keys in sorted(grouped.items())
        ]
        return BaseResponse.ok(
            message="工具集列表已查询",
            data={"toolsets": toolsets, "total": len(toolsets)},
        )
    except Exception as e:
        logger.error(f"Failed to list toolsets: {e}")
        raise BadRequestException(str(e))


@router.get("/{tool_key}")
async def get_tool(
    tool_key: str,
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    """获取工具详情"""
    try:
        registry = get_registry()
        tools_map = registry.load_all()
        tool = tools_map.get(tool_key)
        if tool is None:
            raise NotFoundException("Tool", tool_key)
        return BaseResponse.ok(
            message="工具详情已查询",
            data={"tool": tool.to_summary()},
        )
    except (NotFoundException, BadRequestException):
        raise
    except Exception as e:
        logger.error(f"Failed to get tool {tool_key}: {e}")
        raise NotFoundException("Tool", tool_key)


@router.post("/reload")
async def reload_tools(
    current_user: User = Depends(
        require_permission("system.setting.manage", ("system", None))
    ),
) -> BaseResponse:
    """热重载工具注册表（清除缓存并重新从 JSON 文件读取）"""
    try:
        global _registry
        clear_tool_asset_cache()
        clear_context_assembly_cache()
        clear_tool_schema_cache()
        registry = ToolRegistry()
        tools_map = registry.load_all()
        _registry = registry
        return BaseResponse.ok(
            message="工具注册表已重新加载",
            data={"total": len(tools_map)},
        )
    except Exception as e:
        logger.error(f"Failed to reload tool registry: {e}")
        raise BadRequestException(str(e))
