package io.ontomato.dataengine.upgrade;

import static org.junit.jupiter.api.Assertions.assertEquals;

import io.ontomato.dataengine.migration.RetireUnusedOntologyAgentModelSettingsMigration;
import io.ontomato.dataengine.service.agent.OntologyAgentModelSettings;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.agent.OntologyGenerationService;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.nio.charset.StandardCharsets;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class RetireUnusedOntologyAgentModelSettingsMigrationPostgresTest {
    private final PostgresTestDatabase database = new PostgresTestDatabase();
    private JdbcTemplate jdbc;

    @BeforeEach
    void open() {
        jdbc = database.open();
        OntologyAgentModelSettings.ensureSchema(jdbc);
    }

    @AfterEach
    void close() {
        database.close();
    }

    @Test
    void deletesRetiredActionRowsAndKeepsActiveCatalogAndRetriever() {
        String actionId = OntologyGenerationService.agentId("action");
        String actionCreationId = UUID.nameUUIDFromBytes(
                "ontology-action-creation".getBytes(StandardCharsets.UTF_8)).toString();
        String insert = "INSERT INTO ontology_agent_settings(domain_id, agent_id, model_selection, model_reference_migrated) "
                + "VALUES (?, ?::uuid, ?::jsonb, ?)";

        for (var agent : OntologyAgentModelSettings.availableAgents()) {
            jdbc.update(insert, "domain-1", agent.id(), "{\"modelId\":\"kept-" + agent.kind() + "\"}", true);
        }
        jdbc.update(insert, "domain-1", OntologyAgentStore.RETRIEVER, "{\"modelId\":\"legacy-retriever\"}", false);
        jdbc.update(insert, "domain-1", actionId, "{\"modelId\":\"deepseek-coder\"}", true);
        jdbc.update(insert, "domain-2", actionId, "{\"modelId\":\"deepseek-coder\"}", false);
        jdbc.update(insert, "domain-1", actionCreationId, "{\"modelId\":\"deepseek-coder\"}", true);

        new RetireUnusedOntologyAgentModelSettingsMigration(jdbc).run();

        Set<String> remaining = jdbc.queryForList(
                "SELECT agent_id::text FROM ontology_agent_settings", String.class).stream()
                .collect(Collectors.toSet());
        Set<String> expected = OntologyAgentModelSettings.availableAgents().stream()
                .map(OntologyAgentModelSettings.Agent::id)
                .collect(Collectors.toSet());
        expected.add(OntologyAgentStore.RETRIEVER);
        assertEquals(expected, remaining);
    }
}
