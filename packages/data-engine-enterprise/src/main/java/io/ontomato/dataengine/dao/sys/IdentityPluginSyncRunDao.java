package io.ontomato.dataengine.dao.sys;

import java.util.List;
import java.util.Optional;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.SyncRunRecord;
import jakarta.annotation.PostConstruct;

/**
 * 身份插件目录同步（含只读预检与正式同步）运行台账持久化 DAO。
 * 仅记录统计摘要与非敏感错误信息，绝不落库任何密钥、密码或令牌。
 */
@Repository
public class IdentityPluginSyncRunDao {

    public static final String TABLE = "sys_identity_plugin_sync_run";

    private static final RowMapper<SyncRunRecord> ROW_MAPPER = (rs, rowNum) -> new SyncRunRecord(
            rs.getString("run_id"),
            rs.getString("plugin_id"),
            rs.getString("mode"),
            rs.getString("trigger_source"),
            rs.getString("triggered_by"),
            rs.getString("snapshot_id"),
            rs.getString("status"),
            rs.getLong("started_at"),
            rs.getLong("finished_at"),
            rs.getString("summary_json"),
            rs.getString("error_code"),
            rs.getString("error_message"));

    private final JdbcTemplate jdbc;

    public IdentityPluginSyncRunDao(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @PostConstruct
    public void createTable() {
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + TABLE + " ("
                + "run_id VARCHAR(64) PRIMARY KEY, "
                + "plugin_id VARCHAR(64) NOT NULL, "
                + "mode VARCHAR(16) NOT NULL, "
                + "trigger_source VARCHAR(32) NOT NULL, "
                + "triggered_by VARCHAR(128), "
                + "snapshot_id VARCHAR(128), "
                + "status VARCHAR(16) NOT NULL, "
                + "started_at BIGINT NOT NULL, "
                + "finished_at BIGINT NOT NULL, "
                + "summary_json TEXT NOT NULL, "
                + "error_code VARCHAR(64), "
                + "error_message TEXT)");
        jdbc.execute("CREATE INDEX IF NOT EXISTS idx_identity_plugin_sync_run_plugin_time "
                + "ON " + TABLE + " (plugin_id, started_at DESC)");
    }

    public void save(SyncRunRecord record) {
        jdbc.update("INSERT INTO " + TABLE
                        + " (run_id, plugin_id, mode, trigger_source, triggered_by, snapshot_id, status,"
                        + " started_at, finished_at, summary_json, error_code, error_message)"
                        + " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                record.runId(),
                record.pluginId(),
                record.mode(),
                record.triggerSource(),
                record.triggeredBy(),
                record.snapshotId(),
                record.status(),
                record.startedAtEpochMs(),
                record.finishedAtEpochMs(),
                record.summaryJson(),
                record.errorCode(),
                record.errorMessage());
    }

    public List<SyncRunRecord> findRecentByPlugin(String pluginId, int limit) {
        int safeLimit = Math.max(1, Math.min(limit, 100));
        return jdbc.query("SELECT run_id, plugin_id, mode, trigger_source, triggered_by, snapshot_id, status,"
                        + " started_at, finished_at, summary_json, error_code, error_message"
                        + " FROM " + TABLE
                        + " WHERE plugin_id = ? ORDER BY started_at DESC, run_id DESC LIMIT ?",
                ROW_MAPPER, pluginId, safeLimit);
    }

    public Optional<SyncRunRecord> findLatestByPlugin(String pluginId) {
        List<SyncRunRecord> list = findRecentByPlugin(pluginId, 1);
        return list.isEmpty() ? Optional.empty() : Optional.of(list.getFirst());
    }
}
