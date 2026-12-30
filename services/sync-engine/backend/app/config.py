"""Data-sync service configuration."""

from pydantic import ConfigDict
from pydantic_settings import BaseSettings
from typing import Literal


class Settings(BaseSettings):
    model_config = ConfigDict(
        env_file=("../../backend/.env", "../backend/.env", "backend/.env", ".env"),
        case_sensitive=True,
        extra="ignore",
    )

    DATA_SYNC_SERVICE_NAME: str = "Data Sync Service"
    # 旧主服务尚未支持血缘契约时可临时关闭，继续使用发布候选兼容链路。
    DATA_SYNC_LINEAGE_EXECUTION: bool = True
    # 独立部署显式使用已导入事实；上游不可达时不能偷偷回退旧缓存。
    # 独立管理员访问密钥与服务间密钥分开；不会把内部签名密钥发给浏览器。
    # 融合部署只有宿主模式；保留字段是为了拒绝旧部署里的 offline 配置。
    DATA_SYNC_CONTEXT_MODE: Literal["host"] = "host"
    DATA_SYNC_STANDALONE_ACCESS_TOKEN: str = ""
    PUBLIC_BASE_URL: str = "http://localhost:19081"
    PUBLIC_UI_URL: str = "http://localhost:13081"
    DATA_SYNC_DATABASE_URL: str = "postgresql://datagov:datagov@localhost:5432/datagov"
    DATA_SYNC_DB_SCHEMA: str = "data_sync"
    DATA_SYNC_CONTROL_STATEMENT_TIMEOUT_SECONDS: int = 7_200
    DATA_SYNC_CONTROL_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS: int = 1_800
    # -1 leaves temp_file_limit under PostgreSQL/deployment ownership.
    DATA_SYNC_CONTROL_TEMP_FILE_LIMIT_KB: int = -1
    DATA_SYNC_SOURCE_DATABASE_URL: str = ""
    # Shared OntoPlato PostgreSQL URL used to auto-read the domain data source for sync targets
    PLATFORM_DATABASE_URL: str = ""
    # 2026-10-15：百万级源表的整表扫描/分页读取需要更多并发连接与更长语句预算，
    # 旧的 4 连接 / 900 秒会在长扫描中途被 statement_timeout 掐断。
    DATA_SYNC_SOURCE_DATABASE_POOL_SIZE: int = 16
    DATA_SYNC_SOURCE_STATEMENT_TIMEOUT_SECONDS: int = 7_200
    DATA_SYNC_SOURCE_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS: int = 600
    DATA_SYNC_SOURCE_LOCK_TIMEOUT_SECONDS: int = 5
    # 外部数据源分页读取/关系流读取的瞬态失败重试（连接拒连、断连、5xx/429）。
    # 现场后端滚动重启/网络抖动时，5 次×指数退避（约15秒）不足以跨过恢复窗口。
    # 12 次×2秒退避（单次封顶30秒，总计约4分钟）覆盖常见的进程重启与短时断网；
    # 仍可通过环境变量下调，避免对明确的永久故障做无意义等待。
    DATA_SYNC_SOURCE_READ_MAX_RETRIES: int = 12
    DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS: float = 2.0
    # 用户 2026-10-21：以下存储路径是**相对当前工作目录**解析的；docker-entrypoint.sh
    # 必须用同一规则创建/授权应用真正会写的目录。改这里或改 compose 的 working_dir 时两边要同步，
    # 否则会出现"入口脚本准备 /app/storage、应用却写 bind mount 里的 ./storage"→
    # PermissionError → 目标插件接口持续 500（线上 v4 source-deploy 已踩过）。
    DATA_SYNC_EXPORT_ROOT: str = "./storage/exports"
    TARGET_PLUGIN_STATE_PATH: str = "./storage/target_plugins/state.json"
    TARGET_PLUGIN_EXTERNAL_ROOT: str = "./storage/target_plugins/external"
    BACKEND_CORS_ORIGINS: str = "http://localhost:13081,http://localhost:3002,http://localhost:13003"
    PLUGIN_DRIVER_ROOTS: str = "backend/plugins,data-sync-service/backend/plugins"
    SECRET_KEY: str = "your-secret-key-change-in-production"
    HOST_PLATFORM_API_BASE: str = "http://localhost:18181/api"
    MAIN_BACKEND_API_BASE: str = "http://backend:8080/api/v1"
    DATA_SYNC_INTERNAL_TOKEN: str = ""
    GEWU_NATIVE_PROJECT_ID: int = 0
    GEWU_NATIVE_ISOLATED_JDBC_URL: str = ""
    # Outbound API source guardrails.  The main service should issue a grant
    # whose host is already approved; these limits remain enforced at the data
    # plane in case a grant or DNS answer is malformed.
    # Comma-separated egress allowlist for user-configured API providers.
    # Empty by default: deployments must explicitly approve their endpoints.
    API_SOURCE_ALLOWED_HOSTS: str = ""
    API_SOURCE_PRIVATE_HOSTS: str = ""
    # 明文 HTTP API 源的显式开发开关。**必须与控制面同口径**：平台侧
    # `services/api_sources/*` 与连接器都受同一个 env 控制，compose 也已把它传给
    # data-sync 容器；此前数据面**无条件**要求 https，导致「能接入、能建模、能发布，
    # 但同步期必失败」（真机批次 5344：source access grant requires an HTTPS base URL）。
    API_SOURCE_ALLOW_INSECURE_HTTP: bool = False
    API_SOURCE_MAX_RESPONSE_BYTES: int = 10 * 1024 * 1024
    API_SOURCE_CONNECT_TIMEOUT_SECONDS: float = 10.0
    API_SOURCE_READ_TIMEOUT_SECONDS: float = 60.0
    API_SOURCE_MAX_RETRIES: int = 3
    API_SOURCE_RETRY_BACKOFF_SECONDS: float = 0.5
    API_SOURCE_MAX_PAGES_PER_SCAN: int = 10_000
    REDIS_URL: str = ""
    RELEASE_WORKER_POLL_SECONDS: float = 0.5
    ONN_EXECUTION_CONCURRENCY: int = 2
    # 目标索引维护是独立后台链路：同一目标由队列主键串行化，不同目标可并行。
    # 并发过高会和目标库的写入/查询抢资源，默认只开两条。
    INDEX_MAINTENANCE_CONCURRENCY: int = 2
    INDEX_MAINTENANCE_POLL_SECONDS: float = 5.0
    # 2026-10-15（客户现场为"几百万条数据要同步"）：默认值整体上调到高容量口径。
    # 口径三处必须一致：本文件、deploy/.env.example、deploy/docker-compose.yml 的
    # `${X:-默认}`；升级器另有"旧默认→新默认"的受控提升（只提升仍等于旧默认值的键）。
    RELEASE_WORKER_CONCURRENCY: int = 16
    MANUAL_EXPORT_CONCURRENCY: int = 16
    # All release, ONN and manual-export entrypoints share this process-wide
    # gate.  Keep it below the sum of their individual worker pools so one
    # process cannot multiply source/control/target connections without bound.
    DATA_SYNC_PIPELINE_MAX_CONCURRENT_RUNS: int = 8
    # 单次同步不设累计行数/字节硬预算；峰值由平台内部自适应批次/关系页控制。
    # 关系上下文请求/页大小、源批次字节、目标批大小不再暴露给用户配置。
    # 默认开启依赖就绪后的流水写入。单来源的普通对象可以按微批提交；
    # 多来源、基数约束、端点和变更对账由执行器决定何时具备写入条件。
    # 运维急停开关不影响冻结计划和用户选择的同步范围。
    DATA_SYNC_STREAMING_OBJECT_FLUSH: bool = True
    DATA_SYNC_STAGING_CLEANUP_INTERVAL_SECONDS: int = 300
    DATA_SYNC_STAGING_FAILED_TTL_SECONDS: int = 86_400
    DATA_SYNC_STAGING_CLEANUP_BATCH_SIZE: int = 100
    RUNTIME_CONTEXT_EXECUTION_TIMEOUT_SECONDS: float = 7200.0
    M3_DEFAULT_ENDPOINT: str = ""
    M3_DEFAULT_COMPANY: str = ""
    M3_DEFAULT_USERNAME: str = ""
    M3_DEFAULT_PASSWORD: str = ""
    LLM_STRUCTURING_AUTO_MIN_CONCURRENCY: int = 2
    LLM_STRUCTURING_AUTO_MAX_CONCURRENCY: int = 8
    M3_STREAMING_REQUEST_TIMEOUT_SECONDS: float = 300.0
    M3_WRITE_CONCURRENCY: int = 8
    # M3 单请求写入上千条关系时会在服务端超时，保留并发并缩小单批规模。
    M3_WRITE_BATCH_ROWS: int = 100
    # Hard envelopes for target overrides. The M3 sink consumes these values
    # to prevent batch-size and parallelism multiplication from allocating an
    # unbounded statement list or request body.
    M3_WRITE_MAX_BATCH_ROWS: int = 1_000
    M3_WRITE_MAX_CONCURRENCY: int = 8
    M3_WRITE_MAX_INFLIGHT_ROWS: int = 2_000
    # Relation verification must stay bounded: exact sample reads are issued
    # concurrently instead of scanning an entire source class wildcard.
    M3_RELATION_VERIFY_CONCURRENCY: int = 4
    M3_RELATION_VERIFY_REQUEST_TIMEOUT_SECONDS: float = 30.0
    # 结构发布「建类」阶段的有界并发（2026-10-21 用户拍板：不能全部一起，一次 5~10 个）。
    # 远端 M3 单条建类约 2~5 秒；批内并发 + keep-alive 连接可显著缩短首次全量结构同步。
    # 运行期会夹在 1~20。
    M3_STRUCTURE_CLASS_CONCURRENCY: int = 5
    # MQL file-export guardrails.  Zero disables a byte quota; the defaults
    # leave a finite safety margin for the local Docker volume while allowing
    # ordinary publication exports to complete.
    # 2026-10-15：百万级数据的导出制品会到几十 GB，旧默认（10/20GB、2GB 剩余空间）
    # 会在大导出中途失败；统一放宽到 500GB 目录配额 / 100GB 单件上限 / 10GB 最小剩余。
    MQL_EXPORT_ROOT_QUOTA_BYTES: int = 500 * 1024 * 1024 * 1024
    MQL_EXPORT_MIN_FREE_BYTES: int = 10 * 1024 * 1024 * 1024
    MQL_EXPORT_MAX_MQL_BYTES: int = 100 * 1024 * 1024 * 1024
    MQL_EXPORT_MAX_ARCHIVE_BYTES: int = 100 * 1024 * 1024 * 1024
    MQL_EXPORT_COMPLETED_TTL_SECONDS: int = 7 * 24 * 60 * 60
    MQL_EXPORT_FAILED_TTL_SECONDS: int = 24 * 60 * 60
    MQL_EXPORT_CLEANUP_INTERVAL_SECONDS: int = 60
    MQL_EXPORT_MAX_WORKER_CONCURRENCY: int = 16
    MQL_EXPORT_ARCHIVE_LOCK_TIMEOUT_SECONDS: float = 30.0
    # 直通流式 MQL 导出（跳过 PostgreSQL staging 往返，有界内存 + 超限回退）。
    # 默认关闭：实测 93 万对象 + 550 万关系时，内存暂存把每条关系存成含
    # identity_hash 的 Python dict，内存 >3GB 触发容器 OOM，且逐条 dict 构建
    # 反而比 PostgreSQL COPY 慢（collect 阶段约 2x 慢于 staging 源准备）。要
    # 重新启用需先把关系改为紧凑存储（分组 + intern 字符串 + 去除 identity_hash）。
    MQL_EXPORT_STREAM_DIRECT: bool = False
    MQL_EXPORT_STREAM_MAX_SOURCE_ROWS: int = 50_000_000
    MQL_EXPORT_STREAM_MAX_OBJECTS: int = 20_000_000
    MQL_EXPORT_STREAM_MAX_RELATIONS: int = 100_000_000


settings = Settings()


__all__ = ["Settings", "settings"]

