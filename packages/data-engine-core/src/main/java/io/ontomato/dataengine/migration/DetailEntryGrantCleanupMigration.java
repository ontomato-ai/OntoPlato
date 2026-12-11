package io.ontomato.dataengine.migration;

import io.ontomato.dataengine.applications.BuiltinDetailEntries;
import java.util.TreeSet;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.stereotype.Component;

/**
 * Removes standalone {@code ENTRY:ENTER} grant rows targeting detail entries that declare {@code detailOf}.
 * Standalone detail grants from prior release candidates are retired without converting them to list grants.
 */
@Component
public record DetailEntryGrantCleanupMigration(JdbcTemplate jdbc) implements DataEngineMigration {
    public static final String ID = "20261211-retire-detail-entry-grants";

    @Override
    public String id() {
        return ID;
    }

    @Override
    public void run() {
        if (!hasTable("object_policy_grant")) return;
        var detailEntries = new TreeSet<String>(BuiltinDetailEntries.all());
        if (hasTable("sys_application")) {
            detailEntries.addAll(jdbc.queryForList("""
                SELECT a.id || '/' || (u->>'id')
                FROM sys_application a
                CROSS JOIN LATERAL jsonb_array_elements(a.panel_uses) u
                WHERE a.kind IS NOT NULL
                  AND jsonb_typeof(a.panel_uses) = 'array'
                  AND nullif(btrim(u->>'id'), '') IS NOT NULL
                  AND nullif(btrim(u->>'detailOf'), '') IS NOT NULL
                """, String.class));
        }
        if (detailEntries.isEmpty()) return;
        jdbc.update("""
            DELETE FROM object_policy_grant
            WHERE target_kind = 'ENTRY'
              AND verb = 'ENTER'
              AND target_key = ANY(?)
            """, (Object) new SqlArrayValue("varchar", detailEntries.toArray(String[]::new)));
    }

    private boolean hasTable(String table) {
        return Boolean.TRUE.equals(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, table));
    }
}
