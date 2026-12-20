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

    public record Result(int insertedCount, int updatedCount) {}

    /** Initializes all platform-defined agents for a domain, aligning placement on already-installed ones. */
    public Result initializeDomain(String domainId) {
        return applyCatalog(domainId, true);
    }

    /**
     * Inserts only missing platform-defined agents (presets and system agents) and their default grants for a domain,
     * leaving every existing definition and grant untouched (zero writes when already aligned).
     */
    public Result reconcileDomain(String domainId) {
        return applyCatalog(domainId, false);
    }

    /** Reconciles missing platform-defined agents across every existing domain in {@code sys_domain}. */
    public int reconcileAllDomains() {
        int inserted = 0;
        for (String domainId : store.domainIds()) {
            inserted += reconcileDomain(domainId).insertedCount();
        }
        return inserted;
    }

    private Result applyCatalog(String domainId, boolean updateExistingPlacement) {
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
                var definition = preset.definition();
                if ("gewu-modeling".equals(preset.kind())) {
                    if (rows != null) continue; // Never move an existing agent across applications.
                    var app = store.modelingApplication(domainId);
                    if (app == null) continue;
                    definition = ((com.fasterxml.jackson.databind.node.ObjectNode) definition).deepCopy().put("applicationId", app);
                }
                if (rows == null) {
                    var id = preset.id() != null ? preset.id() : UUID.randomUUID().toString();
                    var key = new Key(domainId, Kind.AGENT, id);
                    store.insert(key, null, preset.name(), "ACTIVE", 1, definition.toString(), null, null, false);
                    store.insertReferences(key, preset.references());
                    insertedIds.add(id);
                } else if (updateExistingPlacement) {
                    for (var row : rows)
                        updated += store.updatePresetPlacement(row.key(), preset.sortOrder(), preset.applicationId());
                }
            }
            if (!insertedIds.isEmpty()) {
                if (updateExistingPlacement) presetPolicies.initialize(domainId, insertedIds);
                else presetPolicies.initializeIfAbsent(domainId, insertedIds);
            }
            return new Result(insertedIds.size(), updated);
        });
    }
}
