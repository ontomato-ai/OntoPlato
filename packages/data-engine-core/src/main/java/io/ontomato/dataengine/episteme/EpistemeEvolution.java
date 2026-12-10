package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.QueryAccessService;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** P2 facts are mutated only by admitted native Actions; all plans are authorized projections. */
@Component
public class EpistemeEvolution {
    public static final List<String> OPERATIONS = List.of("save-source", "save-source-item", "save-subscription", "ack-change");
    private final JdbcTemplate jdbc;
    private final EpistemeAuthority authority;
    private final EpistemeReadService reads;
    private final AdminService ontology;
    public EpistemeEvolution(JdbcTemplate jdbc, EpistemeAuthority authority, EpistemeReadService reads, AdminService ontology) {
        this.jdbc = jdbc; this.authority = authority; this.reads = reads; this.ontology = ontology;
    }
    private static String table(String domain, String kind) { return EpistemeSchema.table(domain, "episteme_" + kind); }
    private static String required(JSONObject body, String field) {
        String value = body.getString(field);
        if (value == null || value.isBlank() || value.length() > 1000) throw new IllegalArgumentException("Invalid " + field);
        return value;
    }
    private void insert(String domain, String kind, JSONObject row) {
        var fields = new ArrayList<>(row.keySet());
        jdbc.update("INSERT INTO " + table(domain, kind) + " (" + String.join(",", fields) + ") VALUES ("
            + String.join(",", fields.stream().map(key -> "?").toList()) + ")", fields.stream().map(row::get).toArray());
    }
    public Object execute(String operation, JSONObject body, User user) {
        String domain = user.getDomainId(), space = required(body, "space_id");
        var access = authority.access(user);
        var parent = reads.one(access, "space", space);
        String labels = parent.getString("labels");
        String id = body.getString("id");
        if (id == null) id = UUID.randomUUID().toString();
        if (operation.equals("save-source") || operation.equals("save-subscription")) {
            boolean source = operation.equals("save-source");
            String kind = source ? "source" : "subscription";
            var existing = jdbc.queryForList("SELECT * FROM " + table(domain, kind) + " WHERE id=? FOR UPDATE", id);
            if (!existing.isEmpty()) {
                authority.require(user, "episteme_" + kind, id);
                var previous = existing.getFirst();
                if (!space.equals(previous.get("space_id")) || !user.getId().equals(previous.get(source ? "owner_id" : "created_by")))
                    throw new IllegalArgumentException("Only the owner may change this record");
                if (source && !Objects.equals(previous.get("connector_id"), required(body, "connector_id")))
                    throw new IllegalArgumentException("Create a new source when changing its connector");
            }
            String state = body.getString("state");
            if (state == null) state = "active";
            if (!List.of("active", "paused").contains(state)) throw new IllegalArgumentException("Invalid state");
            var row = JSONObject.of("id", id, "space_id", space, "title", required(body, "title"), "labels", labels, "state", state);
            if (source) {
                row.put("owner_id", user.getId()); row.put("connector_id", required(body, "connector_id"));
            } else {
                var scope = body.getJSONObject("scope");
                if (scope == null || !List.of("space", "object", "definition").contains(required(scope, "kind")))
                    throw new IllegalArgumentException("Invalid subscription scope");
                if ("object".equals(scope.getString("kind"))) {
                    authority.require(user, required(scope, "class_name"), required(scope, "object_id"));
                } else if ("definition".equals(scope.getString("kind"))) {
                    UUID.fromString(required(scope, "definition_id"));
                    if (scope.getJSONObject("parameters") == null) scope.put("parameters", new JSONObject());
                }
                row.put("scope_json", scope.toJSONString()); row.put("created_by", user.getId());
                row.put("created_at", existing.isEmpty() ? Instant.now().toString() : existing.getFirst().get("created_at"));
            }
            if (!existing.isEmpty()) jdbc.update("DELETE FROM " + table(domain, kind) + " WHERE id=?", id);
            insert(domain, kind, row); return row;
        }
        if (operation.equals("save-source-item")) {
            String sourceId = required(body, "source_id"), external = required(body, "external_id");
            var source = reads.one(access, "source", sourceId);
            if (!space.equals(source.getString("space_id")) || !user.getId().equals(source.getString("owner_id")) || !"active".equals(source.getString("state")))
                throw new IllegalArgumentException("An active owned source is required");
            String documentId = required(body, "document_id"), versionId = required(body, "version_id");
            var document = reads.one(access, "document", documentId);
            var version = reads.one(access, "version", versionId);
            if (!space.equals(document.getString("space_id")) || !documentId.equals(version.getString("document_id")))
                throw new IllegalArgumentException("Source item belongs to another space or document");
            if (!user.getId().equals(document.getString("owner_id")))
                throw new IllegalArgumentException("The source owner must own the document");
            id = EpistemeActions.digest(sourceId + "\n" + external);
            jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, domain + "source-document:" + documentId);
            if (!jdbc.queryForList("SELECT id FROM " + table(domain, "source_item") + " WHERE document_id=? AND id<>?", documentId, id).isEmpty())
                throw new IllegalArgumentException("The document is already bound to another source item");
            var old = jdbc.queryForList("SELECT document_id FROM " + table(domain, "source_item") + " WHERE id=? FOR UPDATE", id);
            if (!old.isEmpty() && !documentId.equals(old.getFirst().get("document_id")))
                throw new IllegalArgumentException("A source identity cannot be rebound to another document");
            var row = JSONObject.of("id", id, "space_id", space, "source_id", sourceId, "external_id", external,
                "document_id", documentId, "version_id", versionId, "content_hash", version.get("file_hash"),
                "labels", document.get("labels"), "state", "synced", "synced_at", Instant.now().toString());
            if (!old.isEmpty()) jdbc.update("DELETE FROM " + table(domain, "source_item") + " WHERE id=?", id);
            insert(domain, "source_item", row); return row;
        }
        if (operation.equals("ack-change")) {
            String subscriptionId = required(body, "subscription_id"), changeId = required(body, "change_id");
            var subscription = reads.one(access, "subscription", subscriptionId);
            var change = reads.one(access, "change", changeId);
            if (!space.equals(subscription.getString("space_id")) || !space.equals(change.getString("space_id"))
                || !user.getId().equals(subscription.getString("created_by"))) throw new IllegalArgumentException("Invalid notification owner or space");
            id = EpistemeActions.digest(subscriptionId + "\n" + changeId);
            jdbc.update("INSERT INTO " + table(domain, "notice")
                + " (id,space_id,subscription_id,change_id,created_by,created_at,labels,state) VALUES (?,?,?,?,?,?,?,'read') ON CONFLICT (id) DO NOTHING",
                id, space, subscriptionId, changeId, user.getId(), Instant.now().toString(), change.get("labels"));
            return JSONObject.of("id", id, "state", "read");
        }
        throw new IllegalArgumentException("Unknown evolution operation");
    }

    public void recordChange(User user, String documentId, String kind) {
        recordChange(user, documentId, kind, List.of());
    }

    public List<Map<String, Object>> objectRefs(String domain, String documentId) {
        var document = jdbc.queryForMap("SELECT * FROM " + table(domain, "document") + " WHERE id=?", documentId);
        return jdbc.queryForList("SELECT DISTINCT m.target_class AS class_name,m.target_id AS object_id FROM " + table(domain, "mention")
            + " m JOIN " + table(domain, "passage") + " p ON p.id=m.passage_id WHERE m.document_id=? AND m.state='confirmed'"
            + " AND p.version_id=? AND p.parse_revision=?", documentId, document.get("current_version_id"), document.get("current_parse_revision"));
    }

    public void recordChange(User user, String documentId, String kind, List<Map<String, Object>> previous) {
        String domain = user.getDomainId();
        var document = jdbc.queryForMap("SELECT * FROM " + table(domain, "document") + " WHERE id=?", documentId);
        var refs = new java.util.LinkedHashSet<>(previous); refs.addAll(objectRefs(domain, documentId));
        insert(domain, "change", JSONObject.of("id", UUID.randomUUID().toString(), "space_id", document.get("space_id"),
            "document_id", documentId, "version_id", document.get("current_version_id"), "kind", kind,
            "object_refs_json", JSON.toJSONString(refs), "labels", document.get("labels"), "created_at", Instant.now().toString()));
    }

    /** Fingerprints include properties and both endpoints of relationships, but omit presentation-only fields. */
    static JSONObject snapshot(Map<String, Object> rule) {
        var result = new JSONObject();
        var relationships = JSONObject.from(rule.getOrDefault("relationship_rule", Map.of()));
        for (Object value : (List<?>) rule.getOrDefault("classDef", List.of())) {
            var type = JSONObject.from(value); String name = type.getString("className");
            if (name.startsWith("episteme_") || name.startsWith("platform:")) continue;
            var fields = type.getJSONArray("attrs").stream().map(JSONObject::from)
                .map(attr -> JSON.toJSONString(List.of(attr.getString("name"), Objects.toString(attr.get("type"), ""), attr.getBooleanValue("enable"))))
                .sorted().toList();
            var edges = relationships.entrySet().stream().filter(edge -> {
                var relation = JSONObject.from(edge.getValue());
                return name.equals(relation.getString("fromclass")) || name.equals(relation.getString("toclass"));
            }).map(edge -> {
                var relation = JSONObject.from(edge.getValue());
                return JSON.toJSONString(List.of(edge.getKey(), Objects.toString(relation.get("fromclass"), ""), Objects.toString(relation.get("toclass"), ""),
                    Objects.toString(relation.get("fromField"), ""), Objects.toString(relation.get("toField"), "")));
            }).sorted().toList();
            result.put(name, EpistemeActions.digest(JSON.toJSONString(List.of(fields, edges))));
        }
        return result;
    }
    public String snapshot(String domain) { return snapshot(ontology.getJSONRule(domain)).toJSONString(com.alibaba.fastjson2.JSONWriter.Feature.MapSortField); }

    public List<JSONObject> reextractionPlan(QueryAccessService.Access access, String space) {
        reads.one(access, "space", space);
        var current = JSON.parseObject(snapshot(access.user().getDomainId()));
        var plans = new ArrayList<JSONObject>();
        for (Object value : reads.query(access, "document", EpistemeReadService.eq("space_id", space), 10000)) {
            var document = JSONObject.from(value);
            if (!"active".equals(document.getString("state")) || document.getString("current_version_id") == null) continue;
            String versionId = document.getString("current_version_id");
            reads.one(access, "version", versionId);
            var version = jdbc.queryForMap("SELECT model_snapshot,processing_state FROM " + table(access.user().getDomainId(), "version") + " WHERE id=?", versionId);
            String previous = (String) version.get("model_snapshot");
            boolean pendingIndex = "extracted".equals(version.get("processing_state"));
            var before = previous == null ? new JSONObject() : JSON.parseObject(previous);
            var changed = new java.util.LinkedHashSet<>(before.keySet()); changed.addAll(current.keySet());
            changed.removeIf(type -> Objects.equals(before.get(type), current.get(type)));
            if (previous != null && changed.isEmpty() && !pendingIndex) continue;
            // Unlinked documents can gain matches after any structural change, including removed types.
            // Return only authorized document identities and a generic reason, never hidden model details.
            boolean affected = pendingIndex || previous == null || !changed.isEmpty();
            if (affected) plans.add(JSONObject.of("document_id", document.get("id"), "version_id", versionId,
                "title", document.get("title"), "model_hash", EpistemeActions.digest(current.toJSONString(com.alibaba.fastjson2.JSONWriter.Feature.MapSortField)),
                "reason", pendingIndex ? "index_pending" : previous == null ? "baseline" : "model_changed"));
        }
        return plans;
    }
}
