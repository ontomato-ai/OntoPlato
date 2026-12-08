def test_data_sync_settings_separate_control_and_source_databases(monkeypatch):
    monkeypatch.setenv("DATA_SYNC_DATABASE_URL", "postgresql://control/database")
    monkeypatch.setenv("DATA_SYNC_SOURCE_DATABASE_URL", "postgresql://reader/source")

    from app.config import Settings

    configured = Settings(_env_file=None)

    assert configured.DATA_SYNC_DATABASE_URL == "postgresql://control/database"
    assert configured.DATA_SYNC_SOURCE_DATABASE_URL == "postgresql://reader/source"
    # 2026-10-15：客户现场为"几百万条数据要同步"，容量口径整体上调（见 config.py 注释）。
    # 三处一致：本文件默认值、deploy/.env.example、deploy/docker-compose.yml 的 `${X:-默认}`。
    assert configured.DATA_SYNC_SOURCE_DATABASE_POOL_SIZE == 16
    assert configured.DATA_SYNC_SOURCE_STATEMENT_TIMEOUT_SECONDS == 7_200
    assert configured.DATA_SYNC_SOURCE_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS == 600
    assert configured.DATA_SYNC_SOURCE_LOCK_TIMEOUT_SECONDS == 5
    assert configured.DATA_SYNC_SOURCE_READ_MAX_RETRIES == 12
    assert configured.DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS == 2.0
    assert configured.DATA_SYNC_CONTROL_STATEMENT_TIMEOUT_SECONDS == 7_200
    assert configured.DATA_SYNC_CONTROL_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS == 1_800
    assert configured.DATA_SYNC_CONTROL_TEMP_FILE_LIMIT_KB == -1
    assert configured.DATA_SYNC_EXPORT_ROOT == "./storage/exports"
    assert configured.MANUAL_EXPORT_CONCURRENCY == 16
    assert configured.RELEASE_WORKER_CONCURRENCY == 16
    assert configured.DATA_SYNC_PIPELINE_MAX_CONCURRENT_RUNS == 8
    assert configured.DATA_SYNC_STAGING_CLEANUP_INTERVAL_SECONDS == 300
    assert configured.DATA_SYNC_STAGING_FAILED_TTL_SECONDS == 86_400
    assert configured.DATA_SYNC_STAGING_CLEANUP_BATCH_SIZE == 100
    assert configured.MQL_EXPORT_MAX_MQL_BYTES == 100 * 1024 * 1024 * 1024
    assert configured.MQL_EXPORT_MAX_ARCHIVE_BYTES == 100 * 1024 * 1024 * 1024
    assert configured.MQL_EXPORT_MIN_FREE_BYTES == 10 * 1024 * 1024 * 1024
    assert configured.MQL_EXPORT_ROOT_QUOTA_BYTES == 500 * 1024 * 1024 * 1024
    assert configured.MQL_EXPORT_MAX_WORKER_CONCURRENCY == 16
    assert configured.DATA_SYNC_STREAMING_OBJECT_FLUSH is False
    # M3 目标侧的单请求信封保持不变（真实 M3 单请求超千条会超时，属于目标系统约束）。
    assert configured.M3_WRITE_MAX_BATCH_ROWS == 1_000
    assert configured.M3_WRITE_MAX_CONCURRENCY == 8
    assert configured.M3_WRITE_MAX_INFLIGHT_ROWS == 2_000


def test_pipeline_checkpoint_row_key_is_declared_nullable():
    from app.migrations import EXPECTED_NULLABLE_COLUMNS

    assert "last_row_key" in EXPECTED_NULLABLE_COLUMNS["pipeline_checkpoints"]


def test_removed_user_facing_relation_budget_keys_are_not_settings():
    from app.config import Settings

    configured = Settings(_env_file=None)
    # 这些已经由终态流式页/字节护栏取代，不能再出现在 Settings 里被误认为可调。
    for key in (
        "DATA_SYNC_RELATION_MAX_CONTEXT_ROWS_PER_BATCH",
        "DATA_SYNC_RELATION_MAX_CONTEXT_BYTES_PER_BATCH",
        "DATA_SYNC_RELATION_MAX_FANOUT_PER_ROW",
    ):
        assert not hasattr(configured, key), key



