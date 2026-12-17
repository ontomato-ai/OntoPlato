"""通知工作器 - 后台异步处理通知队列"""
import asyncio
import json
from datetime import datetime
from app.log_config import get_logger
from app.config import settings

logger = get_logger(__name__)


class NotificationWorker:
    """通知队列处理器"""

    def __init__(self):
        self.queue_name = "notifications:queue"
        self.running = False
        self.handlers = {}
        self.retry_counts = {}  # notification_id -> retry_count

    def register_handler(self, channel: str, handler):
        """注册渠道处理器"""
        self.handlers[channel] = handler
        logger.info(f"Registered handler for channel: {channel}")

    async def start(self):
        """启动工作器"""
        try:
            import redis.asyncio as redis
            r = redis.from_url(settings.REDIS_URL)
            self.redis_client = r

            self.running = True
            logger.info("Notification worker started")

            while self.running:
                try:
                    # 从队列中获取消息
                    message = await r.brpop(self.queue_name, timeout=5)
                    if message:
                        _, data = message
                        await self.process_message(json.loads(data))
                except asyncio.CancelledError:
                    logger.info("Worker cancelled")
                    break
                except Exception as e:
                    logger.exception(f"Worker error: {e}")
                    await asyncio.sleep(1)

        except ImportError:
            logger.warning("Redis not available, worker will not process queue")
            self.running = False

    async def process_message(self, data: dict):
        """处理单条通知消息"""
        try:
            notification_id = data.get('notification_id')
            event_data = data.get('event', {})
            channel = data.get('channel', 'in_app')
            handler = self.handlers.get(channel)

            if not handler:
                logger.warning(f"No handler for channel: {channel}")
                return

            # 调用渠道处理器发送通知
            success = await handler.send(
                user_id=event_data.get('user_id'),
                title=event_data.get('title'),
                content=event_data.get('message'),
                context_data=event_data.get('context_data'),
                priority=event_data.get('priority'),
                event_type=event_data.get('event_type')
            )

            if success:
                logger.info(f"Notification {notification_id} sent via {channel}")
                # 更新数据库状态
                await self._update_notification_status(notification_id, 'delivered')
            else:
                logger.error(f"Failed to send notification {notification_id} via {channel}")
                # 处理失败
                await self.handle_failure(data)

        except Exception as e:
            logger.exception(f"Failed to process notification: {e}")

    async def _update_notification_status(self, notification_id: int, status: str):
        """更新通知状态"""
        try:
            from sqlalchemy.ext.asyncio import AsyncSession
            from sqlalchemy import select, update
            from app.database import AsyncSessionLocal
            from app.models import Notification

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Notification)
                    .where(Notification.id == notification_id)
                    .values(
                        status=status,
                        delivered_at=datetime.now() if status == 'delivered' else None
                    )
                )
                await db.commit()

        except Exception as e:
            logger.warning(f"Failed to update notification status: {e}")

    async def handle_failure(self, data: dict):
        """处理发送失败"""
        try:
            notification_id = data.get('notification_id')
            retry_count = self.retry_counts.get(notification_id, 0)

            if retry_count < 3:
                # 指数退避重试
                delay = 2 ** retry_count
                logger.info(f"Retrying notification {notification_id}, attempt {retry_count + 1}, delay {delay}s")
                await asyncio.sleep(delay)

                self.retry_counts[notification_id] = retry_count + 1

                # 重新入队
                if hasattr(self, 'redis_client'):
                    await self.redis_client.lpush(self.queue_name, json.dumps(data))
            else:
                # 记录失败日志
                logger.error(f"Notification {notification_id} failed after {retry_count} retries")
                self.retry_counts.pop(notification_id, None)

                # 更新数据库状态为失败
                await self._update_notification_status(notification_id, 'failed')
                await self._update_notification_error(
                    notification_id,
                    f"Failed after {retry_count} retry attempts"
                )

        except Exception as e:
            logger.exception(f"Failed to handle failure: {e}")

    async def _update_notification_error(self, notification_id: int, error_message: str):
        """更新通知错误信息"""
        try:
            from sqlalchemy.ext.asyncio import AsyncSession
            from sqlalchemy import select, update
            from app.database import AsyncSessionLocal
            from app.models import Notification

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Notification)
                    .where(Notification.id == notification_id)
                    .values(
                        status='failed',
                        error_message=error_message
                    )
                )
                await db.commit()

        except Exception as e:
            logger.warning(f"Failed to update notification error: {e}")

    def stop(self):
        """停止工作器"""
        self.running = False
        logger.info("Notification worker stopped")


async def run_worker():
    """运行工作器"""
    try:
        from services.notifications.channels.in_app import InAppHandler
        from services.notifications.channels.wecom import WeComHandler
        from services.notifications.channels.email import EmailHandler

        worker = NotificationWorker()

        # 注册处理器
        worker.register_handler('in_app', InAppHandler())
        worker.register_handler('wecom', WeComHandler())
        worker.register_handler('email', EmailHandler())

        await worker.start()

    except Exception as e:
        logger.exception(f"Failed to run worker: {e}")


def main():
    """命令行入口"""
    import sys
    print("Starting notification worker...")
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
