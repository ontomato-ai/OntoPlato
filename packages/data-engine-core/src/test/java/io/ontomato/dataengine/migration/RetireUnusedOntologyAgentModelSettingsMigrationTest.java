package io.ontomato.dataengine.migration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.service.agent.OntologyAgentModelSettings;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.agent.OntologyGenerationService;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;

class RetireUnusedOntologyAgentModelSettingsMigrationTest {
    @Test
    void deletesRowsOutsideActiveCatalogWhilePreservingRetrieverForLegacyMigration() {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.update(anyString(), (Object[]) any())).thenReturn(2);

        var migration = new RetireUnusedOntologyAgentModelSettingsMigration(jdbc);
        assertEquals(RetireUnusedOntologyAgentModelSettingsMigration.ID, migration.id());
        migration.run();

        var sql = ArgumentCaptor.forClass(String.class);
        var args = ArgumentCaptor.forClass(Object[].class);
        verify(jdbc).update(sql.capture(), args.capture());

        assertTrue(sql.getValue().startsWith("DELETE FROM ontology_agent_settings WHERE agent_id NOT IN ("));
        var kept = Arrays.asList(args.getValue());
        for (var agent : OntologyAgentModelSettings.availableAgents()) {
            assertTrue(kept.contains(agent.id()), "active catalog id must be kept: " + agent.kind());
        }
        assertTrue(kept.contains(OntologyAgentStore.RETRIEVER), "retriever must be kept for its own migration");
        assertFalse(kept.contains(OntologyGenerationService.agentId("action")));
        String retiredActionCreation = UUID.nameUUIDFromBytes(
                "ontology-action-creation".getBytes(StandardCharsets.UTF_8)).toString();
        assertFalse(kept.contains(retiredActionCreation));
    }
}
