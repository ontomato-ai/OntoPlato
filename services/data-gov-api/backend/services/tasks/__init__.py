"""任务队列服务包（Phase C / PC-02）"""

# 中文注释：对外导出任务队列服务单例，供 API 层调用
from services.tasks.task_queue_service import task_queue_service

__all__ = ["task_queue_service"]
