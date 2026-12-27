package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.util.DslUtil;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/** All returned facts pass the ordinary ontology query engine; the index is disposable. */
@Service
public class EpistemeReadService {
    @org.springframework.beans.factory.annotation.Autowired private EpistemeSpaceAccess spaceAccess;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeAuthority authority;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeSchema schema;
    private final OntologyQueryService ontology;
    private final EmbeddingService embedding;
    private final JdbcTemplate jdbc;
    private final boolean localModel;
    private final Set<String> externalLabels;
    @Value("${EPISTEME_EMBEDDING_BATCH_SIZE:8}")
    private int embeddingBatchSize = 8;
    @Value("${EPISTEME_NEIGHBOR_RELATIONSHIPS:}")
    private String neighborRelationships = "";

    public Set<String> relationshipWhitelist() {
        return java.util.Arrays.stream(neighborRelationships.split(",")).map(String::trim).filter(name -> !name.isEmpty())
            .collect(java.util.stream.Collectors.toUnmodifiableSet());
    }

    public EpistemeReadService(OntologyQueryService ontology, EmbeddingService embedding, JdbcTemplate jdbc,
            @Value("${EPISTEME_MODEL_LOCAL:false}") boolean localModel,
            @Value("${EPISTEME_EXTERNAL_LABELS:public}") String externalLabels) {
        this.ontology = ontology; this.embedding = embedding; this.jdbc = jdbc; this.localModel = localModel;
        this.externalLabels = new HashSet<>(java.util.Arrays.stream(externalLabels.split(",")).map(String::trim).filter(value -> !value.isEmpty()).toList());
    }

    public JSONArray query(QueryAccessService.Access access, String kind, JSONObject condition, int limit) {
        if (spaceAccess != null) condition = spaceAccess.resolveCondition(access.user(), kind, condition);
        String type = "episteme_" + kind;
        var fields = EpistemeSchema.TABLES.get(type);
        if (fields == null || limit < 1 || limit > 10000) throw new IllegalArgumentException("Invalid knowledge query");
        if (List.of("subscription", "notice").contains(kind))
            condition = condition == null ? eq("created_by", access.user().getId()) : and(condition, eq("created_by", access.user().getId()));
        var object = JSONObject.of("idx", 0, "variable", "member", "class", type);
        if (condition != null) object.put("conditions", JSONObject.of("properties", condition));
        var outputs = new JSONArray();
        fields.keySet().stream().filter(field -> !"model_snapshot".equals(field)).forEach(field -> outputs.add(JSONObject.of("variable", "member", "field", field, "as", field)));
        var step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
            "output", JSONObject.of("to_user", true, "fields", outputs,
                "sort", JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", "member", "field", "id", "order", "asc"))),
                "limit", JSONObject.of("count", limit)));
        var result = JSONObject.from(ontology.execute(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step))), access));
        var data = result.getJSONArray("data");
        if (data == null || data.isEmpty()) throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Invalid knowledge response");
        var page = data.getJSONObject(0);
        if (result.getBooleanValue("truncated") || page.getBooleanValue("truncated"))
            throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY, "Knowledge scope is incomplete");
        var rows = page.getJSONArray("answer");
        if ("document_relation".equals(kind)) {
            var visible = new JSONArray();
            for (Object value : rows) {
                var row = JSONObject.from(value);
                try {
                    one(access, "space", row.getString("space_id"));
                    var source = one(access, "document", row.getString("document_id"));
                    var target = one(access, "document", row.getString("target_document_id"));
                    if (java.util.Objects.equals(source.getString("space_id"), row.getString("space_id"))
                        && java.util.Objects.equals(target.getString("space_id"), row.getString("space_id"))) visible.add(row);
                } catch (ResponseStatusException denied) {
                    if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
                }
            }
            return visible;
        }
        if (List.of("source", "subscription").contains(kind)) {
            var visible = new JSONArray();
            for (Object value : rows) {
                var row = JSONObject.from(value);
                try { one(access, "space", row.getString("space_id")); visible.add(row); }
                catch (ResponseStatusException denied) {
                    if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
                }
            }
            return visible;
        }
        if (List.of("change", "source_item", "notice").contains(kind)) {
            var visible = new JSONArray();
            for (Object value : rows) {
                var row = JSONObject.from(value);
                try {
                    if ("notice".equals(kind)) one(access, "change", row.getString("change_id"));
                    else {
                        one(access, "document", row.getString("document_id"));
                        if (row.getString("version_id") != null) one(access, "version", row.getString("version_id"));
                        if ("source_item".equals(kind)) one(access, "source", row.getString("source_id"));
                        else {
                            var refs = row.getJSONArray("object_refs_json");
                            if (refs != null) for (Object ref : refs) {
                                var objectRef = JSONObject.from(ref);
                                liveObject(access, objectRef.getString("class_name"), objectRef.getString("object_id"));
                            }
                        }
                    }
                    visible.add(row);
                } catch (ResponseStatusException denied) {
                    if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
                }
            }
            return visible;
        }
        if (List.of("qa", "article", "evaluation", "evaluation_run", "feedback", "proposal").contains(kind)) {
            return readableRecords(access, kind, rows);
        }
        return rows;
    }

    /** Revalidate distinct sources per request, without retaining grants across requests. */
    private JSONArray readableRecords(QueryAccessService.Access access, String kind, JSONArray rows) {
        var candidates = new LinkedHashMap<JSONObject, JSONArray>();
        var passageIds = new HashSet<String>();
        var documentIds = new HashSet<String>();
        var questionIds = new HashSet<String>();
        for (Object value : rows) {
            var row = JSONObject.from(value);
            if ("qa".equals(kind) && row.getString("fact_sources_json") != null && !"[]".equals(row.getString("fact_sources_json"))
                && !access.user().getId().equals(row.getString("created_by"))) continue;
            if ("feedback".equals(kind) && row.getString("qa_id") != null) {
                questionIds.add(row.getString("qa_id"));
                candidates.put(row, new JSONArray());
                continue;
            }
            var sources = "feedback".equals(kind)
                ? JSONArray.of(JSONObject.of("passage_id", row.get("passage_id"), "document_id", row.get("document_id")))
                : row.getString("sources_json") == null ? new JSONArray() : JSONArray.parseArray(row.getString("sources_json"));
            candidates.put(row, sources);
            for (Object source : sources) {
                var evidence = JSONObject.from(source);
                if (evidence.getString("passage_id") != null) passageIds.add(evidence.getString("passage_id"));
                if (evidence.getString("document_id") != null) documentIds.add(evidence.getString("document_id"));
            }
        }
        var readablePassages = readableRecordSourceIds(access, "passage", passageIds);
        var readableDocuments = readableRecordSourceIds(access, "document", documentIds);
        var readableQuestions = readableRecordSourceIds(access, "qa", questionIds);
        var deletedDocuments = new HashSet<String>();
        var missingDocuments = new HashSet<>(documentIds);
        missingDocuments.removeAll(readableDocuments);
        if (spaceAccess != null && access.grant() == null && !missingDocuments.isEmpty()) {
            try {
                for (Object value : deletedDocuments(access, in("id", new ArrayList<>(missingDocuments)), false))
                    deletedDocuments.add(JSONObject.from(value).getString("id"));
            } catch (ResponseStatusException denied) {
                if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
            }
        }
        var deletedPassages = deletedDocuments.isEmpty() ? Set.<String>of()
            : readableDeletedPassageIds(access, deletedDocuments, passageIds);
        var visible = new JSONArray();
        for (var entry : candidates.entrySet()) {
            var row = entry.getKey();
            if ("feedback".equals(kind) && row.getString("qa_id") != null) {
                if (readableQuestions.contains(row.getString("qa_id"))) visible.add(row);
                continue;
            }
            boolean allowed = true;
            var deletedSources = new HashSet<String>();
            for (Object source : entry.getValue()) {
                var evidence = JSONObject.from(source);
                if (deletedDocuments.contains(evidence.getString("document_id")) && deletedPassages.contains(evidence.getString("passage_id"))) {
                    deletedSources.add(evidence.getString("document_id"));
                    continue;
                }
                if (!readablePassages.contains(evidence.getString("passage_id"))
                        || !readableDocuments.contains(evidence.getString("document_id"))) {
                    allowed = false;
                    break;
                }
            }
            if (allowed) {
                if (!deletedSources.isEmpty()) row.put("deleted_source_ids", deletedSources);
                visible.add(row);
            }
        }
        return visible;
    }

    /** Validate original passage field/row access without making deleted evidence available to retrieval. */
    Set<String> readableDeletedPassageIds(QueryAccessService.Access access, Set<String> documentIds, Set<String> passageIds) {
        var scoped = spaceAccess.deletedMetadataAccess(access, false);
        var permission = scoped.permission();
        permission.getRequiredRowPermissions().put("episteme_passage", in("document_id", new ArrayList<>(documentIds)));
        var sourceAccess = new QueryAccessService.Access(scoped.user(), permission, scoped.grant(), scoped.credential(), scoped.expiresAt(),
            scoped.classNames(), scoped.target(), scoped.executionUserId(), scoped.initiatorUserId(), scoped.originSessionToken());
        return readableRecordSourceIds(sourceAccess, "passage", passageIds);
    }

    private Set<String> readableRecordSourceIds(QueryAccessService.Access access, String kind, Set<String> ids) {
        var readable = new HashSet<String>();
        var distinct = new ArrayList<>(ids);
        for (int offset = 0; offset < distinct.size(); offset += 250) {
            try {
                for (Object value : query(access, kind, in("id", distinct.subList(offset, Math.min(offset + 250, distinct.size()))), 250))
                    readable.add(JSONObject.from(value).getString("id"));
            } catch (ResponseStatusException denied) {
                if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
            }
        }
        return readable;
    }

    /** Reads only document metadata; deleted source files and passages remain inaccessible. */
    public JSONArray deletedDocuments(QueryAccessService.Access access, JSONObject condition, boolean managersOnly) {
        return query(spaceAccess.deletedMetadataAccess(access, managersOnly), "document", condition, 10000);
    }

    public JSONObject one(QueryAccessService.Access access, String kind, String id) {
        var rows = query(access, kind, eq("id", id), 2);
        if (rows == null || rows.size() != 1) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Knowledge object is unavailable");
        return rows.getJSONObject(0);
    }

    public void requireEgress(JSONObject document) {
        requireEgress(document, true);
    }

    public void requireEgress(JSONObject document, boolean model) {
        if (!document.containsKey("labels")) throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Document labels are unavailable for egress authorization");
        String labels = document.getString("labels");
        if (model && localModel) return;
        var values = labels == null ? List.<String>of() : com.alibaba.fastjson2.JSON.parseArray(labels, String.class);
        if (!externalLabels.containsAll(values))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Document labels prohibit model or external egress");
    }

    public static JSONObject eq(String field, Object value) { return JSONObject.of("field", field, "operator", "=", "value", value); }
    public static JSONObject in(String field, List<?> values) { return JSONObject.of("field", field, "operator", "in", "value", values); }
    public static JSONObject and(JSONObject... conditions) { return JSONObject.of("operator", "logic", "and", List.of(conditions)); }

    public Map<String, Boolean> capabilities(QueryAccessService.Access access) {
        var classes = (List<?>) ontology.rule(access).get("classDef");
        var names = new HashSet<String>();
        for (Object item : classes) names.add(JSONObject.from(item).getString("className"));
        return Map.of("document", names.contains("episteme_document"), "passage", names.contains("episteme_passage"),
            "term", names.contains("episteme_term"), "search", names.containsAll(List.of("episteme_document", "episteme_passage")),
            "qa", names.contains("episteme_qa"), "article", names.contains("episteme_article"), "evaluation", names.contains("episteme_evaluation"),
            "objectKnowledge", names.containsAll(List.of("episteme_document", "episteme_passage", "episteme_mention", "episteme_assertion")));
    }

    /** Readable knowledge space choices for the caller, formatted as panel form select options. */
    public List<JSONObject> readableSpaceOptions(String domainId, String userId) {
        if (!schema.isInstalled(domainId)) return List.of();
        var access = authority.access(new QueryAccessService.GrantUser(userId, domainId));
        var classes = (List<?>) ontology.rule(access).get("classDef");
        boolean readable = classes != null && classes.stream()
            .map(JSONObject::from)
            .anyMatch(item -> "episteme_space".equals(item.getString("className")));
        if (!readable) return List.of();
        var options = new ArrayList<JSONObject>();
        for (Object value : query(access, "space", null, 10000)) {
            var row = JSONObject.from(value);
            var option = new JSONObject();
            option.put("value", row.getString("id"));
            option.put("label", row.getString("title"));
            option.put("description", null);
            option.put("disabled", false);
            option.put("disabledReason", null);
            options.add(option);
        }
        return options;
    }

    /** Only readable terms in model-eligible spaces can inform natural-language queries. */
    public List<JSONObject> reasoningTerms(QueryAccessService.Access access, String question, List<String> scope, int limit) {
        if (question == null || question.isBlank() || limit < 1) return List.of();
        var rule = (List<?>) ontology.rule(access).get("classDef");
        var types = new HashMap<String, JSONObject>();
        for (Object item : rule) {
            var definition = JSONObject.from(item);
            types.put(definition.getString("className"), definition);
        }
        if (!types.keySet().containsAll(Set.of("episteme_space", "episteme_term"))) return List.of();
        var result = new java.util.LinkedHashSet<JSONObject>();
        var modelSpaces = new HashMap<String, Boolean>();
        String normalized = question.toLowerCase(java.util.Locale.ROOT);
        for (Object item : query(access, "term", null, 10000)) {
            var term = JSONObject.from(item);
            String text = term.getString("text"), kind = term.getString("target_kind");
            String type = term.getString("target_class"), id = term.getString("target_id");
            var definition = types.get(type);
            if (text == null || text.isBlank() || !normalized.contains(text.toLowerCase(java.util.Locale.ROOT))
                || kind == null || definition == null || (scope != null && !scope.isEmpty() && !scope.contains(type))) continue;
            var attrs = definition.getJSONArray("attrs").stream().map(JSONObject::from).toList();
            if ("property".equals(kind) && attrs.stream().noneMatch(a -> java.util.Objects.equals(id, a.getString("name")))) continue;
            if (!Set.of("type", "property", "object").contains(kind)) continue;
            if (!modelSpaces.computeIfAbsent(term.getString("space_id"), space -> {
                if (space == null) return false;
                try {
                    requireEgress(one(access, "space", space));
                    return true;
                } catch (ResponseStatusException error) {
                    if (error.getStatusCode().value() == 403 || error.getStatusCode().value() == 404) return false;
                    throw error;
                }
            })) continue;
            if ("object".equals(kind)) {
                String key = DslUtil.getPrimaryKey(definition);
                if (id == null || !isVisibleObject(access, type, key, id)) continue;
            }
            result.add(JSONObject.of("term", text, "kind", kind, "className", type, "target", id));
            if (result.size() == limit) break;
        }
        return List.copyOf(result);
    }

    private boolean isVisibleObject(QueryAccessService.Access access, String type, String key, String id) {
        var object = JSONObject.of("idx", 0, "variable", "member", "class", type,
            "conditions", JSONObject.of("properties", eq(key, id)));
        var step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
            "output", JSONObject.of("to_user", true, "fields", JSONArray.of(JSONObject.of("variable", "member", "field", key, "as", "id")),
                "limit", JSONObject.of("count", 1)));
        var result = JSONObject.from(ontology.execute(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step))), access));
        var data = result.getJSONArray("data");
        return data != null && !data.isEmpty() && data.getJSONObject(0).getJSONArray("answer") != null
            && !data.getJSONObject(0).getJSONArray("answer").isEmpty();
    }

    /** Candidate names and identities are read through the same row/field permissions as a query. */
    public List<JSONObject> candidates(QueryAccessService.Access access, String text) {
        if (text == null || text.length() > 4_000_000) throw new IllegalArgumentException("Invalid candidate text");
        var result = new ArrayList<JSONObject>();
        var identifiers = new HashSet<String>();
        for (Object item : (List<?>) ontology.rule(access).get("classDef")) {
            var definition = JSONObject.from(item);
            String type = definition.getString("className");
            if (type.startsWith("episteme_")) continue;
            var attrs = definition.getJSONArray("attrs");
            String key = DslUtil.getPrimaryKey(definition);
            var names = attrs.stream().map(JSONObject::from).map(attr -> attr.getString("name"))
                .filter(name -> List.of("name", "title", "label", "account", "code", "名称").contains(name)).toList();
            var fields = new JSONArray();
            fields.add(JSONObject.of("variable", "candidate", "field", key, "as", "id"));
            for (String name : names) fields.add(JSONObject.of("variable", "candidate", "field", name, "as", name));
            var step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(
                JSONObject.of("idx", 0, "variable", "candidate", "class", type))))),
                "output", JSONObject.of("to_user", true, "fields", fields, "limit", JSONObject.of("count", 10000)));
            var response = JSONObject.from(ontology.execute(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step))), access));
            var page = response.getJSONArray("data").getJSONObject(0);
            if (response.getBooleanValue("truncated") || page.getBooleanValue("truncated"))
                throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY, "Candidate scope requires a narrower ontology");
            for (Object value : page.getJSONArray("answer")) {
                var row = JSONObject.from(value);
                for (String field : java.util.stream.Stream.concat(java.util.stream.Stream.of("id"), names.stream()).toList()) {
                    String alias = row.getString(field);
                    // Bare numeric identifiers in financial tables are not evidence of an ontology object.
                    // Explicit space terms remain available for intentionally numeric aliases.
                    if (alias != null && alias.length() >= 2 && !alias.matches("[\\p{N}\\s.,+%/-]+")
                        && !genericObjectLabel(alias) && EpistemeExtraction.mentionOffset(text, alias, 0) >= 0) {
                        var candidate = JSONObject.of("text", alias, "target_kind", "object", "target_class", type, "target_id", row.getString("id"));
                        result.add(candidate);
                        if (List.of("id", "account", "code").contains(field)) identifiers.add(candidateIdentity(candidate));
                    }
                }
            }
        }
        var targets = new HashMap<String, Set<String>>();
        for (var candidate : result) targets.computeIfAbsent(candidate.getString("text"), ignored -> new HashSet<>())
            .add(candidate.getString("target_class") + "\0" + candidate.getString("target_id"));
        // Highly ambiguous names require an explicit curated term; IDs and codes remain usable.
        result.removeIf(candidate -> targets.get(candidate.getString("text")).size() > 8 && !identifiers.contains(candidateIdentity(candidate)));
        return result;
    }

    private static String candidateIdentity(JSONObject candidate) {
        return candidate.getString("text") + "\0" + candidate.getString("target_class") + "\0" + candidate.getString("target_id");
    }

    private static boolean genericObjectLabel(String alias) {
        // Status/category values need a curated space term before they can identify an object.
        return Set.of("在职", "离职", "离校", "退休", "正常", "异常", "启用", "停用", "是", "否", "其他", "未知",
            "active", "inactive", "enabled", "disabled", "normal", "unknown", "other", "yes", "no")
            .contains(alias.strip().toLowerCase(java.util.Locale.ROOT));
    }

    public List<JSONObject> objectTypes(QueryAccessService.Access access) {
        var result = new ArrayList<JSONObject>();
        var rule = ontology.rule(access);
        var relationshipRules = JSONObject.from(rule.getOrDefault("relationship_rule", Map.of()));
        for (Object value : (List<?>) rule.get("classDef")) {
            var type = JSONObject.from(value); String name = type.getString("className");
            if (name.startsWith("episteme_") || name.startsWith("platform:")) continue;
            var attrs = type.getJSONArray("attrs");
            String key = DslUtil.getPrimaryKey(type);
            var predicates = new ArrayList<JSONObject>();
            attrs.stream().map(JSONObject::from).forEach(attr -> predicates.add(JSONObject.of("name", attr.getString("name"), "label", attr.getString("showName"), "kind", "property")));
            relationshipRules.forEach((predicate, relationValue) -> {
                var relationship = JSONObject.from(relationValue);
                if (name.equals(relationship.getString("fromclass"))) predicates.add(JSONObject.of("name", predicate,
                    "label", relationship.getString("showName"), "kind", "relationship"));
            });
            result.add(JSONObject.of("name", name, "label", type.getString("showName"), "primaryKey", key,
                "properties", attrs.stream().map(JSONObject::from).map(attr -> JSONObject.of("name", attr.getString("name"), "label", attr.getString("showName"))).toList(),
                "predicates", predicates));
        }
        return result;
    }

    public JSONObject objectOptions(QueryAccessService.Access access, String type, String query, int limit) {
        var definition = objectTypes(access).stream().filter(row -> type.equals(row.getString("name"))).findFirst()
            .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Object type is unavailable"));
        if (limit < 1 || limit > 50 || query == null || query.length() > 200) throw new IllegalArgumentException("Invalid object search");
        String key = definition.getString("primaryKey");
        var properties = definition.getJSONArray("properties").stream().map(JSONObject::from).toList();
        var names = properties.stream().filter(row -> List.of("name", "title", "label", "account", "code", "姓名", "名称").contains(row.getString("name")))
            .map(row -> row.getString("name")).distinct().limit(5).toList();
        var object = JSONObject.of("idx", 0, "variable", "candidate", "class", type);
        if (!query.isBlank()) {
            var conditions = new JSONArray();
            for (String field : java.util.stream.Stream.concat(java.util.stream.Stream.of(key), names.stream()).distinct().toList())
                conditions.add(JSONObject.of("field", field, "operator", "like", "value", "%" + query.replace("%", "\\%").replace("_", "\\_") + "%", "escape", "\\"));
            object.put("conditions", JSONObject.of("properties", JSONObject.of("operator", "logic", "or", conditions)));
        }
        var outputs = new JSONArray(); outputs.add(JSONObject.of("variable", "candidate", "field", key, "as", "id"));
        names.forEach(name -> outputs.add(JSONObject.of("variable", "candidate", "field", name, "as", name)));
        var step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
            "output", JSONObject.of("to_user", true, "fields", outputs, "sort", JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", "candidate", "field", key, "order", "asc"))), "limit", JSONObject.of("count", limit)));
        var response = JSONObject.from(ontology.execute(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step))), access));
        var page = response.getJSONArray("data").getJSONObject(0);
        return JSONObject.of("items", page.getJSONArray("answer").stream().map(JSONObject::from).map(row -> {
            String label = names.stream().filter(name -> !List.of("account", "code").contains(name)).map(row::getString).filter(name -> name != null && !name.isBlank()).findFirst().orElse(row.getString("id"));
            return JSONObject.of("id", row.get("id"), "label", label, "description", names.stream().map(row::getString).filter(value -> value != null && !value.equals(label)).distinct().collect(java.util.stream.Collectors.joining(" · ")));
        }).toList(), "truncated", response.getBooleanValue("truncated") || page.getBooleanValue("truncated"));
    }

    public JSONObject liveObject(QueryAccessService.Access access, String type, String id) {
        var definition = objectTypes(access).stream().filter(row -> type.equals(row.getString("name"))).findFirst()
            .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Object type is unavailable"));
        var fields = new JSONArray();
        var properties = definition.getJSONArray("properties").stream().map(JSONObject::from).toList();
        properties.forEach(property -> fields.add(JSONObject.of("variable", "member", "field", property.get("name"), "as", property.get("name"))));
        var object = queryObject(0, "member", type, definition.getString("primaryKey"), id);
        var rows = businessRows(access, JSONObject.of("objects", List.of(object)), fields, 1);
        if (rows.isEmpty()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Business object is unavailable");
        var values = rows.getJSONObject(0);
        return JSONObject.of("properties", properties.stream().filter(property -> values.get(property.getString("name")) != null)
            .map(property -> JSONObject.of("name", property.get("name"), "label", property.get("label"), "value", values.get(property.getString("name")))).toList());
    }

    public List<JSONObject> objectCoverage(QueryAccessService.Access access, String space) {
        var current = passages(access, space, null, null).stream().map(row -> row.getString("id")).collect(java.util.stream.Collectors.toSet());
        var mounted = new HashMap<String, Set<String>>();
        if (!current.isEmpty()) for (var item : query(access, "mention", eq("state", "confirmed"), 10000)) {
            var mention = JSONObject.from(item);
            if (current.contains(mention.getString("passage_id")))
                mounted.computeIfAbsent(mention.getString("target_class"), key -> new HashSet<>()).add(mention.getString("target_id"));
        }
        var result = new ArrayList<JSONObject>();
        for (var type : objectTypes(access)) {
            String name = type.getString("name"), primary = type.getString("primaryKey");
            try {
                var ids = mounted.getOrDefault(name, Set.of());
                var field = JSONObject.of("variable", "member", "field", primary, "function", "count", "distinct", true, "as", "total");
                var root = queryObject(0, "member", name, primary, null);
                var rows = businessRows(access, JSONObject.of("objects", List.of(root)), JSONArray.of(field), 1);
                int total = rows.isEmpty() ? 0 : rows.getJSONObject(0).getIntValue("total");
                int covered = 0;
                if (!ids.isEmpty()) {
                    root.put("conditions", JSONObject.of("properties", in(primary, List.copyOf(ids))));
                    var matched = businessRows(access, JSONObject.of("objects", List.of(root)), JSONArray.of(field), 1);
                    if (!matched.isEmpty()) covered = matched.getJSONObject(0).getIntValue("total");
                }
                result.add(JSONObject.of("className", name, "label", type.get("label"), "covered", covered, "total", total, "status", "ok"));
            } catch (RuntimeException error) {
                var failure = io.ontomato.dataengine.service.impl.LiveInstanceGraph.classifyClassFailure(error);
                if ("CLASS_READ_FAILED".equals(failure.reasonCode())) throw error;
                result.add(JSONObject.of("className", name, "label", type.get("label"), "covered", null, "total", null,
                    "status", failure.status(), "reasonCode", failure.reasonCode()));
            }
        }
        return result;
    }

    public boolean relationshipExists(QueryAccessService.Access access, String type, String id, String predicate, String targetType, String targetId) {
        var types = new HashMap<String, JSONObject>();
        objectTypes(access).forEach(row -> types.put(row.getString("name"), row));
        if (!types.containsKey(type) || !types.containsKey(targetType))
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Relationship endpoint is unavailable");
        var schema = JSONObject.from(ontology.schema(List.of(type, targetType), access));
        if (schema.getJSONArray("relationships").stream().map(JSONObject::from).noneMatch(relation ->
            predicate.equals(relation.getString("name")) && type.equals(relation.getString("fromclass")) && targetType.equals(relation.getString("toclass"))))
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Relationship is unavailable");
        var objects = List.of(queryObject(0, "source", type, types.get(type).getString("primaryKey"), id),
            queryObject(1, "target", targetType, types.get(targetType).getString("primaryKey"), targetId));
        var relationship = List.of(JSONObject.of("from", 0, "to", 1, "type", List.of(predicate), "min_hops", 1, "max_hops", 1));
        var fields = JSONArray.of(JSONObject.of("variable", "target", "field", types.get(targetType).get("primaryKey"), "as", "id"));
        return !businessRows(access, JSONObject.of("objects", objects, "relationship", relationship), fields, 1).isEmpty();
    }

    public boolean propertyConflict(QueryAccessService.Access access, JSONObject assertion) {
        if (assertion.get("object_id") != null || assertion.getString("value_json") == null) return false;
        String type = assertion.getString("subject_class"), property = assertion.getString("predicate");
        var definition = objectTypes(access).stream().filter(row -> type.equals(row.getString("name"))).findFirst().orElse(null);
        if (definition == null || definition.getJSONArray("properties").stream().map(JSONObject::from).noneMatch(p -> property.equals(p.getString("name"))))
            return false;
        var root = queryObject(0, "member", type, definition.getString("primaryKey"), assertion.getString("subject_id"));
        var field = JSONObject.of("variable", "member", "field", property, "as", "value");
        var rows = businessRows(access, JSONObject.of("objects", List.of(root)), JSONArray.of(field), 1);
        Object live = rows.isEmpty() ? null : rows.getJSONObject(0).get("value");
        Object claimed = com.alibaba.fastjson2.JSON.parse(assertion.getString("value_json"));
        if (live == null || claimed == null) return false;
        if (live instanceof Number && claimed instanceof Number)
            return new java.math.BigDecimal(live.toString()).compareTo(new java.math.BigDecimal(claimed.toString())) != 0;
        return !java.util.Objects.equals(live, claimed);
    }

    public List<JSONObject> neighbors(QueryAccessService.Access access, String type, String id, Set<String> whitelist) {
        if (whitelist != null && whitelist.isEmpty()) return List.of();
        var types = new HashMap<String, JSONObject>();
        objectTypes(access).forEach(row -> types.put(row.getString("name"), row));
        if (!types.containsKey(type)) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Object type is unavailable");
        var schema = JSONObject.from(ontology.schema(List.of(type), access));
        var relationships = schema.getJSONArray("relationships");
        var result = new ArrayList<JSONObject>();
        if (relationships == null) return result;
        for (var value : relationships) {
            var relation = JSONObject.from(value);
            String name = relation.getString("name");
            if (whitelist != null && !whitelist.contains(name)) continue;
            String from = relation.getString("fromclass"), to = relation.getString("toclass");
            if (!types.containsKey(from) || !types.containsKey(to)) continue;
            if (type.equals(from)) appendNeighbors(access, types, result, id, name, from, to, true);
            if (type.equals(to)) appendNeighbors(access, types, result, id, name, from, to, false);
            if (result.size() >= 30) break;
        }
        return result.stream().distinct().limit(30).toList();
    }

    private void appendNeighbors(QueryAccessService.Access access, Map<String, JSONObject> types, List<JSONObject> result,
            String id, String relation, String from, String to, boolean outgoing) {
        String target = outgoing ? to : from;
        String fromKey = types.get(from).getString("primaryKey"), toKey = types.get(to).getString("primaryKey");
        var objects = List.of(queryObject(0, "source", from, fromKey, outgoing ? id : null),
            queryObject(1, "target", to, toKey, outgoing ? null : id));
        var relationships = List.of(JSONObject.of("from", 0, "to", 1, "type", List.of(relation), "min_hops", 1, "max_hops", 1));
        var columns = JSONArray.of(JSONObject.of("variable", outgoing ? "target" : "source", "field", outgoing ? toKey : fromKey, "as", "id"));
        var rows = businessRows(access, JSONObject.of("objects", objects, "relationship", relationships), columns, 30);
        for (var row : rows) {
            String key = JSONObject.from(row).getString("id");
            if (key != null) result.add(JSONObject.of("class_name", target, "object_id", key, "relationship", relation));
        }
    }

    private static JSONObject queryObject(int index, String variable, String type, String key, String id) {
        var object = JSONObject.of("idx", index, "variable", variable, "class", type);
        if (id != null) object.put("conditions", JSONObject.of("properties", eq(key, id)));
        return object;
    }

    private JSONArray businessRows(QueryAccessService.Access access, JSONObject pattern, JSONArray columns, int limit) {
        var step = JSONObject.of("graph", JSONObject.of("patterns", List.of(pattern)),
            "output", JSONObject.of("to_user", true, "fields", columns, "limit", JSONObject.of("count", limit)));
        var response = JSONObject.from(ontology.execute(JSONObject.of("answer", JSONObject.of("steps", List.of(step))), access));
        var data = response.getJSONArray("data");
        if (data == null || data.isEmpty() || data.getJSONObject(0).getJSONArray("answer") == null)
            throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Invalid business query response");
        return data.getJSONObject(0).getJSONArray("answer");
    }

    private Map<String, JSONObject> activeDocuments(QueryAccessService.Access access, String space) {
        return documentsForSearch(access, space, "active");
    }

    private Map<String, JSONObject> documentsForSearch(QueryAccessService.Access access, String space, String state) {
        var result = new HashMap<String, JSONObject>();
        for (Object item : query(access, "document", and(eq("space_id", space), eq("state", state)), 10000)) {
            var doc = JSONObject.from(item);
            String from = doc.getString("effective_from"), to = doc.getString("effective_to");
            Instant now = Instant.now();
            if ("active".equals(state) && from != null && !from.isBlank() && Instant.parse(from).isAfter(now)) continue;
            if ("active".equals(state) && to != null && !to.isBlank() && !Instant.parse(to).isAfter(now)) continue;
            if (doc.getString("current_version_id") == null) {
                var versions = query(access, "version", eq("document_id", doc.getString("id")), 10000).stream().map(JSONObject::from)
                    .filter(version -> "indexed".equals(version.getString("processing_state")))
                    .sorted((a, b) -> Integer.compare(b.getIntValue("version_no"), a.getIntValue("version_no"))).toList();
                if (versions.isEmpty()) continue;
                doc.put("current_version_id", versions.getFirst().getString("id"));
                doc.put("current_parse_revision", versions.getFirst().getIntValue("parse_revision"));
            }
            result.put(doc.getString("id"), doc);
        }
        return result;
    }

    public List<JSONObject> passages(QueryAccessService.Access access, String space, List<String> objects, String type) {
        return passages(access, space, objects, type, "active");
    }

    public List<JSONObject> passages(QueryAccessService.Access access, String space, List<String> objects, String type, String state) {
        var docs = documentsForSearch(access, space, state);
        if (docs.isEmpty()) return List.of();
        Set<String> mounted = null;
        if (objects != null || type != null) {
            mounted = new HashSet<>();
            var conditions = new ArrayList<JSONObject>(); conditions.add(eq("state", "confirmed"));
            if (objects != null) {
                if (objects.isEmpty()) return List.of();
                conditions.add(in("target_id", objects));
            }
            if (type != null) conditions.add(eq("target_class", type));
            for (Object item : query(access, "mention", and(conditions.toArray(JSONObject[]::new)), 10000))
                mounted.add(JSONObject.from(item).getString("passage_id"));
        }
        var result = new ArrayList<JSONObject>();
        for (Object item : query(access, "passage", in("document_id", List.copyOf(docs.keySet())), 10000)) {
            var passage = JSONObject.from(item); var doc = docs.get(passage.getString("document_id"));
            if (doc == null || !passage.getString("version_id").equals(doc.getString("current_version_id"))) continue;
            if (doc.get("current_parse_revision") != null && passage.getIntValue("parse_revision") != doc.getIntValue("current_parse_revision")) continue;
            if (mounted != null && !mounted.contains(passage.getString("id"))) continue;
            result.add(passage);
        }
        return result;
    }

    public Map<String, Object> rebuild(QueryAccessService.Access access, String space) {
        var passages = new ArrayList<JSONObject>();
        for (String state : List.of("active", "offline", "draft"))
            passages.addAll(filteredPassages(access, JSONObject.of("space_id", space, "state", state, "version_scope", "all")));
        var docs = new HashMap<String, JSONObject>();
        for (String state : List.of("active", "offline", "draft")) docs.putAll(documentsForSearch(access, space, state));
        return index(access, space, passages, docs.values().stream().filter(this::modelEligible)
            .map(doc -> doc.getString("id")).collect(java.util.stream.Collectors.toSet()));
    }

    public Map<String, Object> updateIndex(QueryAccessService.Access access, String documentId) {
        var document = one(access, "document", documentId);
        String space = document.getString("space_id");
        return index(access, space, passages(access, space, null, null).stream()
            .filter(passage -> documentId.equals(passage.getString("document_id"))).toList(),
            modelEligible(document) ? Set.of(documentId) : Set.of());
    }

    public Map<String, Object> indexStatus(QueryAccessService.Access access, String space) {
        one(access, "space", space);
        var passages = filteredPassages(access, JSONObject.of("space_id", space)).stream()
            .filter(EpistemeReadService::searchable).toList();
        var eligibleDocuments = documentsForSearch(access, space, "active").values().stream().filter(this::modelEligible)
            .map(doc -> doc.getString("id")).collect(java.util.stream.Collectors.toSet());
        var eligible = passages.stream().filter(row -> eligibleDocuments.contains(row.getString("document_id"))).toList();
        var selection = embedding.selection(access.user().getDomainId());
        String table = EpistemeSchema.table(access.user().getDomainId(), "episteme_index");
        var exists = jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, table);
        List<Map<String, Object>> generations = !Boolean.TRUE.equals(exists) || passages.isEmpty() ? List.of()
            : jdbc.queryForList("SELECT model_ref,dimensions,COUNT(*) AS passages FROM " + table
                + " WHERE id=ANY(?) GROUP BY model_ref,dimensions", new org.springframework.jdbc.support.SqlArrayValue("text", passages.stream().map(row -> row.getString("id")).toArray()));
        long indexed = !Boolean.TRUE.equals(exists) || eligible.isEmpty() ? 0 : jdbc.queryForObject(
            "SELECT COUNT(*) FROM " + table + " WHERE id=ANY(?) AND model_ref=? AND embedding IS NOT NULL", Long.class,
            new org.springframework.jdbc.support.SqlArrayValue("text", eligible.stream().map(row -> row.getString("id")).toArray()), selection.getModelId());
        return Map.of("model", selection.getModelId(), "passages", passages.size(), "indexed", indexed,
            "eligible", eligible.size(), "blockedByPolicy", passages.size() - eligible.size(),
            "needsRebuild", indexed < eligible.size(), "generations", generations,
            "scopeLimited", passages.size() >= 10000);
    }

    public Map<String, Object> indexVersion(QueryAccessService.Access access, String documentId, String versionId) {
        var document = one(access, "document", documentId);
        var version = one(access, "version", versionId);
        if (!documentId.equals(version.getString("document_id"))) throw new IllegalArgumentException("Version belongs to another document");
        var passages = query(access, "passage", and(eq("version_id", versionId), eq("parse_revision", version.get("parse_revision"))), 10000)
            .stream().map(JSONObject::from).toList();
        return index(access, document.getString("space_id"), passages, modelEligible(document) ? Set.of(documentId) : Set.of());
    }

    private boolean modelEligible(JSONObject document) {
        try {
            requireEgress(document);
            return true;
        } catch (ResponseStatusException denied) {
            if (denied.getStatusCode() != HttpStatus.FORBIDDEN) throw denied;
            return false;
        }
    }

    private static String indexText(JSONObject passage) {
        return passage.getString("retrieval_text") == null ? passage.getString("text") : passage.getString("retrieval_text");
    }

    private static boolean searchable(JSONObject passage) {
        return !"false".equals(passage.getString("retrieval_enabled")) && !"parent".equals(passage.getString("kind"))
            && !"".equals(passage.getString("retrieval_text"));
    }

    private Map<String, Object> index(QueryAccessService.Access access, String space, List<JSONObject> source, Set<String> modelDocuments) {
        if (embeddingBatchSize < 1 || embeddingBatchSize > 64) throw new IllegalArgumentException("Embedding batch size must be between 1 and 64");
        var passages = source.stream().filter(EpistemeReadService::searchable).toList();
        var embeddable = passages.stream().filter(row -> modelDocuments.contains(row.getString("document_id"))).toList();
        String domain = access.user().getDomainId();
        var generation = embeddable.isEmpty() ? null : embedding.selection(domain);
        var vectors = new HashMap<String, float[]>();
        if (generation != null) {
            for (int start = 0; start < embeddable.size(); start += embeddingBatchSize) {
                var batch = embeddable.subList(start, Math.min(start + embeddingBatchSize, embeddable.size()));
                // Recheck all documents about to leave the owner boundary, including changes during a rebuild.
                batch.stream().map(row -> row.getString("document_id")).distinct()
                    .forEach(id -> requireEgress(one(access, "document", id)));
                var embedded = embedding.embedAll(generation, batch.stream().map(EpistemeReadService::indexText).toList(), domain);
                for (int i = 0; i < batch.size(); i++) vectors.put(batch.get(i).getString("id"), embedded.get(i));
            }
            if (!generation.equals(embedding.selection(domain)))
                throw new IllegalStateException("Embedding model changed before the index could be saved");
        }
        String table = EpistemeSchema.table(domain, "episteme_index");
        jdbc.execute("CREATE EXTENSION IF NOT EXISTS vector");
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + table + " (id text PRIMARY KEY,space_id text NOT NULL,version_id text NOT NULL,lexical tsvector NOT NULL,embedding vector,model_ref text,dimensions integer)");
        jdbc.execute("CREATE INDEX IF NOT EXISTS episteme_index_lexical ON " + table + " USING gin (lexical)");
        jdbc.execute("CREATE INDEX IF NOT EXISTS episteme_index_generation ON " + table + " (space_id, model_ref, dimensions, version_id)");
        var values = new ArrayList<Object[]>();
        for (var row : passages) {
            var vector = vectors.get(row.getString("id"));
            values.add(new Object[] { row.getString("id"), space, row.getString("version_id"), tokenize(indexText(row)),
                vector == null ? null : new com.pgvector.PGvector(vector), vector == null ? null : generation.getModelId(),
                vector == null ? null : vector.length });
        }
        var tx = new org.springframework.transaction.support.TransactionTemplate(new org.springframework.jdbc.datasource.DataSourceTransactionManager(jdbc.getDataSource()));
        tx.executeWithoutResult(status -> {
            if (!values.isEmpty()) jdbc.batchUpdate("INSERT INTO " + table + " (id,space_id,version_id,lexical,embedding,model_ref,dimensions) VALUES (?,?,?,to_tsvector('simple',?),?::vector,?,?)"
                + " ON CONFLICT(id) DO UPDATE SET space_id=EXCLUDED.space_id,lexical=EXCLUDED.lexical,embedding=EXCLUDED.embedding,model_ref=EXCLUDED.model_ref,dimensions=EXCLUDED.dimensions", values);
        });
        return Map.of("passages", passages.size(), "model", generation == null ? "" : generation.getModelId());
    }

    /** Application-side CJK unigrams/bigrams work without PostgreSQL tokenizer extensions. */
    public static String tokenize(String text) {
        var result = new StringBuilder(text.toLowerCase(java.util.Locale.ROOT).replaceAll("[^\\p{L}\\p{N}_]+", " "));
        int[] codepoints = text.codePoints().toArray();
        for (int i = 0; i < codepoints.length; i++) {
            if (Character.UnicodeScript.of(codepoints[i]) == Character.UnicodeScript.HAN) {
                result.append(' ').appendCodePoint(codepoints[i]);
                if (i + 1 < codepoints.length && Character.UnicodeScript.of(codepoints[i+1]) == Character.UnicodeScript.HAN)
                    result.append(' ').appendCodePoint(codepoints[i]).appendCodePoint(codepoints[i+1]);
            }
        }
        return result.toString();
    }

    public List<JSONObject> filteredPassages(QueryAccessService.Access access, JSONObject input) {
        String space = input.getString("space_id");
        String state = input.getString("state"); if (state == null) state = "active";
        if (!Set.of("active", "draft", "offline").contains(state)) throw new IllegalArgumentException("Invalid document lifecycle filter");
        String scope = input.getString("version_scope"); if (scope == null) scope = "current";
        if (!Set.of("current", "history", "all").contains(scope)) throw new IllegalArgumentException("Invalid version scope");
        var requested = input.getList("version_ids", String.class);
        if (requested != null && (requested.size() > 100 || requested.isEmpty())) throw new IllegalArgumentException("Invalid version selection");
        var docs = documentsForSearch(access, space, state);
        if (docs.isEmpty()) return List.of();
        var versions = new HashMap<String, JSONObject>();
        for (Object value : query(access, "version", in("document_id", List.copyOf(docs.keySet())), 10000)) {
            var version = JSONObject.from(value); var doc = docs.get(version.getString("document_id"));
            if (doc == null || !"indexed".equals(version.getString("processing_state"))) continue;
            boolean current = version.getString("id").equals(doc.getString("current_version_id"));
            if ("current".equals(scope) && !current || "history".equals(scope) && current) continue;
            if (requested != null && !requested.contains(version.getString("id"))) continue;
            String from = input.getString("from"), to = input.getString("to");
            if (from != null || to != null) {
                var at = Instant.parse(version.getString("created_at"));
                if (from != null && at.isBefore(Instant.parse(from)) || to != null && at.isAfter(Instant.parse(to))) continue;
            }
            if (input.getString("document_type") != null && !input.getString("document_type").equals(doc.getString("document_type"))) continue;
            versions.put(version.getString("id"), version);
        }
        if (versions.isEmpty()) return List.of();
        var objects = input.getList("object_ids", String.class); String type = input.getString("object_type");
        String predicate = input.getString("predicate");
        if (predicate != null) {
            if (type == null || type.isBlank()) throw new IllegalArgumentException("A predicate filter requires an object type");
            if (!isPredicate(access, type, predicate)) throw new IllegalArgumentException("Predicate is unavailable for the selected object type");
        }
        Set<String> mounted = null;
        if (objects != null || type != null || predicate != null) {
            mounted = new HashSet<>();
            if (objects != null && objects.isEmpty()) return List.of();
            var conditions = new ArrayList<JSONObject>(); conditions.add(eq("state", "confirmed"));
            if (objects != null) conditions.add(in("target_id", objects));
            if (type != null) conditions.add(eq("target_class", type));
            if (predicate == null) {
                for (Object value : query(access, "mention", and(conditions.toArray(JSONObject[]::new)), 10000))
                    mounted.add(JSONObject.from(value).getString("passage_id"));
            } else {
                conditions.add(eq("property_name", predicate));
                for (Object value : query(access, "mention", and(conditions.toArray(JSONObject[]::new)), 10000))
                    mounted.add(JSONObject.from(value).getString("passage_id"));
                var assertionConditions = new ArrayList<JSONObject>();
                assertionConditions.add(eq("state", "confirmed"));
                assertionConditions.add(eq("subject_class", type));
                assertionConditions.add(eq("predicate", predicate));
                if (objects != null) assertionConditions.add(in("subject_id", objects));
                for (Object value : query(access, "assertion", and(assertionConditions.toArray(JSONObject[]::new)), 10000))
                    mounted.add(JSONObject.from(value).getString("passage_id"));
            }
            if (input.getBooleanValue("neighborhood") && objects != null && objects.size() == 1 && type != null) {
                var grouped = new LinkedHashMap<String, List<String>>();
                for (var neighbor : neighbors(access, type, objects.getFirst(), relationshipWhitelist()))
                    grouped.computeIfAbsent(neighbor.getString("class_name"), key -> new ArrayList<>()).add(neighbor.getString("object_id"));
                for (var group : grouped.entrySet())
                    for (var match : query(access, "mention", and(eq("state", "confirmed"), eq("target_class", group.getKey()), in("target_id", group.getValue())), 10000))
                        mounted.add(JSONObject.from(match).getString("passage_id"));
            }
        }
        var result = new ArrayList<JSONObject>();
        for (Object value : query(access, "passage", in("version_id", List.copyOf(versions.keySet())), 10000)) {
            var row = JSONObject.from(value); var version = versions.get(row.getString("version_id"));
            if (version == null || row.getIntValue("parse_revision") != version.getIntValue("parse_revision")) continue;
            if (mounted != null && !mounted.contains(row.getString("id"))) continue;
            row.put("version_no", version.get("version_no")); row.put("version_state", version.get("state"));
            row.put("historical", !version.getString("id").equals(docs.get(row.getString("document_id")).getString("current_version_id")));
            result.add(row);
        }
        return result;
    }

    private boolean isPredicate(QueryAccessService.Access access, String type, String predicate) {
        var rule = ontology.rule(access);
        boolean property = ((List<?>) rule.get("classDef")).stream().map(JSONObject::from)
            .filter(definition -> type.equals(definition.getString("className")))
            .flatMap(definition -> definition.getJSONArray("attrs").stream()).map(JSONObject::from)
            .anyMatch(attribute -> predicate.equals(attribute.getString("name")));
        if (property) return true;
        var relationships = JSONObject.from(rule.getOrDefault("relationship_rule", Map.of()));
        return relationships.entrySet().stream().anyMatch(entry -> predicate.equals(entry.getKey())
            && type.equals(JSONObject.from(entry.getValue()).getString("fromclass")));
    }

    public JSONArray revalidate(QueryAccessService.Access access, JSONObject input) {
        var ids = input.getList("passage_ids", String.class);
        if (ids == null || ids.size() > 250) throw new IllegalArgumentException("Invalid passage candidates");
        var byId = new HashMap<String, JSONObject>();
        filteredPassages(access, input).forEach(passage -> byId.put(passage.getString("id"), passage));
        var result = new JSONArray();
        for (String id : ids) if (byId.containsKey(id)) result.add(byId.get(id));
        return result;
    }

    public JSONArray search(QueryAccessService.Access access, JSONObject input) {
        String space = input.getString("space_id"), query = input.getString("query");
        if (space == null || query == null || query.isBlank()) throw new IllegalArgumentException("space_id and query are required");
        int limit = input.getIntValue("limit", 10);
        if (limit < 1 || limit > 50) throw new IllegalArgumentException("Invalid search limit");
        String state = input.getString("state"); if (state == null) state = "active";
        var passages = filteredPassages(access, input);
        if (passages.isEmpty()) return new JSONArray();
        var ids = passages.stream().filter(EpistemeReadService::searchable).map(row -> row.getString("id")).toList();
        String table = EpistemeSchema.table(access.user().getDomainId(), "episteme_index");
        String mode = input.getString("mode"); if (mode == null) mode = "hybrid";
        if (!Set.of("keyword", "vector", "hybrid").contains(mode)) throw new IllegalArgumentException("Invalid search mode");
        var scores = new HashMap<String, Double>();
        if (!"vector".equals(mode)) {
            var terms = tokenize(query).trim().split("\\s+");
            String tsquery = String.join(" | ", java.util.Arrays.stream(terms).map(term -> term.replaceAll("[^\\p{L}\\p{N}_]", "")).filter(term -> !term.isBlank()).distinct().toList());
            if (!tsquery.isBlank()) addRanks(scores, jdbc.queryForList("SELECT id FROM " + table + " WHERE id = ANY(?) AND lexical @@ to_tsquery('simple',?) ORDER BY ts_rank(lexical,to_tsquery('simple',?)) DESC,id LIMIT 250",
                String.class, new org.springframework.jdbc.support.SqlArrayValue("text", ids.toArray()), tsquery, tsquery));
        }
        if (!"keyword".equals(mode)) {
            var eligible = documentsForSearch(access, space, state).values().stream().filter(this::modelEligible)
                .map(doc -> doc.getString("id")).collect(java.util.stream.Collectors.toSet());
            var vectorIds = passages.stream().filter(EpistemeReadService::searchable).filter(row -> eligible.contains(row.getString("document_id")))
                .map(row -> row.getString("id")).toArray();
            if (vectorIds.length > 0) {
                var generation = embedding.selection(access.user().getDomainId());
                float[] vector = embedding.embedWith(generation, query, access.user().getDomainId());
                int count = jdbc.queryForObject("SELECT COUNT(*) FROM " + table + " WHERE id=ANY(?) AND dimensions=? AND model_ref=?", Integer.class,
                    new org.springframework.jdbc.support.SqlArrayValue("text", vectorIds), vector.length, generation.getModelId());
                if (count < vectorIds.length) throw new io.ontomato.dataengine.service.agent.AgentHttpException(409,
                    "EPISTEME_VECTOR_UNAVAILABLE", "The selected embedding model requires an index rebuild");
                addRanks(scores, jdbc.queryForList("SELECT id FROM " + table + " WHERE id=ANY(?) AND dimensions=" + vector.length + " AND model_ref=? ORDER BY embedding <=> ?::vector,id LIMIT 250",
                    String.class, new org.springframework.jdbc.support.SqlArrayValue("text", vectorIds), generation.getModelId(), new com.pgvector.PGvector(vector)));
            }
        }
        var result = new JSONArray();
        var valid = new HashMap<String, JSONObject>();
        filteredPassages(access, input).forEach(passage -> valid.put(passage.getString("id"), passage));
        for (String id : scores.keySet().stream().sorted((a,b) -> { int c = Double.compare(scores.get(b),scores.get(a)); return c != 0 ? c : a.compareTo(b); }).limit(limit).toList()) {
            var row = valid.get(id);
            if (row != null) { row.put("score", scores.get(id)); result.add(row); }
        }
        return result;
    }

    private static void addRanks(Map<String, Double> scores, List<String> ids) {
        for (int i=0; i<ids.size(); i++) scores.merge(ids.get(i), 1.0/(61+i), Double::sum);
    }
}
