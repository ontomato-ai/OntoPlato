"""WebSocket 路由"""
import json
import logging
from typing import Dict, Set
from datetime import datetime
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.models import User
from app.deps import get_current_user
from core.security import decode_token
from app.exceptions import UnauthorizedException

logger = logging.getLogger(__name__)

router = APIRouter(tags=["WebSocket"])

# Connection manager
class ConnectionManager:
    """WebSocket 连接管理器"""

    def __init__(self):
        # project_id -> set of websockets
        self.active_connections: Dict[str, Set[WebSocket]] = {}
        # websocket -> {project_id: set of event_types}
        self.subscriptions: Dict[WebSocket, Dict[str, Set[str]]] = {}

    async def connect(self, websocket: WebSocket, project_id: str):
        """建立连接"""
        await websocket.accept()
        if project_id not in self.active_connections:
            self.active_connections[project_id] = set()
        self.active_connections[project_id].add(websocket)
        # Initialize subscription tracking for this websocket
        if websocket not in self.subscriptions:
            self.subscriptions[websocket] = {}
        if project_id not in self.subscriptions[websocket]:
            self.subscriptions[websocket][project_id] = set()

    def disconnect(self, websocket: WebSocket, project_id: str):
        """断开连接"""
        if project_id in self.active_connections:
            self.active_connections[project_id].discard(websocket)
            if not self.active_connections[project_id]:
                del self.active_connections[project_id]
        # Clean up subscriptions
        if websocket in self.subscriptions:
            if project_id in self.subscriptions[websocket]:
                del self.subscriptions[websocket][project_id]
            if not self.subscriptions[websocket]:
                del self.subscriptions[websocket]

    async def subscribe(self, websocket: WebSocket, project_id: str, event_types: Set[str]):
        """订阅事件"""
        if websocket not in self.subscriptions:
            self.subscriptions[websocket] = {}
        if project_id not in self.subscriptions[websocket]:
            self.subscriptions[websocket][project_id] = set()
        
        # Add new event types to existing subscription
        self.subscriptions[websocket][project_id].update(event_types)
        
        # Also ensure websocket is in active_connections
        if project_id not in self.active_connections:
            self.active_connections[project_id] = set()
        self.active_connections[project_id].add(websocket)

    async def unsubscribe(self, websocket: WebSocket, project_id: str, event_types: Set[str] = None):
        """取消订阅事件"""
        if websocket in self.subscriptions and project_id in self.subscriptions[websocket]:
            if event_types:
                # Remove specific event types
                self.subscriptions[websocket][project_id].difference_update(event_types)
            else:
                # Remove all subscriptions for this project
                del self.subscriptions[websocket][project_id]

    async def broadcast(self, project_id: str, message: dict, event_type: str = None):
        """广播消息到项目"""
        if project_id not in self.active_connections:
            return
        
        dead_connections = []
        message_type = message.get("type", "")
        
        for connection in self.active_connections[project_id]:
            # If event_type is specified, only send to subscribed connections
            if event_type and connection in self.subscriptions:
                project_subs = self.subscriptions[connection].get(project_id, set())
                if event_type not in project_subs and "*" not in project_subs:
                    continue
            
            try:
                await connection.send_json(message)
            except Exception:
                dead_connections.append(connection)

        # 清理断开的连接
        for conn in dead_connections:
            self.disconnect(conn, project_id)

    async def send_personal(self, websocket: WebSocket, message: dict):
        """发送个人消息"""
        try:
            await websocket.send_json(message)
        except Exception:
            pass


manager = ConnectionManager()


@router.websocket("/ws/{project_id}")
async def websocket_endpoint(websocket: WebSocket, project_id: str):
    """WebSocket 端点"""
    # Get token from query params
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4001, reason="Missing token")
        return

    # Validate token
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        if not user_id:
            await websocket.close(code=4001, reason="Invalid token")
            return
    except Exception:
        await websocket.close(code=4001, reason="Invalid token")
        return

    await manager.connect(websocket, project_id)
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            msg_type = message.get("type")

            if msg_type == "ping":
                await manager.send_personal(websocket, {"type": "pong"})
            elif msg_type == "subscribe":
                # 订阅特定事件
                event_types = message.get("events", [])
                if isinstance(event_types, list) and event_types:
                    event_set = set(event_types)
                else:
                    event_set = {"*"}  # Subscribe to all events
                
                await manager.subscribe(websocket, project_id, event_set)
                await manager.send_personal(websocket, {
                    "type": "subscribed",
                    "events": list(event_set)
                })
            elif msg_type == "unsubscribe":
                # 取消订阅
                event_types = message.get("events", [])
                if isinstance(event_types, list) and event_types:
                    event_set = set(event_types)
                else:
                    event_set = None  # Unsubscribe from all
                
                await manager.unsubscribe(websocket, project_id, event_set)
                await manager.send_personal(websocket, {"type": "unsubscribed"})

    except WebSocketDisconnect:
        manager.disconnect(websocket, project_id)


# Helper function to broadcast task updates
async def broadcast_task_update(project_id: int, task_type: str, task_id: int, status: str, progress: int = None, message: str = None):
    """广播任务更新"""
    await manager.broadcast(
        str(project_id),
        {
            "type": "task_update",
            "data": {
                "task_type": task_type,
                "task_id": task_id,
                "status": status,
                "progress": progress,
                "message": message
            }
        },
        event_type="task_update"
    )


# Helper function to broadcast notifications
async def broadcast_notification(user_id: int, notification_type: str, title: str, message: str):
    """广播通知到用户"""
    # Note: This would need to track user -> websocket mapping
    # For now, notifications are stored in DB and fetched via API
    pass


# ========== 用户级别连接管理 ==========

class UserConnectionManager:
    """用户级别连接管理器 - 用于通知推送"""

    def __init__(self):
        # user_id -> set of websockets
        self.user_connections: Dict[int, Set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, user_id: int):
        """建立用户连接"""
        await websocket.accept()
        if user_id not in self.user_connections:
            self.user_connections[user_id] = set()
        self.user_connections[user_id].add(websocket)
        print(f"User {user_id} connected via WebSocket")

    def disconnect(self, websocket: WebSocket, user_id: int):
        """断开用户连接"""
        if user_id in self.user_connections:
            self.user_connections[user_id].discard(websocket)
            if not self.user_connections[user_id]:
                del self.user_connections[user_id]
            print(f"User {user_id} disconnected from WebSocket")

    async def send_to_user(self, user_id: int, message: dict):
        """向用户发送消息"""
        if user_id not in self.user_connections:
            return

        dead_connections = []
        for connection in self.user_connections[user_id]:
            try:
                await connection.send_json(message)
            except Exception:
                dead_connections.append(connection)

        for conn in dead_connections:
            self.disconnect(conn, user_id)

    async def broadcast_notification(
        self,
        user_id: int,
        notification_id: int,
        title: str,
        content: str,
        notification_type: str = "system",
        related_type: str = None,
        related_id: int = None,
        priority: str = None,
        context_data: dict = None,
        project_id: int = None,
        project_name: str = None,
        jump_target: dict = None,
    ):
        """广播通知给用户"""
        payload_context = dict(context_data or {})
        if jump_target and "jump_target" not in payload_context:
            payload_context["jump_target"] = jump_target

        await self.send_to_user(
            user_id,
            {
                "type": "notification",
                "data": {
                    "id": notification_id,
                    "title": title,
                    "content": content,
                    "notification_type": notification_type,
                    "related_type": related_type,
                    "related_id": related_id,
                    "priority": priority,
                    "project_id": project_id,
                    "project_name": project_name,
                    "jump_target": jump_target,
                    "context_data": payload_context,
                    "timestamp": datetime.now().isoformat()
                }
            }
        )


# 全局用户连接管理器
user_connection_manager = UserConnectionManager()


@router.websocket("/ws/notifications")
async def websocket_notifications(websocket: WebSocket):
    """通知专用 WebSocket 端点"""
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4001, reason="Missing token")
        return

    try:
        payload = decode_token(token)
        user_id = int(payload.get("sub"))
    except Exception:
        await websocket.close(code=4001, reason="Invalid token")
        return

    await user_connection_manager.connect(websocket, user_id)
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            msg_type = message.get("type")

            if msg_type == "ping":
                await user_connection_manager.send_to_user(user_id, {"type": "pong"})
            elif msg_type == "subscribe":
                # 订阅确认
                await user_connection_manager.send_to_user(user_id, {
                    "type": "subscribed",
                    "events": message.get("events", ["notification"])
                })
            elif msg_type == "unsubscribe":
                await user_connection_manager.send_to_user(user_id, {"type": "unsubscribed"})

    except WebSocketDisconnect:
        user_connection_manager.disconnect(websocket, user_id)
    except Exception as e:
        print(f"WebSocket error: {e}")
        user_connection_manager.disconnect(websocket, user_id)
