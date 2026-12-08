"""数据接入 - 全局 CDC 任务管理路由。"""
from typing import List, Dict, Any
import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.schemas import BaseResponse
from app.exceptions import NotFoundException, BadRequestException, InternalServerException
from app.services.data_sync_plugin_guard import ensure_data_sync_plugin_enabled
from app.log_config import get_logger
from services.cdc_service import cdc_service, CDCConfig, CDCStatus

logger = get_logger(__name__)

router = APIRouter(
    prefix="/cdc",
    tags=["CDC 增量同步"],
    dependencies=[Depends(ensure_data_sync_plugin_enabled)],
)


class CreateCDCTaskRequest(BaseModel):
    """创建 CDC 任务请求。"""
    task_name: str
    datasource_id: int
    tables: List[str] = []
    mode: str = "cursor"
    watermark_field: str = ""
    stable_key_fields: List[str] = []
    target_type: str
    target_config: Dict[str, Any]
    polling_interval: int = 10
    batch_size: int = 1000
    overlap_seconds: int = 300
    safety_delay_seconds: int = 0
    delete_mode: str = "block"
    delete_confirmations: int = 2
    delete_max_count: int = 1000
    delete_max_ratio: float = 20
    require_stable_identity: bool = True
    capabilities: Dict[str, Any] = {}
    inventory_page_size: int = 1000
    inventory_max_rows: int = 100000


class CDCEventCallback(BaseModel):
    """CDC 事件回调。"""
    event_id: str
    event_type: str
    table_name: str
    data: Dict[str, Any]


@router.post("/tasks")
async def create_cdc_task(request: CreateCDCTaskRequest) -> BaseResponse:
    """创建 CDC 任务。"""
    try:
        task_id = str(uuid.uuid4())
        config = CDCConfig(
            datasource_id=request.datasource_id,
            tables=request.tables,
            mode=request.mode,
            watermark_field=request.watermark_field,
            stable_key_fields=request.stable_key_fields,
            polling_interval_seconds=request.polling_interval,
            batch_size=request.batch_size,
            overlap_seconds=request.overlap_seconds,
            safety_delay_seconds=request.safety_delay_seconds,
            delete_mode=request.delete_mode,
            delete_confirmations=request.delete_confirmations,
            delete_max_count=request.delete_max_count,
            delete_max_ratio=request.delete_max_ratio,
            require_stable_identity=request.require_stable_identity,
            capabilities=request.capabilities,
            inventory_page_size=request.inventory_page_size,
            inventory_max_rows=request.inventory_max_rows,
        )
        await cdc_service.create_task(
            task_id=task_id,
            config=config,
            target_config=request.target_config,
        )
        return BaseResponse.accepted(data={
            "task_id": task_id,
            "task_name": request.task_name,
            "status": CDCStatus.IDLE.value,
        })
    except Exception as e:
        logger.error(f"Failed to create CDC task: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.get("/tasks")
async def list_cdc_tasks() -> BaseResponse:
    """获取 CDC 任务列表。"""
    try:
        tasks = cdc_service.list_tasks()
        return BaseResponse.ok(data={"tasks": tasks})
    except Exception as e:
        logger.error(f"Failed to list CDC tasks: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.get("/tasks/{task_id}")
async def get_cdc_task(task_id: str) -> BaseResponse:
    """获取 CDC 任务详情。"""
    try:
        status = await cdc_service.get_task_status(task_id)
        if not status:
            raise NotFoundException("Task not found")
        return BaseResponse.ok(data=status)
    except Exception as e:
        logger.error(f"Failed to get CDC task: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.post("/tasks/{task_id}/start")
async def start_cdc_task(task_id: str) -> BaseResponse:
    """启动 CDC 任务。"""
    try:
        success = await cdc_service.start_task(task_id)
        if not success:
            raise BadRequestException("任务启动失败")
        return BaseResponse.ok(message="Task started successfully")
    except Exception as e:
        logger.error(f"Failed to start CDC task: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.post("/tasks/{task_id}/pause")
async def pause_cdc_task(task_id: str) -> BaseResponse:
    """暂停 CDC 任务。"""
    try:
        success = await cdc_service.pause_task(task_id)
        if not success:
            raise BadRequestException("任务暂停失败")
        return BaseResponse.ok(message="Task paused successfully")
    except Exception as e:
        logger.error(f"Failed to pause CDC task: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.post("/tasks/{task_id}/resume")
async def resume_cdc_task(task_id: str) -> BaseResponse:
    """恢复 CDC 任务。"""
    try:
        success = await cdc_service.resume_task(task_id)
        if not success:
            raise BadRequestException("任务恢复失败")
        return BaseResponse.ok(message="Task resumed successfully")
    except Exception as e:
        logger.error(f"Failed to resume CDC task: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.post("/tasks/{task_id}/stop")
async def stop_cdc_task(task_id: str) -> BaseResponse:
    """停止 CDC 任务。"""
    try:
        success = await cdc_service.stop_task(task_id)
        if not success:
            raise BadRequestException("任务停止失败")
        return BaseResponse.ok(message="Task stopped successfully")
    except Exception as e:
        logger.error(f"Failed to stop CDC task: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.delete("/tasks/{task_id}")
async def delete_cdc_task(task_id: str) -> BaseResponse:
    """删除 CDC 任务。"""
    try:
        success = cdc_service.delete_task(task_id)
        if not success:
            raise NotFoundException("Task not found")
        return BaseResponse.ok(message="Task deleted successfully")
    except Exception as e:
        logger.error(f"Failed to delete CDC task: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.get("/tasks/{task_id}/status")
async def get_cdc_task_status(task_id: str) -> BaseResponse:
    """获取 CDC 任务实时状态。"""
    try:
        status = await cdc_service.get_task_status(task_id)
        if not status:
            raise NotFoundException("Task not found")
        return BaseResponse.ok(data=status)
    except Exception as e:
        logger.error(f"Failed to get CDC task status: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.get("/tasks/{task_id}/events")
async def get_cdc_task_events(
    task_id: str,
    count: int = Query(50, ge=1, le=200, description="返回最近事件数量"),
) -> BaseResponse:
    """获取指定 CDC 任务最近的事件流消息。"""
    try:
        status = await cdc_service.get_task_status(task_id)
        if not status:
            return BaseResponse.fail(
                code=404,
                message="任务不存在",
                error_code="CDC_TASK_NOT_FOUND",
                error_detail=f"task_id={task_id}",
            )
        events = await cdc_service.get_recent_stream_events(task_id=task_id, count=count)
        return BaseResponse.ok(data={"task_id": task_id, "events": events, "count": len(events)})
    except Exception as e:
        logger.error(f"Failed to get CDC task events: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")


@router.post("/events/callback")
async def handle_event_callback(callback: CDCEventCallback) -> BaseResponse:
    """处理 CDC 事件回调。"""
    try:
        logger.info(f"CDC event callback: {callback.event_id}")
        return BaseResponse.ok(message="Event processed")
    except Exception as e:
        logger.error(f"Failed to handle event callback: {e}")
        raise InternalServerException(f"操作失败: {str(e)}")
