package io.ontomato.dataengine.migration;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;

class SystemAgentsLegacyDataMigrationTest {
    @Test
    void reconcilesDomainsMigratesRetrieverModelsAndStripsLegacyOpsDiagnosisBuiltInSkills() {
        var jdbc = mock(JdbcTemplate.class);
        var presetAgents = mock(PresetAgentInitializer.class);
        when(presetAgents.reconcileAllDomains()).thenReturn(2);
        when(jdbc.queryForObject("SELECT to_regclass('ontology_agent_settings')::text", String.class))
                .thenReturn("ontology_agent_settings");
        when(jdbc.queryForList(contains("AND model_reference_migrated"), eq(OntologyAgentStore.RETRIEVER)))
                .thenReturn(List.of(
                        Map.of("domain_id", "d1", "model_selection", "{\"modelId\":\"qwen-3\",\"reasoningLevel\":\"low\"}"),
                        Map.of("domain_id", "d2", "model_selection", "{\"modelId\":null}")));
        when(jdbc.update(contains("SET definition = jsonb_set"), anyString(), eq("d1"), eq(OntologyAgentStore.RETRIEVER)))
                .thenReturn(1);

        String diagnosisDef = """
                {
                  "kind": "ops-diagnosis",
                  "skills": [
                    {"namespace":{"kind":"provider","provider":"platform"},"name":"ontoplato-ops-diagnosis"},
                    {"namespace":{"kind":"provider","provider":"platform"},"name":"ontoplato-chart"},
                    {"namespace":{"kind":"provider","provider":"platform"},"name":"ontoplato-page-operator"},
                    {"namespace":{"kind":"domain","domainId":"d1"},"name":"custom-runbook","preload":true}
                  ]
                }
                """;
        String appBuilderDef = """
                {
                  "kind": "app-builder",
                  "skills": [
                    {"namespace":{"kind":"provider","provider":"platform"},"name":"ontoplato-app-builder"},
                    {"namespace":{"kind":"provider","provider":"platform"},"name":"ontoplato-query"},
                    {"namespace":{"kind":"provider","provider":"platform"},"name":"ontoplato-page-operator"},
                    {"namespace":{"kind":"domain","domainId":"d1"},"name":"brand-guide"}
                  ]
                }
                """;
        when(jdbc.queryForList(contains("definition ->> 'kind' = ?"), eq("ops-diagnosis")))
                .thenReturn(List.of(Map.of("domain_id", "d1", "id", "diag-1", "definition", diagnosisDef)));
        when(jdbc.queryForList(contains("definition ->> 'kind' = ?"), eq("app-builder")))
                .thenReturn(List.of(Map.of("domain_id", "d1", "id", "app-1", "definition", appBuilderDef)));
        when(jdbc.update(contains("SET definition = CAST"), anyString(), eq("d1"), anyString()))
                .thenReturn(1);

        var migration = new SystemAgentsLegacyDataMigration(jdbc, presetAgents);
        migration.run();

        verify(presetAgents).reconcileAllDomains();
        verify(jdbc).update(contains("SET definition = jsonb_set"),
                eq("{\"modelId\":\"qwen-3\",\"reasoningLevel\":\"low\"}"), eq("d1"), eq(OntologyAgentStore.RETRIEVER));
        verify(jdbc, never()).update(contains("SET definition = jsonb_set"), anyString(), eq("d2"), anyString());
        verify(jdbc).update("DELETE FROM ontology_agent_settings WHERE agent_id = ?::uuid AND model_reference_migrated",
                OntologyAgentStore.RETRIEVER);

        var cleanedDiag = ArgumentCaptor.forClass(String.class);
        verify(jdbc).update(contains("SET definition = CAST"), cleanedDiag.capture(), eq("d1"), eq("diag-1"));
        var diagRemaining = JSON.parseObject(cleanedDiag.getValue()).getJSONArray("skills");
        assertEquals(1, diagRemaining.size());
        assertEquals("custom-runbook", diagRemaining.getJSONObject(0).getString("name"));

        var cleanedApp = ArgumentCaptor.forClass(String.class);
        verify(jdbc).update(contains("SET definition = CAST"), cleanedApp.capture(), eq("d1"), eq("app-1"));
        var appRemaining = JSON.parseObject(cleanedApp.getValue()).getJSONArray("skills");
        assertEquals(1, appRemaining.size());
        assertEquals("brand-guide", appRemaining.getJSONObject(0).getString("name"));

        verify(jdbc).update(contains("SET name = ?"),
                eq("Quality diagnosis"), eq("Quality diagnosis"),
                eq("Operations diagnosis"), eq("Operations diagnosis"));
    }
}
