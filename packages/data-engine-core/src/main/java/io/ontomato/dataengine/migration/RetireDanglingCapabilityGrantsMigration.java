package io.ontomato.dataengine.migration;

import io.ontomato.dataengine.bean.function.Function;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * One-shot cleanup converging legacy dangling capability grants left by historical deletions
 * before capability owners began retiring object grants in the same transaction.
 */
@Slf4j
@Component
public record RetireDanglingCapabilityGrantsMigration(JdbcTemplate jdbc) implements DataEngineMigration {
    public static final String ID = "20261214-retire-dangling-capability-grants";

    @Override
    public String id() {
        return ID;
    }

    @Override
    public void run() {
        if (!hasTable("object_policy_grant")) return;

        // Application entry grants are owned and retired by the application catalogue.
        int removed = 0;
        removed += retireMissing("ACTION", "action",
                "SELECT 1 FROM action a WHERE a.domain_id = g.domain_id AND a.id = g.target_key");
        removed += retireMissing("METRIC", "metric_view",
                "SELECT 1 FROM metric_view m WHERE m.scope = 'domain' AND m.domain_id = g.domain_id AND m.id = g.target_key");
        removed += retireMissing("READ_FUNCTION", "function",
                "SELECT 1 FROM function f WHERE f.scope = 'domain' AND f.domain_id = g.domain_id AND f.id = g.target_key AND f.operation = '"
                        + Function.OPERATION_READ + "'");
        removed += retireMissing("WRITE_FUNCTION", "function",
                "SELECT 1 FROM function f WHERE f.scope = 'domain' AND f.domain_id = g.domain_id AND f.id = g.target_key AND f.operation = '"
                        + Function.OPERATION_WRITE + "'");
        removed += retireMissing("WORKFLOW", "workflow",
                "SELECT 1 FROM workflow w WHERE w.domain_id = g.domain_id AND w.id = g.target_key");
        removed += retireMissing("TRIGGER", "trigger_def",
                "SELECT 1 FROM trigger_def t WHERE t.domain_id = g.domain_id AND t.id = g.target_key");

        if (removed > 0) {
            log.info("Retired {} dangling capability grant(s) from object_policy_grant", removed);
        }
    }

    private int retireMissing(String targetKind, String sourceTable, String existsQuery) {
        if (!hasTable(sourceTable)) return 0;
        int count = jdbc.update("""
                DELETE FROM object_policy_grant g
                WHERE g.target_kind = ?
                  AND g.target_key <> '' AND g.target_key <> '*'
                  AND NOT EXISTS (%s)
                """.formatted(existsQuery), targetKind);
        if (count > 0) {
            log.info("Retired {} dangling {} grant(s) with no matching row in {}", count, targetKind, sourceTable);
        }
        return count;
    }

    private boolean hasTable(String table) {
        return Boolean.TRUE.equals(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, table));
    }
}
