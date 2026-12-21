package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonUnwrapped;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.fasterxml.jackson.databind.node.TextNode;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.service.MetricSettlementService;
import io.ontomato.dataengine.service.MetricSettlementService.PersonalMetric;
import io.ontomato.dataengine.service.QueryAccessService.Access;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class PersonalProductStorage {
    private static final String METRIC_PREFIX = "personal-metric-ref:";

    public record Get(String domainId, List<Target> keys, boolean includeReferences, boolean includeDependencies) {}
    public record ListInput(String domainId, Kind kind, boolean includeDefinition, boolean includeReferences) {}
    public record Write(Kind kind, String id, String name, String status, Integer expectedRevision,
            JsonNode definition, List<Reference> references) {}
    public record Source(String sessionId, String runId, String artifactId) {}
    public record Settlement(String metricRefKey, Source source, String question, Map<String, Object> recipe,
            String calculation, String receiptId, String title, Map<String, Object> outputShape) {}
    public record Batch(String domainId, List<Write> items, List<Settlement> personalMetrics) {}
    public record BatchResult(List<StoredRecord> records, Map<String, String> metricIds) {}
    public record Delete(String domainId, Kind kind, String id, Integer expectedRevision) {}
    public record Dependency(TargetKind kind, String id, String name) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PersonalRecord(@JsonUnwrapped StoredRecord record, List<Dependency> personalDependencies) {}
    public record GetResult(List<PersonalRecord> items) {}
    public record DeletedAsset(TargetKind kind, String id) {}
    public record DeleteResult(List<DeletedAsset> deleted) {}

    private final GovernedProductStore store;
    private final MetricViewDao metrics;
    private final MetricSettlementService settlement;
    private final AuthorizationService authorization;
    private final JdbcTemplate jdbc;
    private final DomainMembershipSvc memberships;
    private final ObjectMapper json;

    PersonalProductStorage(GovernedProductStore store, MetricViewDao metrics, MetricSettlementService settlement,
            AuthorizationService authorization, JdbcTemplate jdbc, DomainMembershipSvc memberships, ObjectMapper json) {
        this.store = store;
        this.metrics = metrics;
        this.settlement = settlement;
        this.authorization = authorization;
        this.jdbc = jdbc;
        this.memberships = memberships;
        this.json = json;
    }

    public GetResult get(Access actor, Get input) {
        var subject = actor.verifiedIdentity();
        requireDomain(subject.domainId(), input.domainId());
        if (input.keys() == null || input.keys().isEmpty() || input.keys().size() > 500)
            throw badRequest("Between 1 and 500 keys are required.");
        List<PersonalRecord> records = new ArrayList<>();
        for (var target : new LinkedHashSet<>(input.keys())) {
            if (target == null) throw badRequest("A product key is required.");
            requireKey(target.kind(), target.id());
            var row = store.findPersonal(new Key(subject.domainId(), target.kind(), target.id()), subject.userId());
            if (row == null) continue;
            List<Dependency> dependencies = null;
            if (input.includeDependencies()) {
                var found = new ArrayList<Dependency>();
                visitDependencies(subject.domainId(), subject.userId(), row.references(),
                        (key, projection) -> found.add(new Dependency(TargetKind.PROJECTION, key.id(), projection.name())),
                        (id, metric) -> found.add(new Dependency(TargetKind.METRIC, id, metric.getName())));
                dependencies = found;
            }
            records.add(new PersonalRecord(row.withReferences(input.includeReferences()), dependencies));
        }
        return new GetResult(records);
    }

    public ProductStorageTypes.ListResult list(Access actor, ListInput input) {
        requireKind(input.kind());
        var subject = actor.verifiedIdentity();
        requireDomain(subject.domainId(), input.domainId());
        var items = store.personalRecords(subject.domainId(), subject.userId(), input.kind(),
                input.includeDefinition(), input.includeReferences());
        return new ProductStorageTypes.ListResult(items, items.size());
    }

    @Transactional(rollbackFor = Exception.class)
    public BatchResult batchUpsert(Access actor, Batch batch, String lang) throws Exception {
        var subject = actor.verifiedIdentity();
        String domain = subject.domainId(), owner = subject.userId();
        requireDomain(domain, batch.domainId());
        lock(domain, owner);
        if (batch.items() == null || batch.items().isEmpty() || batch.items().size() > 200)
            throw badRequest("Between 1 and 200 items are required.");
        if (batch.personalMetrics() != null && batch.personalMetrics().size() > 50)
            throw badRequest("At most 50 personal metrics are allowed.");
        var settled = new LinkedHashMap<String, PersonalMetric>();
        for (var entry : batch.personalMetrics() == null ? List.<Settlement>of() : batch.personalMetrics()) {
            if (entry == null || entry.metricRefKey() == null || !entry.metricRefKey().matches("[A-Za-z0-9_.-]{1,100}"))
                throw badRequest("A valid metricRefKey is required.");
            requireText(entry.question(), "A settlement question is required.");
            if (entry.source() == null) throw badRequest("A dataset artifact source is required.");
            requireText(entry.source().sessionId(), "A dataset session ID is required.");
            requireText(entry.source().runId(), "A dataset run ID is required.");
            requireText(entry.source().artifactId(), "A dataset artifact ID is required.");
            if (entry.calculation() != null && !entry.calculation().isBlank())
                throw badRequest("Personal settlement does not support derived calculations.");
            if (settled.containsKey(entry.metricRefKey())) throw badRequest("Duplicate personal metric key.");
            settled.put(entry.metricRefKey(), settlement.settlePersonalInTransaction(JSONObject.of(
                    "receiptId", entry.receiptId(), "title", entry.title(), "question", entry.question(),
                    "recipe", entry.recipe()), actor, lang));
        }

        var records = new ArrayList<StoredRecord>();
        var previous = new ArrayList<Reference>();
        var keys = new HashSet<Key>();
        var used = new HashSet<String>();
        for (var item : batch.items()) {
            if (item == null) throw badRequest("A product item is required.");
            requireKey(item.kind(), item.id());
            if (item.expectedRevision() != null && item.expectedRevision() < 1 || item.definition() == null || !item.definition().isObject()
                    || item.references() == null || (item.status() != null && (item.status().isBlank() || item.status().length() > 32)))
                throw badRequest("A definition object, references array and valid revision are required.");
            var key = new Key(domain, item.kind(), item.id());
            if (!keys.add(key)) throw badRequest("Duplicate personal product in batch.");
            var row = store.findPersonal(key, owner);
            var name = item.name() == null ? "" : item.name();
            var status = item.status() == null ? "ACTIVE" : item.status();
            var definitions = new HashSet<String>();
            var definition = substitute(item.definition(), settled, definitions);
            var references = new HashSet<String>();
            var edges = item.references().stream().map(edge -> {
                if (edge == null || edge.targetKind() == null) throw badRequest("A reference kind is required.");
                requireText(edge.targetId(), "A reference ID is required.");
                requireText(edge.usage(), "A reference usage is required.");
                if (edge.usage().length() > 64) throw badRequest("Reference usage is too long.");
                if (!edge.targetId().startsWith(METRIC_PREFIX)) return edge;
                if (edge.targetKind() != TargetKind.METRIC) throw badRequest("Only metric references can use a settlement key.");
                return new Reference(edge.targetKind(), substitute(edge.targetId(), settled, references), edge.usage());
            }).toList();
            if (!definitions.equals(references) || !definitions.isEmpty() && item.kind() != Kind.PROJECTION)
                throw badRequest("Each settlement must appear in both a projection definition and its metric references.");
            used.addAll(definitions);

            if (row == null) {
                if (item.expectedRevision() != null) throw missing();
                if (item.id().startsWith("builtin-product-") || store.sharedIdTaken(key))
                    throw new GovernedProductStorageService.Conflict(HttpStatus.CONFLICT, "ID_CONFLICT", "Product ID is already in use.", null);
                store.insertPersonal(key, owner, name, status, definition.toString());
            } else {
                requireRevision(row, item.expectedRevision());
                previous.addAll(row.references().stream().filter(edge -> !edges.contains(edge)).toList());
                store.updatePersonal(key, owner, name, status, definition.toString());
            }
            store.replaceReferences(key, edges);
            records.add(store.findPersonal(key, owner));
        }
        if (!used.equals(settled.keySet())) throw badRequest("Each settled metric must be used by a projection in this batch.");
        records.forEach(row -> row.references().forEach(edge -> requireReference(domain, owner, edge)));
        prune(domain, owner, previous, new ArrayList<>(), keys);
        var metricIds = new LinkedHashMap<String, String>();
        settled.forEach((key, metric) -> metricIds.put(key, metric.metricId()));
        return new BatchResult(records, metricIds);
    }

    @Transactional
    public DeleteResult delete(Access actor, Delete input) {
        var subject = actor.verifiedIdentity();
        String domain = subject.domainId(), owner = subject.userId();
        requireDomain(domain, input.domainId());
        requireKey(input.kind(), input.id());
        lock(domain, owner);
        var key = new Key(domain, input.kind(), input.id());
        var row = store.findPersonal(key, owner);
        if (row == null) throw missing();
        if (input.expectedRevision() != null) requireRevision(row, input.expectedRevision());
        if (store.hasPersonalReferrer(domain, owner, new Reference(TargetKind.valueOf(key.kind().name()), key.id(), "")))
            throw new GovernedProductStorageService.Conflict(HttpStatus.CONFLICT, "OBJECT_IN_USE", "Personal product is in use.", null);
        var deleted = new ArrayList<DeletedAsset>();
        remove(row, owner, deleted);
        prune(domain, owner, row.references(), deleted, Set.of());
        return new DeleteResult(deleted);
    }

    private void lock(String domain, String owner) {
        DomainMembershipSvc.lockMembers(jdbc, List.of(owner), domain);
        memberships.require(owner, domain);
        store.lockDomain(domain);
    }

    private void requireReference(String domain, String owner, Reference edge) {
        if (edge.targetKind() != TargetKind.PANEL && edge.targetKind() != TargetKind.PROJECTION
                && edge.targetKind() != TargetKind.METRIC && edge.targetKind() != TargetKind.READ_FUNCTION) return;
        var target = new AuthorizationTypes.ObjectTarget(domain,
                AuthorizationTypes.Kind.valueOf(edge.targetKind().name()), edge.targetId());
        var facts = authorization.storedOwnerFacts(target);
        if (facts != null && facts.personal() && (!owner.equals(facts.ownerId()) || edge.targetKind() == TargetKind.READ_FUNCTION))
            throw missing();
    }

    private void prune(String domain, String owner, List<Reference> edges, List<DeletedAsset> deleted, Set<Key> keep) {
        var projections = new LinkedHashMap<Key, StoredRecord>();
        var candidates = new LinkedHashMap<String, MetricView>();
        visitDependencies(domain, owner, edges, projections::put, candidates::put);
        var removed = new HashSet<Key>();
        boolean progress;
        do {
            progress = false;
            for (var entry : projections.entrySet()) {
                var key = entry.getKey();
                if (!keep.contains(key) && !removed.contains(key) && !store.hasPersonalReferrer(domain, owner,
                        new Reference(TargetKind.PROJECTION, key.id(), ""))) {
                    remove(entry.getValue(), owner, deleted);
                    removed.add(key);
                    progress = true;
                }
            }
        } while (progress);
        for (String id : candidates.keySet()) {
            if (!store.hasPersonalReferrer(domain, owner, new Reference(TargetKind.METRIC, id, ""))) {
                var functions = jdbc.queryForList("""
                        WITH removed AS (
                            DELETE FROM metric_view WHERE scope = 'personal' AND domain_id = ? AND created_by = ? AND id = ?
                            RETURNING function_id
                        )
                        DELETE FROM function WHERE scope = 'personal' AND domain_id = ? AND created_by = ?
                            AND id IN (SELECT function_id FROM removed)
                        RETURNING id
                        """, String.class, domain, owner, id, domain, owner);
                deleted.add(new DeletedAsset(TargetKind.METRIC, id));
                functions.forEach(fn -> deleted.add(new DeletedAsset(TargetKind.READ_FUNCTION, fn)));
            }
        }
    }

    private void visitDependencies(String domain, String owner, List<Reference> edges,
            java.util.function.BiConsumer<Key, StoredRecord> projection,
            java.util.function.BiConsumer<String, MetricView> metric) {
        var queue = new ArrayDeque<>(edges);
        var visitedProjections = new HashSet<String>();
        var visitedMetrics = new HashSet<String>();
        while (!queue.isEmpty()) {
            var edge = queue.removeFirst();
            if (edge.targetKind() == TargetKind.PROJECTION && visitedProjections.add(edge.targetId())) {
                var key = new Key(domain, Kind.PROJECTION, edge.targetId());
                var row = store.findPersonal(key, owner);
                if (row != null) {
                    projection.accept(key, row);
                    queue.addAll(row.references());
                }
            } else if (edge.targetKind() == TargetKind.METRIC && visitedMetrics.add(edge.targetId())) {
                var row = metrics.queryPersonal(edge.targetId(), domain, owner);
                if (row != null) metric.accept(edge.targetId(), (MetricView) row[0]);
            }
        }
    }

    private void remove(StoredRecord row, String owner, List<DeletedAsset> deleted) {
        store.deletePersonal(row.key(), owner);
        deleted.add(new DeletedAsset(TargetKind.valueOf(row.kind().name()), row.id()));
    }

    private JsonNode substitute(JsonNode node, Map<String, PersonalMetric> settled, Set<String> used) {
        if (node instanceof ObjectNode object) {
            var literal = object.path("source").path("object").path("literal");
            var primaryKey = literal.path("primaryKey").asText();
            boolean metricBinding = "platform:MetricView".equals(literal.path("className").asText())
                    && "result".equals(object.path("read").asText()) && primaryKey.startsWith(METRIC_PREFIX);
            var copy = object.objectNode();
            object.properties().forEach(field -> {
                if (!metricBinding || !"params".equals(field.getKey()))
                    copy.set(field.getKey(), substitute(field.getValue(), settled, used));
            });
            if (metricBinding) {
                var parameters = settled.get(primaryKey.substring(METRIC_PREFIX.length())).parameters();
                var params = copy.putObject("params");
                if (parameters != null)
                    parameters.forEach((name, value) -> params.putObject(name).set("literal", json.valueToTree(value)));
            }
            return copy;
        }
        if (node instanceof ArrayNode array) {
            var copy = array.arrayNode();
            array.forEach(child -> copy.add(substitute(child, settled, used)));
            return copy;
        }
        return node.isTextual() ? TextNode.valueOf(substitute(node.textValue(), settled, used)) : node;
    }

    private static String substitute(String value, Map<String, PersonalMetric> settled, Set<String> used) {
        if (!value.startsWith(METRIC_PREFIX)) return value;
        String key = value.substring(METRIC_PREFIX.length());
        var metric = settled.get(key);
        if (metric == null) throw badRequest("Unknown personal metric key.");
        used.add(key);
        return metric.metricId();
    }

    private static void requireRevision(StoredRecord row, Integer expected) {
        if (expected == null || row.revision() != expected) throw new GovernedProductStorageService.Conflict(HttpStatus.CONFLICT, "REVISION_CONFLICT", "Product revision has changed.", null);
    }

    private static void requireDomain(String domain, String asserted) {
        if (!domain.equals(asserted))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The product must be in your domain.");
    }

    private static void requireKey(Kind kind, String id) {
        requireKind(kind);
        requireText(id, "A product ID is required.");
    }

    private static void requireKind(Kind kind) {
        if (kind != Kind.PANEL && kind != Kind.PROJECTION) throw badRequest("Expected PANEL or PROJECTION.");
    }

    private static void requireText(String value, String message) {
        if (value == null || value.isBlank()) throw badRequest(message);
    }

    private static ResponseStatusException missing() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "Personal product not found.");
    }
}
