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
        when(jdbc.queryForList(contains("definition ->> 'kind' = 'ops-diagnosis'")))
                .thenReturn(List.of(Map.of("domain_id", "d1", "id", "diag-1", "definition", diagnosisDef)));
        when(jdbc.update(contains("SET definition = CAST"), anyString(), eq("d1"), eq("diag-1")))
                .thenReturn(1);

        var migration = new SystemAgentsLegacyDataMigration(jdbc, presetAgents);
        migration.run();

        verify(presetAgents).reconcileAllDomains();
        verify(jdbc).update(contains("SET definition = jsonb_set"),
                eq("{\"modelId\":\"qwen-3\",\"reasoningLevel\":\"low\"}"), eq("d1"), eq(OntologyAgentStore.RETRIEVER));
        verify(jdbc, never()).update(contains("SET definition = jsonb_set"), anyString(), eq("d2"), anyString());
        verify(jdbc).update("DELETE FROM ontology_agent_settings WHERE agent_id = ?::uuid AND model_reference_migrated",
                OntologyAgentStore.RETRIEVER);

        var cleanedJson = ArgumentCaptor.forClass(String.class);
        verify(jdbc).update(contains("SET definition = CAST"), cleanedJson.capture(), eq("d1"), eq("diag-1"));
        var parsed = JSON.parseObject(cleanedJson.getValue());
        var remaining = parsed.getJSONArray("skills");
        assertEquals(1, remaining.size());
        assertEquals("custom-runbook", remaining.getJSONObject(0).getString("name"));
    }
}
