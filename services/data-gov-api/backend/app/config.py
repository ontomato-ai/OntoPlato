"""应用配置管理"""
from pydantic import ConfigDict, field_validator, model_validator
from pydantic_settings import BaseSettings
from typing import Optional, Literal

from app.services.sso_contract import DEFAULT_SSO_WENSHU_CLIENT_SECRET


class Settings(BaseSettings):
    """应用配置"""

    model_config = ConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "智能数据治理平台"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True

    # API
    API_V1_PREFIX: str = "/api/v1"

    # Security
    SECRET_KEY: str = ""
    ENCRYPTION_KEY: Optional[str] = None
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    PASSWORD_RESET_FRONTEND_BASE_URL: Optional[str] = None
    PASSWORD_RESET_TOKEN_TTL_MINUTES: int = 30
    PASSWORD_RESET_IP_LIMIT: int = 10
    PASSWORD_RESET_IP_WINDOW_MINUTES: int = 15
    PASSWORD_RESET_USER_LIMIT: int = 3
    PASSWORD_RESET_USER_WINDOW_MINUTES: int = 60
    # 密保问题找回（2026-10-19：无邮件/短信能力下的自助找回）
    SECURITY_QUESTION_CHALLENGE_TTL_MINUTES: int = 10
    SECURITY_QUESTION_MAX_ATTEMPTS: int = 5
    SECURITY_QUESTION_WINDOW_MINUTES: int = 15
    SECURITY_QUESTION_IP_LIMIT: int = 20
    SECURITY_QUESTION_IP_WINDOW_MINUTES: int = 15

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://datagov:datagov@localhost:5432/datagov"
    DATABASE_POOL_SIZE: int = 12
    # 主后端是所有同步任务读取外部库的唯一出口。多个批次并发时必须在
    # 建连接前限流，否则源库连接数被打满后会出现 Connection refused；
    # 请求级 DB session 也会在流式读取期间长期占用主库连接池。
    EXTERNAL_SOURCE_MAX_CONCURRENT_READS: int = 2
    DATABASE_MAX_OVERFLOW: int = 8
    DATABASE_ECHO: bool = False
    TEST_DATABASE_DISABLE_POOL: str = ""
    # worker 进程默认不池化（连接与事件循环绑定，跨循环复用会报
    # "attached to a different loop"，详见 app/database.py）。置 false 可强制恢复池化。
    DATABASE_POOL_DISABLED: str = ""

    # 发布校验任务失联判定：候选停在 validating 超过该秒数即视为任务已死，
    # 可重投/撤回（services/release_validation_recovery.py）。
    RELEASE_VALIDATION_STALE_SECONDS: int = 600
    RELEASE_VALIDATION_RECOVERY_INTERVAL_SECONDS: int = 120
    RELEASE_VALIDATION_RECOVERY_MAX_ATTEMPTS: int = 2

    # AI Runtime
    # Per-process limiter for local execution. Celery deployment capacity is
    # CELERY_WORKER_CONCURRENCY multiplied by the number of worker replicas.
    AI_RUNTIME_MAX_CONCURRENT_EXECUTIONS: int = 20
    # Coalesce modest text fragments to retain responsive first-text delivery.
    AI_RUNTIME_STREAM_DELTA_MAX_CHARS: int = 24
    # Persist each coalesced fragment by default; larger batches need latency validation.
    AI_RUNTIME_STREAM_EVENT_BATCH_SIZE: int = 1
    # Minimum database polling interval for stop/injection signals during streaming.
    AI_RUNTIME_STREAM_CONTROL_POLL_INTERVAL_SECONDS: float = 0.1
    # 默认走 Celery 后台 worker（ai-worker，datagov-heavy 队列），避免长耗时
    # Harness 回合占住 API 进程；仅当部署显式置为 local 时才回退进程内执行。
    AI_RUNTIME_EXECUTION_BACKEND: str = "celery"
    AI_RUNTIME_QUEUE_TIMEOUT_SECONDS: int = 1800
    AI_RUNTIME_RUN_TIMEOUT_SECONDS: int = 3600
    AI_RUNTIME_RUN_LEASE_SECONDS: int = 360
    AI_RUNTIME_MODEL_FIRST_TOKEN_TIMEOUT_SECONDS: int = 300
    AI_RUNTIME_MODEL_IDLE_TIMEOUT_SECONDS: int = 180
    AI_RUNTIME_TOOL_IDLE_TIMEOUT_SECONDS: int = 300
    # 单次模型请求超时的部署级覆盖；留空（None）= 不覆盖，按场景默认 300/60/30。
    AI_RUNTIME_MODEL_REQUEST_TIMEOUT_SECONDS: Optional[int] = None
    AI_RUNTIME_MODEL_MAX_RETRIES: int = 3
    AI_RUNTIME_MODEL_RETRY_BACKOFF_BASE_SECONDS: int = 2
    AI_RUNTIME_MODEL_RETRY_BACKOFF_MAX_SECONDS: int = 30
    AI_RUNTIME_WATCHDOG_INTERVAL_SECONDS: int = 15
    AI_RUNTIME_WORKER_HEARTBEAT_INTERVAL_SECONDS: int = 10
    AI_RUNTIME_WORKER_HEARTBEAT_TTL_SECONDS: int = 30
    # 2026-10-27 用户拍板：记忆机制暂不启用（加载/生成/写入全部下架）。
    MEMORY_ENABLED: bool = False
    # 2026-10-28：知识语义索引与「长期记忆」解耦。记忆可以继续关闭，但知识提取产出的
    # 结构化知识与原文分片必须能建索引，否则 read_knowledge(mode=search) 会静默退化成
    # 「项目没有依据」。关闭时检索返回显式降级原因（index_disabled），不伪装成空结果。
    KNOWLEDGE_INDEX_ENABLED: bool = True
    # finalize 内允许同步建立索引的分片上限。大文档超过上限的部分标记 deferred，
    # 由后续增量索引补齐；避免收尾重新变成长时间阻塞（历史 76MB/9.8 万片实测 196s）。
    KNOWLEDGE_INDEX_SYNC_MAX_CHUNKS: int = 500
    # deferred 分片的后台补齐：每批多少片、单任务最多几批（有界，避免长时间占 worker）。
    KNOWLEDGE_INDEX_BACKFILL_ENABLED: bool = True
    # 单批分片数：新表路径实测 ~44 片/s，1000 片约 23s；10 批/任务约 4 分钟。
    KNOWLEDGE_INDEX_BACKFILL_BATCH_CHUNKS: int = 1000
    KNOWLEDGE_INDEX_BACKFILL_MAX_BATCHES: int = 10
    # 原文分片向量独立表（chunk_embeddings）+ pgvector HNSW；关闭时回退 memories。
    KNOWLEDGE_CHUNK_EMBEDDINGS_ENABLED: bool = True
    # 2026-10-28：按来源的索引入口策略（full/selective/structured_only/none）。
    # 来源 metadata_json.index_policy 优先；缺省用此默认值。selective 只索引信息密度高的
    # 分片，其余保留原文并可字面检索，避免机器结构化文件把嵌入预算耗在模板/标签上。
    KNOWLEDGE_INDEX_POLICY_DEFAULT: str = "full"
    KNOWLEDGE_INDEX_SELECTIVE_MIN_SCORE: float = 0.35
    # 知识提取文档解析：不超过该总字节数仍同步解析（保持既有接口行为与测试口径）；
    # 超过则只登记占位来源并投递后台解析，Harness 首次读取资料时等待解析完成。
    KNOWLEDGE_PARSE_SYNC_MAX_BYTES: int = 8 * 1024 * 1024
    # 批量嵌入的并发批数（每批 ≤32 条，返回顺序保持不变）。真机实测文本嵌入
    # provider 的吞吐在 16~32 并发时趋于平台期（~25 片/s）；按现场 TPM 可调低。
    EMBEDDING_CONCURRENCY: int = 16
    AI_RUNTIME_SCHEMA_BOOTSTRAP_TIMEOUT_SECONDS: int = 180
    AI_RUNTIME_MODEL_WAIT_LOG_INTERVAL_SECONDS: int = 15
    AI_OBSERVABILITY_ENABLED: bool = False
    # host-agent 允许受控宿主脚本处理启停；不向 Web 容器挂 Docker socket。
    OBSERVABILITY_RUNTIME_CONTROL: Literal["static", "host-agent"] = "static"
    MLFLOW_TRACKING_URI: str = "http://mlflow:5000"
    MLFLOW_EXPERIMENT_NAME: str = "data-gov-ai-runtime"

    # Governed Python-backed ontology Function runtime.  Function versions
    # snapshot this profile, so generated code never guesses the deployment
    # Python version or third-party libraries.
    FUNCTION_CODE_RUNTIME_KEY: str = "python3.11-managed"
    FUNCTION_CODE_PREINSTALLED_PACKAGES: str = ""
    FUNCTION_CODE_NETWORK_POLICY: str = "offline"
    FUNCTION_CODE_DEPENDENCY_MODE: str = "preinstalled"
    FUNCTION_CODE_ALLOW_DYNAMIC_DEPENDENCIES: bool = False
    FUNCTION_CODE_ALLOW_UNRESTRICTED_DYNAMIC_DEPENDENCIES: bool = False
    FUNCTION_CODE_DYNAMIC_PACKAGE_ALLOWLIST: str = ""
    FUNCTION_CODE_EXECUTION_TIMEOUT_SECONDS: int = 15
    FUNCTION_CODE_MAX_OUTPUT_BYTES: int = 262144
    FUNCTION_CODE_MAX_SOURCE_BYTES: int = 100000
    # Reserved for a separately provisioned OS-level Function runner. The
    # current runtime uses a child interpreter plus AST and audit policy.
    FUNCTION_CODE_SANDBOX_IMAGE: str = ""
    FUNCTION_CODE_SANDBOX_MEMORY_LIMIT: str = "256m"
    FUNCTION_CODE_SANDBOX_CPU_LIMIT: float = 0.5

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: Optional[str] = None
    CELERY_RESULT_BACKEND: Optional[str] = None
    CELERY_TASK_DEFAULT_QUEUE: str = "datagov-heavy"
    FILE_ROW_MATERIALIZATION_QUEUE: str = "datagov-file-materialization"
    QUALITY_PROFILE_QUEUE: str = "datagov-quality-profile"
    # 文件接入流水线在独立队列/Worker 执行，避免长任务占住 API
    # 进程（FastAPI BackgroundTasks）挤垮单 Worker 的事件循环与连接池。
    # 文档知识提取流水线已停用（统一走 Harness Agent），不再有专用队列。
    FILE_ONBOARDING_QUEUE: str = "datagov-file-onboarding"
    # 三个数据管道队列默认由同一个 `data-worker` 进程消费（2026-10-08 合并，
    # 减少常驻进程数）；显式声明可覆盖，便于现场把某个队列拆回独立 Worker。
    DATA_WORKER_QUEUES: str = ""
    # A state commit can succeed just before the broker publish fails.  The
    # next governed operation may safely re-publish a still-queued task after
    # this interval; running tasks are never re-published by this setting.
    FILE_ROW_MATERIALIZATION_STALE_SECONDS: int = 300
    CELERY_WORKER_POOL: str = "prefork"
    CELERY_WORKER_CONCURRENCY: int = 24
    # data-worker（文件接入 + 行物化 + 质量画像共用进程池）的并发槽位。
    # 三个队列共享这一个池；重任务族另有准入上限（见下面两个 *_MAX_CONCURRENT），
    # 池子大小只需覆盖「上限之和 + 快路径余量」。
    DATA_WORKER_CONCURRENCY: int = 6
    DATA_WORKER_POOL: str = "prefork"
    # 重任务族的并发上限：在 Redis 里计数（services/tasks/queue_admission.py），
    # 跨 data-worker 副本全局生效；0 = 不限制。
    DATA_WORKER_FILE_ROW_MAX_CONCURRENT: int = 2
    DATA_WORKER_QUALITY_MAX_CONCURRENT: int = 1
    # 临时功能门禁：关闭后不再创建/恢复数据质量评估运行，AI 工具与
    # 定时任务模板也会同步下架；历史质量报告仍可读取。
    DATA_QUALITY_ASSESSMENT_ENABLED: bool = True
    # 准入租约 TTL 与拿不到租约时的重投退避（秒）。
    QUEUE_ADMISSION_LEASE_SECONDS: int = 120
    QUEUE_ADMISSION_RETRY_MIN_SECONDS: int = 10
    QUEUE_ADMISSION_RETRY_MAX_SECONDS: int = 60
    FILE_ROW_MATERIALIZATION_WORKER_CONCURRENCY: int = 2
    QUALITY_PROFILE_WORKER_CONCURRENCY: int = 1
    FILE_ONBOARDING_WORKER_CONCURRENCY: int = 2
    CELERY_WORKER_MAX_TASKS_PER_CHILD: int = 50
    CELERY_TASK_TERMINATION_GRACE_SECONDS: int = 60
    SCHEDULED_TASK_CONTROL_QUEUE: str = "datagov-control"
    SCHEDULED_TASK_EXECUTION_QUEUE: str = "datagov-heavy"
    SCHEDULED_TASK_DISPATCH_INTERVAL_SECONDS: int = 60
    SCHEDULED_TASK_GLOBAL_SLOTS: int = 4
    SCHEDULED_TASK_PROJECT_SLOTS: int = 1
    SCHEDULED_TASK_USER_SLOTS: int = 1
    SCHEDULED_TASK_LEASE_SECONDS: int = 180
    CDC_STREAM_NAME: str = "cdc:events"
    CDC_STREAM_MAXLEN: int = 10000
    CDC_STREAM_CONSUMER_GROUP: str = "cdc-workers"

    # CORS
    BACKEND_CORS_ORIGINS: list[str] | str = [
        "http://localhost:5173",
        "http://localhost:3000",
        "http://localhost:3002",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3002",
        "http://localhost:8080",
    ]

    @field_validator("BACKEND_CORS_ORIGINS", mode="after")
    @classmethod
    def parse_cors_origins(cls, value: list[str] | str) -> list[str]:
        """Accept JSON-style lists and comma-separated deployment values."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator(
        "CELERY_WORKER_CONCURRENCY",
        "DATA_WORKER_CONCURRENCY",
        "FILE_ROW_MATERIALIZATION_WORKER_CONCURRENCY",
        "QUALITY_PROFILE_WORKER_CONCURRENCY",
        "FILE_ONBOARDING_WORKER_CONCURRENCY",
        "FILE_ROW_MATERIALIZATION_STALE_SECONDS",
    )
    @classmethod
    def validate_worker_concurrency(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Worker concurrency must be positive")
        return value

    @field_validator(
        "DATA_WORKER_FILE_ROW_MAX_CONCURRENT",
        "DATA_WORKER_QUALITY_MAX_CONCURRENT",
        "QUEUE_ADMISSION_LEASE_SECONDS",
        "QUEUE_ADMISSION_RETRY_MIN_SECONDS",
        "QUEUE_ADMISSION_RETRY_MAX_SECONDS",
    )
    @classmethod
    def validate_queue_admission_settings(cls, value: int) -> int:
        # 上限 0 = 不限制（放行），所以这里只拒绝负数。
        if value < 0:
            raise ValueError("Queue admission settings must not be negative")
        return value

    # 授权来源：product = 产品自身授权（许可证）；platform = 由平台授权（融合部署）
    AUTHORIZATION_PROVIDER: Literal["product", "platform"] = "product"

    # Product License
    LICENSE_ADAPTER_URL: str = "http://127.0.0.1:18099"
    # remote 仅供旧部署兼容；新收敛部署使用 embedded，无授权常驻子进程。
    LICENSE_PROVIDER_MODE: Literal["remote", "embedded", "host"] = "remote"
    LICENSE_ENABLED: bool = True
    LICENSE_LOG_FILE_PATH: str = "./logs/license/license-adapter.log"
    LICENSE_DEV_MODE: bool = False
    LICENSE_CHECK_INTERVAL_SECONDS: int = 1800

    # Plugins
    ENABLED_PLUGINS: str = "builtin.product_license,builtin.dm_datasource"
    PLUGIN_STORAGE_DIR: str = "./storage/plugins"
    # 主服务自定义插件 ZIP 的单包上限；部署时可通过同名环境变量覆盖。
    MAX_PLUGIN_PACKAGE_SIZE: int = 50 * 1024 * 1024  # 50MiB
    EXTERNAL_PLUGIN_MODULE_PREFIX: str = "plugins.external"
    # 现场停用的内置数据源类型（逗号分隔，如 "mongodb,redis"）。停用后该类型既不出现在
    # 「新增数据源」下拉，也不参与同步来源判定；插件提供的连接器不受影响。
    DISABLED_DATASOURCE_TYPES: str = ""
    DATA_SYNC_SERVICE_PUBLIC_BASE_URL: str = "http://localhost:19081"
    DATA_SYNC_SERVICE_PUBLIC_UI_URL: str = "http://localhost:13081"
    DATA_SYNC_SERVICE_AUTO_ENABLE: bool = False
    # 本体管理器插件（独立部署，网关/前端分别暴露）。离线单机随主栈一起启动，默认启用。
    ONTOLOGY_MANAGER_PLUGIN_BASE_URL: str = "http://om-server:8100"
    ONTOLOGY_MANAGER_PLUGIN_UI_URL: str = "http://om-web:8080"
    ONTOLOGY_MANAGER_PLUGIN_AUTO_ENABLE: bool = False
    PLUGIN_RUNTIME_CONTEXT_BASE_URL: Optional[str] = None
    DATA_SYNC_INTERNAL_TOKEN: str = ""
    # 关系上下文（在线关系型数据源的「多表/跨跳关系」）的内部硬上限。
    # 2026-10-23 终态：不再有用户可调的 relation_context_max_*；这三个 env 只给
    # 运维在容量评估后调整平台安全边界，data-sync 不再下发每批预算。
    RELATION_CONTEXT_HARD_MAX_ROWS: int = 200_000
    RELATION_CONTEXT_HARD_MAX_BYTES: int = 256 * 1024 * 1024
    RELATION_CONTEXT_HARD_MAX_FANOUT: int = 1_000
    RELATION_CONTEXT_MAX_DRIVER_ROWS: int = 5_000
    # 单条候选读取的兜底行数（按表按 chunk 读取）：不能比批预算小太多，
    # 否则会在预算内静默少取候选行（关系缺边而不是报错）。
    RELATION_CONTEXT_MAX_CANDIDATE_ROWS_PER_QUERY: int = 1_000_000
    # Comma-separated egress allowlist for user-configured API providers.
    # Empty by default: no vendor endpoint is built into the platform.
    API_SOURCE_ALLOWED_HOSTS: str = ""
    API_SOURCE_PRIVATE_HOSTS: str = ""
    # Development-only escape hatch for an explicitly configured local HTTP
    # API provider.  Production deployments must keep this disabled and use
    # HTTPS for external business systems.
    API_SOURCE_ALLOW_INSECURE_HTTP: bool = False
    LICENSE_PLUGIN_ADMIN_USERNAME: str = "license_admin"

    @field_validator("MAX_PLUGIN_PACKAGE_SIZE")
    @classmethod
    def validate_plugin_package_size(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("MAX_PLUGIN_PACKAGE_SIZE must be positive")
        return value

    # Wenshu SSO
    SSO_WENSHU_CLIENT_ID: str = "wenshu"
    # Shared with Wenshu for HMAC-SHA256 SSO ticket creation.
    # Deployments can still override it with SSO_WENSHU_CLIENT_SECRET.
    SSO_WENSHU_CLIENT_SECRET: str = DEFAULT_SSO_WENSHU_CLIENT_SECRET
    # Existing formal deployments may explicitly retain the historical shared
    # secret until the Wenshu side is rotated in coordination.
    SSO_ALLOW_LEGACY_DEFAULT_SECRET: bool = False
    SSO_TICKET_TTL_SECONDS: int = 60
    SSO_ENTRY_CONTEXT_TTL_SECONDS: int = 1800
    SSO_CLOCK_SKEW_SECONDS: int = 300
    SSO_FRONTEND_BASE_URL: Optional[str] = None

    @model_validator(mode="after")
    def _require_explicit_secret_key(self):
        """A published build must not sign tokens with a guessable key."""

        value = str(self.SECRET_KEY or "").strip()
        if not self.DEBUG and (not value or value in {"your-secret-key-change-in-production", "change-me", "secret"}):
            raise ValueError("SECRET_KEY must be set explicitly outside DEBUG (SECRET_KEY=...)")
        return self
    @field_validator("SSO_WENSHU_CLIENT_SECRET", mode="after")
    @classmethod
    def normalize_sso_wenshu_client_secret(cls, value: str) -> str:
        """Treat empty env values as unset so compose/env files can safely leave it blank."""
        value = (value or "").strip()
        return value or DEFAULT_SSO_WENSHU_CLIENT_SECRET



    # File Upload
    UPLOAD_DIR: str = "./uploads"
    # 单次 multipart 请求的上限：受反向代理 client_max_body_size（deploy/nginx.conf 512M）约束，
    # 前端超过 8MB 的文件会自动改走分片上传，所以这个值只对「小文件直传」有实际意义。
    MAX_UPLOAD_SIZE: int = 500 * 1024 * 1024  # 500MiB
    # 分片上传的总文件上限：分片请求只有 4MB，不受代理 body 限制，真正的约束是磁盘与后续解析成本，
    # 因此与 MAX_UPLOAD_SIZE 解耦（2026-09-16 修：以前两者共用一个值，导致 >500MiB 的文件
    # 明明走的是分片上传，却在 init 阶段就被单请求上限拒掉）。默认 5GiB，可用环境变量覆盖。
    MAX_CHUNKED_UPLOAD_SIZE: int = 5 * 1024 * 1024 * 1024  # 5GiB
    FILE_STORAGE_PATH: str = "./storage"
    # Large Excel processing. These limits keep semantic inspection and row
    # persistence bounded on internal deployments without changing code.
    EXCEL_SEMANTIC_SAMPLE_ROWS: int = 2_000
    EXCEL_LARGE_FILE_BYTES: int = 20 * 1024 * 1024
    EXCEL_ROW_IMPORT_BATCH_SIZE: int = 500
    # 大文件正式行物化的分段提交粒度：每写入这么多行提交一次事务并落盘
    # 断点（0 表示禁用分段，回到单事务整批提交）。千万行级导入靠该分段
    # 避免单个长事务占用 WAL/锁，并支持任务中断后从断点续导。
    FILE_ROW_IMPORT_SEGMENT_ROWS: int = 200_000
    # 在线数据库「AI 定向抽样」护栏（2026-09-30）：只允许索引友好写法，不执行
    # TABLESAMPLE / ORDER BY RAND() 这类可能全表排序的语句。
    # - ORDER BY 下推：无 filters 收窄时，表行数超过该阈值就放弃排序（避免全表排序打源库）；
    # - 单次源库查询超时（秒）：超时降级为受控分页；
    # - 主键区间随机抽样最多做多少次索引 seek（每次 seek 取 1 行）；
    # - filter 里 in/not_in 列表的最大项数。
    SOURCE_SAMPLE_ORDER_BY_MAX_ROWS: int = 200_000
    SOURCE_SAMPLE_QUERY_TIMEOUT_SECONDS: float = 15.0
    SOURCE_RANDOM_KEY_MAX_SEEKS: int = 30
    SOURCE_FILTER_IN_MAX_ITEMS: int = 200

    @field_validator(
        "EXCEL_SEMANTIC_SAMPLE_ROWS",
        "EXCEL_LARGE_FILE_BYTES",
        "EXCEL_ROW_IMPORT_BATCH_SIZE",
        "SCHEDULED_TASK_DISPATCH_INTERVAL_SECONDS",
        "SCHEDULED_TASK_GLOBAL_SLOTS",
        "SCHEDULED_TASK_PROJECT_SLOTS",
        "SCHEDULED_TASK_USER_SLOTS",
        "SCHEDULED_TASK_LEASE_SECONDS",
        "FILE_ROW_IMPORT_SEGMENT_ROWS",
    )
    @classmethod
    def validate_excel_processing_limits(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Excel processing limits must be positive")
        return value

    # ============ 通知中心配置 ============
    # 企业微信
    WECOM_CORP_ID: Optional[str] = None
    WECOM_AGENT_ID: Optional[str] = None
    WECOM_SECRET: Optional[str] = None

    # 邮件
    EMAIL_HOST: Optional[str] = None
    EMAIL_PORT: int = 465
    EMAIL_USERNAME: Optional[str] = None
    EMAIL_PASSWORD: Optional[str] = None
    EMAIL_FROM: Optional[str] = None

settings = Settings()
