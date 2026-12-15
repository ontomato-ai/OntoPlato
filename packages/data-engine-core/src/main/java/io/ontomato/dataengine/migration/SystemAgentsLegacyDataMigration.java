package io.ontomato.dataengine.migration;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * One-time data conversion for moving system agents onto ordinary governed_product_object definitions:
 * 1) Moves each domain's already-translated Data Retrieval model selection from {@code ontology_agent_settings}
 *    into its {@code governed_product_object} agent definition (without overwriting an explicit choice)
 *    and deletes those legacy {@code RETRIEVER} rows from {@code ontology_agent_settings}.
 *    Rows with {@code model_reference_migrated = false} are left for {@code ModelConfigurationMigration}
 *    to rewrite through runtime's migration map before moving and deleting.
 * 2) Strips legacy platform built-in skills previously persisted inside {@code ops-diagnosis}
 *    and {@code app-builder} definitions, since built-in skills are now merged dynamically by platform version.
 * 3) Normalizes legacy {@code ops-diagnosis} factory default name {@code "Operations diagnosis"} to
 *    {@code "Quality diagnosis"} so default localization matches the current catalog without altering custom names.
 */
@Component
public class SystemAgentsLegacyDataMigration implements DataEngineMigration {
    public static final String ID = "20261215-system-agents-ordinary-definition-2";

    private static final String LEGACY_OPS_DIAGNOSIS_NAME = "Operations diagnosis";
    private static final String CURRENT_OPS_DIAGNOSIS_NAME = "Quality diagnosis";

    private static final Set<String> LEGACY_OPS_DIAGNOSIS_BUILTIN_SKILLS = Set.of(
            "ontoplato-ops-diagnosis",
            "ontoplato-chart",
            "ontoplato-page-operator");

    private static final Set<String> LEGACY_APP_BUILDER_BUILTIN_SKILLS = Set.of(
            "ontoplato-app-builder",
            "ontoplato-query",
            "ontoplato-page-operator");

    private final JdbcTemplate jdbc;
    private final PresetAgentInitializer presetAgents;

    public SystemAgentsLegacyDataMigration(JdbcTemplate jdbc, PresetAgentInitializer presetAgents) {
        this.jdbc = jdbc;
        this.presetAgents = presetAgents;
    }

    @Override
    public String id() {
        return ID;
    }

    @Override
    public void run() {
        presetAgents.reconcileAllDomains();
        migrateRetrieverModelSelections();
        stripLegacyBuiltInSkills("ops-diagnosis", LEGACY_OPS_DIAGNOSIS_BUILTIN_SKILLS);
        stripLegacyBuiltInSkills("app-builder", LEGACY_APP_BUILDER_BUILTIN_SKILLS);
        normalizeLegacyOpsDiagnosisName();
    }

    /** Copies a legacy retriever model selection into governed_product_object only when no explicit choice is stored yet. */
    public static int copyRetrieverModelSelectionIfUnset(JdbcTemplate jdbc, String domainId, JSONObject selection) {
        if (selection == null || (selection.get("modelId") == null && selection.get("reasoningLevel") == null)) {
            return 0;
        }
        return jdbc.update(
                "UPDATE governed_product_object "
                        + "SET definition = jsonb_set(definition, '{modelSelection}', CAST(? AS jsonb)), "
                        + "    revision = revision + 1, updated_at = now() "
                        + "WHERE domain_id = ? AND kind = 'AGENT' AND id = ? "
                        + "  AND (definition -> 'modelSelection' ->> 'modelId') IS NULL "
                        + "  AND (definition -> 'modelSelection' ->> 'reasoningLevel') IS NULL",
                selection.toJSONString(JSONWriter.Feature.WriteMapNullValue),
                domainId,
                OntologyAgentStore.RETRIEVER);
    }

    private void migrateRetrieverModelSelections() {
        String table = jdbc.queryForObject("SELECT to_regclass('ontology_agent_settings')::text", String.class);
        if (table == null) return;

        List<Map<String, Object>> legacyRows = jdbc.queryForList(
                "SELECT domain_id, model_selection::text AS model_selection "
                        + "FROM ontology_agent_settings WHERE agent_id = ?::uuid AND model_reference_migrated",
                OntologyAgentStore.RETRIEVER);
        for (var row : legacyRows) {
            String domainId = (String) row.get("domain_id");
            String selectionJson = (String) row.get("model_selection");
            if (domainId == null || selectionJson == null) continue;
            copyRetrieverModelSelectionIfUnset(jdbc, domainId, JSON.parseObject(selectionJson));
        }
        if (!legacyRows.isEmpty()) {
            jdbc.update(
                    "DELETE FROM ontology_agent_settings WHERE agent_id = ?::uuid AND model_reference_migrated",
                    OntologyAgentStore.RETRIEVER);
        }
    }

    private void stripLegacyBuiltInSkills(String agentKind, Set<String> legacySkillNames) {
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT domain_id, id, definition::text AS definition "
                        + "FROM governed_product_object "
                        + "WHERE kind = 'AGENT' AND definition ->> 'kind' = ?",
                agentKind);
        for (var row : rows) {
            String domainId = (String) row.get("domain_id");
            String id = (String) row.get("id");
            JSONObject definition = JSON.parseObject((String) row.get("definition"));
            if (definition == null) continue;
            JSONArray skills = definition.getJSONArray("skills");
            if (skills == null || skills.isEmpty()) continue;

            JSONArray remaining = new JSONArray();
            boolean changed = false;
            for (int i = 0; i < skills.size(); i++) {
                JSONObject item = skills.getJSONObject(i);
                if (isLegacyPlatformBuiltInSkill(item, legacySkillNames)) {
                    changed = true;
                } else {
                    remaining.add(skills.get(i));
                }
            }
            if (!changed) continue;
            definition.put("skills", remaining);
            jdbc.update(
                    "UPDATE governed_product_object "
                            + "SET definition = CAST(? AS jsonb), revision = revision + 1, updated_at = now() "
                            + "WHERE domain_id = ? AND kind = 'AGENT' AND id = ?",
                    definition.toJSONString(JSONWriter.Feature.WriteMapNullValue),
                    domainId,
                    id);
        }
    }

    private void normalizeLegacyOpsDiagnosisName() {
        jdbc.update(
                "UPDATE governed_product_object "
                        + "SET name = ?, "
                        + "    definition = jsonb_set(definition, '{name}', to_jsonb(?::text)), "
                        + "    revision = revision + 1, updated_at = now() "
                        + "WHERE kind = 'AGENT' AND definition ->> 'kind' = 'ops-diagnosis' "
                        + "  AND (name = ? OR definition ->> 'name' = ?)",
                CURRENT_OPS_DIAGNOSIS_NAME,
                CURRENT_OPS_DIAGNOSIS_NAME,
                LEGACY_OPS_DIAGNOSIS_NAME,
                LEGACY_OPS_DIAGNOSIS_NAME);
    }

    private static boolean isLegacyPlatformBuiltInSkill(JSONObject item, Set<String> legacySkillNames) {
        if (item == null) return false;
        JSONObject ns = item.getJSONObject("namespace");
        return ns != null
                && "provider".equals(ns.getString("kind"))
                && "platform".equals(ns.getString("provider"))
                && legacySkillNames.contains(item.getString("name"));
    }
}
