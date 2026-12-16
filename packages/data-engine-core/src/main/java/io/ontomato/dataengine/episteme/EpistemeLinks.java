package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.springframework.web.server.ResponseStatusException;
import static io.ontomato.dataengine.episteme.EpistemeReadService.*;

/** Link projections are rebuilt from permission-filtered evidence, never from the search index. */
public class EpistemeLinks {
    private final EpistemeReadService reads;
    public EpistemeLinks(EpistemeReadService reads) { this.reads = reads; }

    public JSONObject backlinks(QueryAccessService.Access access, JSONObject input, boolean canReview, boolean canAddAlias) {
        String space = required(input, "space_id"), type = required(input, "class_name"), id = required(input, "object_id");
        reads.one(access, "space", space);
        var object = object(access, type, id);
        var passages = reads.filteredPassages(access, JSONObject.of("space_id", space));
        var mentions = reads.query(access, "mention", and(eq("target_class", type), eq("target_id", id),
            in("state", canReview ? List.of("confirmed", "proposed") : List.of("confirmed"))), 10000);
        var documents = new LinkedHashMap<String, JSONObject>();
        for (var row : reads.query(access, "document", eq("space_id", space), 10000)) {
            var doc = JSONObject.from(row); documents.put(doc.getString("id"), doc);
        }
        var links = new ArrayList<JSONObject>();
        for (var value : mentions) {
            var mention = JSONObject.from(value);
            if (!type.equals(mention.getString("target_class")) || !id.equals(mention.getString("target_id"))) continue;
            if (!"confirmed".equals(mention.getString("state")) && !(canReview && "proposed".equals(mention.getString("state")))) continue;
            addLink(links, mention, passages, documents);
        }
        return JSONObject.of("object", object, "links", links, "canReview", canReview, "canAddAlias", canAddAlias);
    }

    public JSONObject documentLinks(QueryAccessService.Access access, JSONObject input) {
        var document = reads.one(access, "document", required(input, "document_id"));
        String versionId = input.getString("version_id");
        if (versionId == null || versionId.isBlank()) versionId = document.getString("current_version_id");
        if (versionId == null || versionId.isBlank()) return JSONObject.of("objects", List.of(), "relations",
            directRelations(access, document.getString("space_id")).stream().filter(row ->
                document.getString("id").equals(row.getString("sourceId")) || document.getString("id").equals(row.getString("targetId"))).toList());
        var version = reads.one(access, "version", versionId);
        if (!document.getString("id").equals(version.getString("document_id")))
            throw new IllegalArgumentException("Version belongs to another document");
        var passages = reads.query(access, "passage", eq("version_id", versionId), 10000).stream().map(JSONObject::from)
            .filter(row -> Objects.equals(row.getString("document_id"), document.getString("id"))
                && Objects.equals(row.getString("version_id"), version.getString("id"))
                && row.getIntValue("parse_revision") == version.getIntValue("parse_revision"))
            .peek(row -> row.put("version_no", version.get("version_no"))).toList();
        var groups = new LinkedHashMap<List<String>, JSONObject>();
        var unavailable = new java.util.HashSet<List<String>>();
        for (var value : reads.query(access, "mention", and(eq("document_id", document.getString("id")), eq("state", "confirmed")), 10000)) {
            var mention = JSONObject.from(value);
            if (!"confirmed".equals(mention.getString("state"))) continue;
            var links = new ArrayList<JSONObject>();
            addLink(links, mention, passages, Map.of(document.getString("id"), document));
            String type = mention.getString("target_class"), id = mention.getString("target_id");
            if (links.isEmpty() || type == null || id == null) continue;
            var key = List.of(type, id);
            if (unavailable.contains(key)) continue;
            if (!groups.containsKey(key)) {
                try { var group = object(access, type, id); group.put("links", new com.alibaba.fastjson2.JSONArray()); groups.put(key, group); }
                catch (ResponseStatusException denied) {
                    if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
                    unavailable.add(key); continue;
                }
            }
            groups.get(key).getJSONArray("links").addAll(links);
        }
        return JSONObject.of("objects", groups.values(), "relations", directRelations(access, document.getString("space_id")).stream()
            .filter(row -> document.getString("id").equals(row.getString("sourceId")) || document.getString("id").equals(row.getString("targetId"))).toList());
    }

    private JSONObject object(QueryAccessService.Access access, String type, String id) {
        var facts = reads.liveObject(access, type, id).getList("properties", JSONObject.class);
        String label = id;
        for (String name : List.of("name", "title", "label", "名称")) {
            var found = facts.stream().filter(row -> name.equals(row.getString("name"))).findFirst();
            if (found.isPresent()) { label = found.get().getString("value"); break; }
        }
        String description = facts.stream().limit(5).map(row -> {
            String name = row.getString("label");
            return (name == null || name.isBlank() ? row.getString("name") : name) + ": " + row.getString("value");
        }).collect(java.util.stream.Collectors.joining(" · "));
        return JSONObject.of("className", type, "objectId", id, "label", label, "description", description);
    }

    /** Return incidence data rather than a quadratic expansion of document pairs. */
    public JSONObject documentGraph(QueryAccessService.Access access, JSONObject input) {
        String space = required(input, "space_id");
        var scope = reads.one(access, "space", space);
        boolean scenario = scope != null && "scenario".equals(scope.getString("scope_type"));
        var documents = new LinkedHashMap<String, JSONObject>();
        for (var value : reads.query(access, "document", eq("space_id", space), 10000)) {
            var doc = JSONObject.from(value);
            if (scenario || space.equals(doc.getString("space_id"))) documents.put(doc.getString("id"), doc);
        }
        var passages = new LinkedHashMap<String, JSONObject>();
        for (var passage : reads.filteredPassages(access, JSONObject.of("space_id", space))) {
            var doc = documents.get(passage.getString("document_id"));
            if (doc != null && "active".equals(doc.getString("state"))
                && Objects.equals(doc.getString("current_version_id"), passage.getString("version_id")))
                passages.put(passage.getString("id"), passage);
        }
        var groups = new LinkedHashMap<List<String>, JSONObject>();
        var unavailable = new java.util.HashSet<List<String>>();
        var seen = new java.util.HashSet<List<String>>();
        if (!passages.isEmpty()) for (var value : reads.query(access, "mention", and(
            in("document_id", List.copyOf(documents.keySet())), eq("state", "confirmed")), 10000)) {
            var mention = JSONObject.from(value);
            var passage = passages.get(mention.getString("passage_id"));
            if (passage == null || !"confirmed".equals(mention.getString("state"))
                || !Objects.equals(passage.getString("document_id"), mention.getString("document_id"))) continue;
            String type = mention.getString("target_class"), id = mention.getString("target_id"), text = passage.getString("text");
            Integer start = mention.getInteger("start_offset"), end = mention.getInteger("end_offset");
            if (type == null || id == null || text == null || start == null || end == null || start < 0 || end <= start || end > text.length()) continue;
            var key = List.of(type, id);
            if (unavailable.contains(key)) continue;
            if (!groups.containsKey(key)) {
                try {
                    var item = object(access, type, id);
                    item.remove("description");
                    item.put("mentions", new com.alibaba.fastjson2.JSONArray());
                    groups.put(key, item);
                } catch (ResponseStatusException denied) {
                    if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
                    unavailable.add(key); continue;
                }
            }
            if (seen.add(List.of(type, id, passage.getString("id")))) groups.get(key).getJSONArray("mentions").add(JSONObject.of(
                "documentId", passage.get("document_id"), "versionId", passage.get("version_id"), "passageId", passage.get("id")));
        }
        return JSONObject.of("documents", documents.values().stream().map(doc -> JSONObject.of("id", doc.get("id"),
            "title", doc.get("title"), "documentType", doc.get("document_type"), "state", doc.get("state"))).toList(),
            "objects", groups.values(), "relations", directRelations(access, space));
    }

    private List<JSONObject> directRelations(QueryAccessService.Access access, String space) {
        var result = new ArrayList<JSONObject>();
        com.alibaba.fastjson2.JSONArray rows;
        try { rows = reads.query(access, "document_relation", and(eq("space_id", space), eq("state", "active")), 10000); }
        catch (ResponseStatusException denied) {
            if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
            return result;
        }
        for (Object item : rows) {
            var row = JSONObject.from(item);
            var source = reads.one(access, "document", row.getString("document_id"));
            var target = reads.one(access, "document", row.getString("target_document_id"));
            result.add(JSONObject.of("id", row.get("id"), "sourceId", source.get("id"), "targetId", target.get("id"),
                "sourceTitle", source.get("title"), "targetTitle", target.get("title"), "kind", row.get("kind"), "note", row.get("note")));
        }
        return result;
    }

    private void addLink(List<JSONObject> links, JSONObject mention, List<JSONObject> passages, Map<String, JSONObject> documents) {
        var passage = passages.stream().filter(row -> Objects.equals(row.getString("id"), mention.getString("passage_id"))).findFirst().orElse(null);
        if (passage == null) return;
        var doc = documents.get(passage.getString("document_id"));
        if (doc == null || !Objects.equals(doc.getString("id"), mention.getString("document_id"))) return;
        // Missing or invalid offsets cannot be presented as a verified quotation.
        String text = passage.getString("text");
        Integer start = mention.getInteger("start_offset"), end = mention.getInteger("end_offset");
        if (text == null || start == null || end == null || start < 0 || end <= start || end > text.length()) return;
        var context = passages.stream().filter(row -> Objects.equals(row.getString("version_id"), passage.getString("version_id"))
                && Objects.equals(row.getString("document_id"), passage.getString("document_id"))
                && Math.abs(row.getIntValue("ordinal") - passage.getIntValue("ordinal")) == 1)
            .sorted(Comparator.comparingInt(row -> row.getIntValue("ordinal")))
            .map(row -> JSONObject.of("id", row.get("id"), "text", row.get("text"), "location", row.get("location"), "position", row.getIntValue("ordinal") < passage.getIntValue("ordinal") ? "before" : "after")).toList();
        links.add(JSONObject.of("id", mention.get("id"), "state", mention.get("state"), "quote", text.substring(start, end),
            "quoteStart", start, "quoteEnd", end,
            "propertyName", mention.get("property_name"), "documentId", doc.get("id"), "documentTitle", doc.get("title"),
            "documentState", doc.get("state"), "historical", !Objects.equals(doc.getString("current_version_id"), passage.getString("version_id")),
            "documentType", doc.get("document_type"), "versionId", passage.get("version_id"), "versionNo", passage.getIntValue("version_no"),
            "passageId", passage.get("id"), "text", text, "location", passage.get("location"), "context", context));
    }

    private String required(JSONObject input, String key) {
        String value = input.getString(key);
        if (value == null || value.isBlank()) throw new IllegalArgumentException(key + " is required");
        return value;
    }
}
