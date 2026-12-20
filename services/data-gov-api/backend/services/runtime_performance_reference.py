"""配置文件级性能参数参考目录（只读说明，供系统设置页面展示）。

这些参数无法在性能调度页面动态调整，需要在部署配置文件里修改并
重启对应服务。目录与 .codex-local-deploy/docker-compose.yml 的
environment 段保持一致；default 列是本地部署 Compose 中的默认值。
"""

from __future__ import annotations

from typing import Any

# 每个条目：
#   scope      所属分组（页面按分组折叠展示）
#   keys       环境变量键（页面以代码样式展示）
#   default    默认值（部署 Compose 中的取值）
#   restart    是否需重启对应服务生效（true=重启生效；false=即时生效/动态下发）
#   description 用途与调优建议
CONFIG_REFERENCE: list[dict[str, Any]] = [
    {
        "scope": "主服务 API（backend）",
        "keys": "DATABASE_POOL_SIZE / DATABASE_MAX_OVERFLOW",
        "default": "12 / 8",
        "restart": True,
        "description": "主数据库连接池大小与溢出上限。并发 API 请求或后台任务较多、日志频繁提示连接等待时调大；注意不要超过 PostgreSQL max_connections。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "BACKEND_WORKERS",
        "default": "2",
        "restart": True,
        "description": "API 进程的 Uvicorn worker 数。默认 2 个进程，隔离上传、轮询与普通请求；可按 CPU/内存通过 BACKEND_WORKERS 覆盖。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "AI_RUNTIME_RUN_TIMEOUT_SECONDS / AI_RUNTIME_RUN_LEASE_SECONDS",
        "default": "3600 / 360",
        "restart": True,
        "description": "AI 运行单次超时与租约时长。复杂建模/映射任务偶发超时被杀时调大，资源紧张时调小以便更快回收。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "AI_RUNTIME_STREAM_DELTA_MAX_CHARS",
        "default": "24",
        "restart": True,
        "description": "模型增量合并后写入时间线的字符上限。默认 24 字符以保持首段文本及时到达；调高前应同时检查首段和总耗时。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "AI_RUNTIME_STREAM_EVENT_BATCH_SIZE",
        "default": "1",
        "restart": True,
        "description": "连续模型增量的时间线写入批大小。默认 1 保持低首段延迟；调高可减少提交次数，但必须用真实流式问数检查等待时间和端到端结果。工具事件、等待输入和终态事件仍会立即刷新。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "AI_RUNTIME_STREAM_CONTROL_POLL_INTERVAL_SECONDS",
        "default": "0.1",
        "restart": True,
        "description": "流式运行中轮询数据库停止/注入信号的最小间隔，单位秒。降低它可缩短控制信号延迟，但会增加高并发下的数据库读请求。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "AI_RUNTIME_MODEL_FIRST_TOKEN_TIMEOUT_SECONDS / AI_RUNTIME_MODEL_IDLE_TIMEOUT_SECONDS / AI_RUNTIME_TOOL_IDLE_TIMEOUT_SECONDS",
        "default": "300 / 180 / 300",
        "restart": True,
        "description": "模型首字、空闲与工具空闲超时。模型响应慢的环境建议把首字超时调大，避免对话频繁中断。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "MAX_UPLOAD_SIZE",
        "default": "524288000（500MB）",
        "restart": True,
        "description": "单次 multipart 上传上限（受反向代理 client_max_body_size 约束）。前端对超过 8MB 的文件自动改走分片上传，因此它只约束小文件直传。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "MAX_CHUNKED_UPLOAD_SIZE",
        "default": "5368709120（5GB）",
        "restart": True,
        "description": "分片上传的单文件总上限。分片请求只有 4MB、不受代理 body 限制，真正的边界是磁盘余量与后续解析/入库耗时；数据量大时按 storage 卷余量调整。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "EXCEL_LARGE_FILE_BYTES / EXCEL_SEMANTIC_SAMPLE_ROWS",
        "default": "20MB / 2000",
        "restart": True,
        "description": "大文件识别阈值与语义抽样行数。抽样越大结构识别的类型依据越充分，但识别阶段耗时越长。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "EXCEL_ROW_IMPORT_BATCH_SIZE / FILE_ROW_IMPORT_SEGMENT_ROWS",
        "default": "500 / 200000",
        "restart": True,
        "description": "文件行导入的持久化批大小与分段提交粒度（0=关闭分段、单事务整批）。千万行级文件建议保持分段开启，分段越小越抗中断、提交次数越多。",
    },
    {
        "scope": "AI 任务 Worker（ai-worker）",
        "keys": "CELERY_WORKER_CONCURRENCY / CELERY_WORKER_POOL / CELERY_WORKER_MAX_TASKS_PER_CHILD",
        "default": "24 / prefork / 50",
        "restart": True,
        "description": "AI 重任务（对话/建模/映射）的 worker 并发、进程池与每进程最大任务数。并发越高多用户吞吐越大，但内存占用同步上升；max-tasks-per-child 用于缓解内存泄漏累积。",
    },
    {
        "scope": "AI 任务 Worker（ai-worker）",
        "keys": "AI_WORKER_DATABASE_POOL_SIZE / AI_WORKER_DATABASE_MAX_OVERFLOW",
        "default": "2 / 4",
        "restart": True,
        "description": "AI worker 的数据库连接池。worker 并发调大时同步调大，避免任务在数据库连接上排队。",
    },
    {
        "scope": "数据管道 Worker（data-worker）",
        "keys": "DATA_WORKER_CONCURRENCY / DATA_WORKER_FILE_ROW_MAX_CONCURRENT / DATA_WORKER_QUALITY_MAX_CONCURRENT",
        "default": "6 / 2 / 1",
        "restart": True,
        "description": "文件接入（datagov-file-onboarding）、大文件数据行入库（datagov-file-materialization）与质量画像（datagov-quality-profile）三个队列共用同一个进程池的槽位数，以及两个重任务族的并发上限。上限通过 Redis 租约执行（services/tasks/queue_admission.py），**跨 data-worker 副本全局生效**——加副本不会把并发上限放大，要提速请调上限本身。必须满足「池子 > 数据行入库上限 + 质量画像上限」，池子留出的余量给用户可见的文件解析与轻量任务；不满足时启动日志会打 data_worker_capacity_misconfigured 告警。实测（2026-10-08，本地栈 pool=8/3/3）：5 个项目并发上传时解析侧并发 5、数据行入库被压到 3 并发，物化阶段总耗时 8.3s；质量画像打满（3 并发）时新文件接入仍在 3.5s 完成。内存：跑过导入的子进程常驻约 400MB（master ~140MB），宿主内存紧张时优先调小池子，其次按需降低 max-tasks-per-child 让胖进程更早回收；质量画像全表排序/哈希还吃 PostgreSQL 临时文件（见 POSTGRES_TEMP_FILE_LIMIT），两族上限设为 0 表示不限制。",
    },
    {
        "scope": "AI 执行链观测（mlflow）",
        "keys": "MLFLOW_SERVER_WORKERS / MLFLOW_SERVER_ENABLE_JOB_EXECUTION",
        "default": "1 / false",
        "restart": True,
        "description": "MLflow 请求进程数与异步作业子系统开关。平台只写 span、读 trace，不使用 MLflow 的 job（huey）消费者；关掉作业子系统实测省约 1.6GB RSS。需要在 MLflow UI 内手工删除 trace 等异步作业时再改回 true。",
    },
    {
        "scope": "定时策略调度（scheduled-control-worker）",
        "keys": "SCHEDULED_TASK_GLOBAL_SLOTS / SCHEDULED_TASK_PROJECT_SLOTS / SCHEDULED_TASK_USER_SLOTS / SCHEDULED_TASK_LEASE_SECONDS",
        "default": "4 / 1 / 1 / 180",
        "restart": True,
        "description": "定时任务全局/项目/用户三级槽位与租约时长。防止多用户定时任务互相挤占；租约用于识别失联任务并重新调度。",
    },
    {
        "scope": "主服务 API（backend）",
        "keys": "RELATION_CONTEXT_HARD_MAX_ROWS / RELATION_CONTEXT_HARD_MAX_BYTES / RELATION_CONTEXT_HARD_MAX_FANOUT",
        "default": "200000 / 268435456 / 1000",
        "restart": True,
        "description": "整批校验保留行数、字节和扇出保护。正式同步逐页输出，投影关系和 API 辅助来源的候选索引超过内存水位时临时落盘。源修订不符或取值路径异常会单独报告。",
    },
    {
        "scope": "数据同步服务（data-sync-backend）",
        "keys": "DATA_SYNC_SOURCE_STATEMENT_TIMEOUT_SECONDS / DATA_SYNC_SOURCE_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS / DATA_SYNC_SOURCE_LOCK_TIMEOUT_SECONDS / DATA_SYNC_SOURCE_READ_MAX_RETRIES / DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS",
        "default": "7200 / 600 / 5 / 5 / 1.0",
        "restart": True,
        "description": "源读会话的语句/空闲/锁超时，以及外部分页与关系流读取遇到连接拒连、断连、5xx/429 时的重试次数与指数退避基线。",
    },
    {
        "scope": "数据同步服务（data-sync-backend）",
        "keys": "DATA_SYNC_CONTROL_STATEMENT_TIMEOUT_SECONDS / DATA_SYNC_CONTROL_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS / DATA_SYNC_CONTROL_TEMP_FILE_LIMIT_KB",
        "default": "7200 / 1800 / -1（不限制）",
        "restart": True,
        "description": "控制库会话边界。控制库承载管道暂存/检查点，大写入阶段建议不限制临时文件。",
    },
    {
        "scope": "数据同步服务（data-sync-backend）",
        "keys": "M3_WRITE_MAX_BATCH_ROWS",
        "default": "1000",
        "restart": True,
        "description": "M3 目标单请求行数信封。M3 单请求超过千条会超时，平台内部自动按 100 行批写入，不要求用户配置。",
    },
    {
        "scope": "数据同步服务（data-sync-backend）",
        "keys": "MQL_EXPORT_ROOT_QUOTA_BYTES / MQL_EXPORT_MIN_FREE_BYTES / MQL_EXPORT_MAX_MQL_BYTES / MQL_EXPORT_MAX_ARCHIVE_BYTES",
        "default": "500GB / 10GB / 100GB / 100GB",
        "restart": True,
        "description": "MQL 导出配额：导出目录总配额、最小保留空间、单文件与归档包大小上限，以及失败/完成产物的保留时长（TTL）。",
    },
    {
        "scope": "数据同步服务（data-sync-backend）",
        "keys": "DATA_SYNC_STAGING_CLEANUP_INTERVAL_SECONDS / DATA_SYNC_STAGING_FAILED_TTL_SECONDS",
        "default": "300 / 86400",
        "restart": True,
        "description": "管道暂存清理周期与失败批次保留时长。磁盘紧张时缩短清理周期与失败保留时长。",
    },
    {
        "scope": "PostgreSQL（postgres）",
        "keys": "POSTGRES_TEMP_FILE_LIMIT",
        "default": "64GB",
        "restart": True,
        "description": "排序/哈希操作可用的临时文件总量。大表质量画像、大导入排序超过该值会报 temporary file size exceeds 错误，按数据集规模上调（本部署 2026-10-15 起调到 64GB）。",
    },
    {
        "scope": "容器资源限制（Compose）",
        "keys": "DATA_SYNC_BACKEND_MEMORY_LIMIT / DATA_SYNC_BACKEND_CPU_LIMIT / DATA_SYNC_BACKEND_PIDS_LIMIT",
        "default": "12g / 8.0 / 1024",
        "restart": True,
        "description": "数据同步服务的容器内存/CPU/进程数上限。同步管道是内存与 CPU 大户，扩容器资源比堆高并发参数更优先；百万级口径下建议宿主内存 ≥ 32GB。",
    },
]


def config_reference_payload() -> list[dict[str, Any]]:
    return [dict(item) for item in CONFIG_REFERENCE]


__all__ = ["CONFIG_REFERENCE", "config_reference_payload"]
