package io.ontomato.dataengine.migration;

import io.ontomato.dataengine.service.agent.OntologyAgentModelSettings;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import java.util.ArrayList;
import java.util.Collections;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * One-shot cleanup removing retired model-usage rows (such as {@code action} and
 * {@code actionCreation}) from {@code ontology_agent_settings} while preserving active
 * background task catalog entries and any unmigrated retriever rows handled by
 * {@link SystemAgentsLegacyDataMigration} and {@code ModelConfigurationMigration}.
 */
@Component
public record RetireUnusedOntologyAgentModelSettingsMigration(JdbcTemplate jdbc)
        implements DataEngineMigration {
    public static final String ID = "20261215-retire-unused-ontology-agent-model-settings";

    @Override
    public String id() {
        return ID;
    }

    @Override
    public void run() {
        var keptIds = new ArrayList<String>();
        for (var agent : OntologyAgentModelSettings.availableAgents()) {
            keptIds.add(agent.id());
        }
        keptIds.add(OntologyAgentStore.RETRIEVER);
        String placeholders = String.join(", ", Collections.nCopies(keptIds.size(), "?::uuid"));
        jdbc.update(
                "DELETE FROM ontology_agent_settings WHERE agent_id NOT IN (" + placeholders + ")",
                keptIds.toArray());
    }
}
