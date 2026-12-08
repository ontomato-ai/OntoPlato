package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.migration.DataEngineMigration;
import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * Backfills the canonical v2 graph definition on existing Episteme document ingestion workflows
 * created when {@link EpistemeWorkflow} wrote only legacy steps.
 */
@Component
public record EpistemeWorkflowDefinitionMigration(JdbcTemplate jdbc) implements DataEngineMigration {
    @Override
    public String id() {
        return "20261209-episteme-workflow-v2-definition";
    }

    @Override
    public void run() {
        if (!hasColumn("workflow", "definition") || !hasColumn("workflow_version", "definition")) {
            return;
        }
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT id, domain_id, version, name, steps, definition FROM workflow "
                        + "WHERE name IN ('Episteme ingestion', '致知文档入库')");
        for (Map<String, Object> row : rows) {
            String id = asString(row.get("id"));
            String domainId = asString(row.get("domain_id"));
            if (id == null || domainId == null || !EpistemeWorkflow.id(domainId).equals(id)) {
                continue;
            }
            String roleCode = resolveRoleCode(domainId, asString(row.get("steps")));
            if (roleCode == null || roleCode.isBlank()) {
                continue;
            }
            List<String> actionIds = EpistemeWorkflow.ingestionActionIds(domainId);
            JSONObject canonical = EpistemeWorkflow.ingestionDefinition(domainId, roleCode);
            String canonicalJson = JSON.toJSONString(canonical);
            String projectedStepsJson = JSON.toJSONString(WorkflowDao.parseDefinitionSteps(canonical));

            JSONObject currentDef = parseObject(asString(row.get("definition")));
            if (!EpistemeWorkflow.hasValidIngestionDefinition(currentDef, roleCode, actionIds)) {
                jdbc.update("UPDATE workflow SET definition = ?, steps = ? WHERE id = ? AND domain_id = ?",
                        canonicalJson, projectedStepsJson, id, domainId);
            }

            Integer version = row.get("version") instanceof Number n ? n.intValue() : null;
            if (version != null && version > 0) {
                List<Map<String, Object>> versions = jdbc.queryForList(
                        "SELECT id, definition FROM workflow_version "
                                + "WHERE workflow_id = ? AND domain_id = ? AND version = ?",
                        id, domainId, version);
                for (Map<String, Object> versionRow : versions) {
                    JSONObject versionDef = parseObject(asString(versionRow.get("definition")));
                    if (!EpistemeWorkflow.hasValidIngestionDefinition(versionDef, roleCode, actionIds)) {
                        jdbc.update("UPDATE workflow_version SET definition = ?, steps = ? WHERE id = ?",
                                canonicalJson, projectedStepsJson, asString(versionRow.get("id")));
                    }
                }
            }
        }
    }

    private String resolveRoleCode(String domainId, String stepsJson) {
        if (stepsJson != null && !stepsJson.isBlank()) {
            try {
                JSONArray steps = JSON.parseArray(stepsJson);
                if (steps != null) {
                    for (int i = 0; i < steps.size(); i++) {
                        JSONObject step = steps.getJSONObject(i);
                        String roleCode = step == null ? null : step.getString("roleCode");
                        if (roleCode != null && !roleCode.isBlank()) {
                            return roleCode;
                        }
                    }
                }
            } catch (RuntimeException ignored) {
                // Fall back to the domain's administrator role when stored legacy steps are unreadable.
            }
        }
        if (!hasColumn("sys_role", "role_name")) {
            return null;
        }
        List<String> roles = jdbc.queryForList(
                "SELECT role_name FROM sys_role WHERE domain_id = ? AND role_type = 1 LIMIT 1",
                String.class, domainId);
        return roles.isEmpty() ? null : roles.getFirst();
    }

    private static JSONObject parseObject(String json) {
        if (json == null || json.isBlank()) {
            return null;
        }
        try {
            return JSON.parseObject(json);
        } catch (RuntimeException ignored) {
            return null;
        }
    }

    private static String asString(Object value) {
        return value == null ? null : value.toString();
    }

    private boolean hasColumn(String table, String column) {
        Boolean exists = jdbc.queryForObject("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_attribute
                    WHERE attrelid = to_regclass(?) AND attname = ? AND NOT attisdropped
                )
                """, Boolean.class, table, column);
        return Boolean.TRUE.equals(exists);
    }
}
