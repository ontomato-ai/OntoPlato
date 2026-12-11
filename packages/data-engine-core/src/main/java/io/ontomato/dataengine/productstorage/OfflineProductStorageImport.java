package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Offline 4.1.9 -> 5.0 importer persisting validated agent definitions and domain skills directly
 * into Java unified product storage without starting the server or exposing an HTTP migration route.
 */
public final class OfflineProductStorageImport {
    public record Item(String domainId, Kind kind, String id, String ownerId, String name, String status,
            JsonNode definition, List<Reference> references) {}
    public record Input(List<Item> items) {}
    public record Result(int inserted, int skippedExisting, List<Key> skippedMissingDomains) {}

    private final JdbcTemplate jdbc;
    private final GovernedProductStore store;
    private final TransactionTemplate transactions;
    private final ObjectMapper json;
    private final List<String> presetKinds;

    public OfflineProductStorageImport(JdbcTemplate jdbc, TransactionTemplate transactions, ObjectMapper json)
            throws IOException {
        this(jdbc, new GovernedProductStore(jdbc, json), transactions, json,
                new PresetAgentCatalog(json).presets().stream().map(PresetAgentCatalog.Preset::kind).toList());
    }

    OfflineProductStorageImport(JdbcTemplate jdbc, GovernedProductStore store, TransactionTemplate transactions,
            ObjectMapper json, List<String> presetKinds) {
        this.jdbc = jdbc;
        this.store = store;
        this.transactions = transactions;
        // A 20 MiB single binary file in a skill package becomes ~26.7 MiB of Base64 in JSON.
        this.json = json.copy();
        this.json.getFactory().setStreamReadConstraints(StreamReadConstraints.builder()
                .maxStringLength(32 * 1024 * 1024)
                .maxDocumentLength(64L * 1024 * 1024)
                .build());
        this.presetKinds = List.copyOf(presetKinds);
    }

    public void run(Path inputPath, Path reportPath) throws IOException {
        Input input = json.readValue(inputPath.toFile(), Input.class);
        Result result = apply(input);
        Files.writeString(reportPath, json.writeValueAsString(result) + "\n",
                StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE);
    }

    public Result apply(Input input) {
        if (input == null || input.items() == null) {
            throw new IllegalArgumentException("Expected a JSON object with an items array.");
        }
        for (var item : input.items()) {
            validateItem(item);
        }
        GovernedProductStorageSchema.ensureTables(jdbc);
        var domains = input.items().stream().map(Item::domainId).distinct().sorted().toList();
        if (domains.isEmpty()) {
            return new Result(0, 0, List.of());
        }
        var presetKindSet = Set.copyOf(presetKinds);
        return transactions.execute(tx -> {
            var existing = store.existingDomains(domains);
            var existingPresetsByDomain = new HashMap<String, Set<String>>();
            for (var domainId : domains) {
                if (!existing.contains(domainId)) continue;
                store.lockDomain(domainId);
                var present = new HashSet<String>();
                if (!presetKinds.isEmpty()) {
                    for (var row : store.presetAgents(domainId, presetKinds)) {
                        var kindNode = row.definition() == null ? null : row.definition().get("kind");
                        if (kindNode != null && kindNode.isTextual()) {
                            present.add(kindNode.textValue());
                        }
                    }
                }
                existingPresetsByDomain.put(domainId, present);
            }
            int inserted = 0;
            int skipped = 0;
            var missing = new ArrayList<Key>();
            for (var item : input.items()) {
                var key = new Key(item.domainId(), item.kind(), item.id());
                if (!existing.contains(key.domainId())) {
                    missing.add(key);
                    continue;
                }
                String presetKind = null;
                if (item.kind() == Kind.AGENT) {
                    var kindNode = item.definition().get("kind");
                    if (kindNode != null && kindNode.isTextual() && presetKindSet.contains(kindNode.textValue())) {
                        presetKind = kindNode.textValue();
                        if (existingPresetsByDomain.get(key.domainId()).contains(presetKind)) {
                            skipped++;
                            continue;
                        }
                    }
                }
                String status = item.status() == null || item.status().isBlank() ? "ACTIVE" : item.status();
                int count = store.insert(key, item.ownerId(), item.name(), status, 1,
                        item.definition().toString(), null, null, true);
                if (count == 1) {
                    store.insertReferences(key, item.references());
                    if (presetKind != null) {
                        existingPresetsByDomain.get(key.domainId()).add(presetKind);
                    }
                    inserted++;
                } else {
                    skipped++;
                }
            }
            return new Result(inserted, skipped, missing);
        });
    }

    private static void validateItem(Item item) {
        if (item == null) {
            throw new IllegalArgumentException("Import item must not be null.");
        }
        if (item.domainId() == null || item.domainId().isBlank()) {
            throw new IllegalArgumentException("Import item requires a non-blank domainId.");
        }
        if (item.kind() != Kind.AGENT && item.kind() != Kind.SKILL) {
            throw new IllegalArgumentException("Offline product storage import only accepts AGENT or SKILL: " + item.kind());
        }
        if (item.id() == null || item.id().isBlank()) {
            throw new IllegalArgumentException("Import item requires a non-blank id.");
        }
        if (item.name() == null) {
            throw new IllegalArgumentException("Import item requires a non-null name.");
        }
        if (item.definition() == null || !item.definition().isObject()) {
            throw new IllegalArgumentException("Import item requires a JSON object definition.");
        }
        if (item.kind() == Kind.SKILL) {
            SkillPackageValidator.validate(item.definition());
        }
        if (item.references() == null) {
            throw new IllegalArgumentException("Import item requires a references array.");
        }
        for (var ref : item.references()) {
            if (ref == null || ref.targetKind() == null || ref.targetId() == null || ref.targetId().isBlank()
                    || ref.usage() == null || ref.usage().isBlank()) {
                throw new IllegalArgumentException("Invalid reference edge on " + item.kind() + "/" + item.id());
            }
        }
    }
}
