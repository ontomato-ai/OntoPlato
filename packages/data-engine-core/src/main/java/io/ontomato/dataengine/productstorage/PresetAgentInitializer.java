package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
public class PresetAgentInitializer {
    private final GovernedProductStore store;
    private final TransactionTemplate transactions;
    private final PresetAgentCatalog catalog;
    private final PresetAgentPolicies presetPolicies;

    PresetAgentInitializer(GovernedProductStore store, TransactionTemplate transactions, PresetAgentCatalog catalog,
            PresetAgentPolicies presetPolicies) {
        this.store = store;
        this.transactions = transactions;
        this.catalog = catalog;
        this.presetPolicies = presetPolicies;
    }

    public InitializePresetAgentsResult initializeDomain(String domainId) {
        return transactions.execute(tx -> {
            store.lockDomain(domainId);
            var presets = catalog.presets();
            var kinds = presets.stream().map(PresetAgentCatalog.Preset::kind).toList();
            var existing = store.presetAgents(domainId, kinds).stream()
                    .collect(Collectors.groupingBy(row -> row.definition().get("kind").textValue()));
            var insertedIds = new ArrayList<String>();
            int updated = 0;
            for (var preset : presets) {
                var rows = existing.get(preset.kind());
                if (rows == null) {
                    var id = UUID.randomUUID().toString();
                    var key = new Key(domainId, Kind.AGENT, id);
                    store.insert(key, null, preset.name(), "ACTIVE", 1, preset.definition().toString(), null, null, false);
                    store.insertReferences(key, preset.references());
                    insertedIds.add(id);
                } else {
                    for (var row : rows)
                        updated += store.updatePresetPlacement(row.key(), preset.sortOrder(), preset.applicationId());
                }
            }
            if (!insertedIds.isEmpty()) presetPolicies.initialize(domainId, insertedIds);
            return new InitializePresetAgentsResult(1, insertedIds.size(), updated);
        });
    }

    public InitializePresetAgentsResult initializeDomains(List<String> domainIds) {
        var domains = domainIds == null || domainIds.isEmpty() ? store.domainIds() : domainIds.stream().distinct().toList();
        int inserted = 0;
        int updated = 0;
        for (var id : domains) {
            var result = initializeDomain(id);
            inserted += result.insertedCount();
            updated += result.updatedCount();
        }
        return new InitializePresetAgentsResult(domains.size(), inserted, updated);
    }
}
