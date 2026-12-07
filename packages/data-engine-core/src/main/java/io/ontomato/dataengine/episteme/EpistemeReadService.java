package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.ai.EmbeddingService;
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
    private final OntologyQueryService ontology;
    private final EmbeddingService embedding;
    private final JdbcTemplate jdbc;
    private final boolean localModel;
    private final Set<String> externalLabels;
    @Value("${EPISTEME_EMBEDDING_BATCH_SIZE:8}")
    private int embeddingBatchSize = 8;

    public EpistemeReadService(OntologyQueryService ontology, EmbeddingService embedding, JdbcTemplate jdbc,
            @Value("${EPISTEME_MODEL_LOCAL:false}") boolean localModel,
            @Value("${EPISTEME_EXTERNAL_LABELS:public}") String externalLabels) {
        this.ontology = ontology; this.embedding = embedding; this.jdbc = jdbc; this.localModel = localModel;
        this.externalLabels = new HashSet<>(java.util.Arrays.stream(externalLabels.split(",")).map(String::trim).filter(value -> !value.isEmpty()).toList());
    }

    public JSONArray query(QueryAccessService.Access access, String kind, JSONObject condition, int limit) {
        String type = "episteme_" + kind;
        var fields = EpistemeSchema.TABLES.get(type);
        if (fields == null || limit < 1 || limit > 10000) throw new IllegalArgumentException("Invalid knowledge query");
        var object = JSONObject.of("idx", 0, "variable", "member", "class", type);
        if (condition != null) object.put("conditions", JSONObject.of("properties", condition));
        var outputs = new JSONArray();
        fields.keySet().forEach(field -> outputs.add(JSONObject.of("variable", "member", "field", field, "as", field)));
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
        return page.getJSONArray("answer");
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
            "objectKnowledge", names.containsAll(List.of("episteme_document", "episteme_passage", "episteme_mention", "episteme_assertion")));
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
                String key = attrs.stream().filter(a -> a.getBooleanValue("primaryKey"))
                    .map(a -> a.getString("name")).findFirst().orElse(null);
                if (key == null || id == null || !isVisibleObject(access, type, key, id)) continue;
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
        for (Object item : (List<?>) ontology.rule(access).get("classDef")) {
            var definition = JSONObject.from(item);
            String type = definition.getString("className");
            if (type.startsWith("episteme_")) continue;
            var attrs = definition.getJSONArray("attrs");
            String key = attrs.stream().map(JSONObject::from).filter(attr -> attr.getBooleanValue("primaryKey"))
                .map(attr -> attr.getString("name")).findFirst().orElse(null);
            if (key == null) continue;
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
                    if (alias != null && alias.length() >= 2 && text.contains(alias))
                        result.add(JSONObject.of("text", alias, "target_kind", "object", "target_class", type, "target_id", row.getString("id")));
                }
            }
        }
        return result;
    }

    public List<JSONObject> objectTypes(QueryAccessService.Access access) {
        var result = new ArrayList<JSONObject>();
        for (Object value : (List<?>) ontology.rule(access).get("classDef")) {
            var type = JSONObject.from(value); String name = type.getString("className");
            if (name.startsWith("episteme_") || name.startsWith("platform:")) continue;
            var attrs = type.getJSONArray("attrs");
            var key = attrs.stream().map(JSONObject::from).filter(attr -> attr.getBooleanValue("primaryKey")).findFirst().orElse(null);
            if (key == null) continue;
            result.add(JSONObject.of("name", name, "label", type.getString("showName"), "primaryKey", key.getString("name"),
                "properties", attrs.stream().map(JSONObject::from).map(attr -> JSONObject.of("name", attr.getString("name"), "label", attr.getString("showName"))).toList()));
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
        var passages = passages(access, space, null, null);
        var docs = activeDocuments(access, space);
        docs.values().forEach(this::requireEgress);
        return index(access, space, passages, true);
    }

    public Map<String, Object> updateIndex(QueryAccessService.Access access, String documentId) {
        var document = one(access, "document", documentId);
        requireEgress(document);
        String space = document.getString("space_id");
        return index(access, space, passages(access, space, null, null).stream()
            .filter(passage -> documentId.equals(passage.getString("document_id"))).toList(), false);
    }

    public Map<String, Object> indexVersion(QueryAccessService.Access access, String documentId, String versionId) {
        var document = one(access, "document", documentId);
        var version = one(access, "version", versionId);
        if (!documentId.equals(version.getString("document_id"))) throw new IllegalArgumentException("Version belongs to another document");
        requireEgress(document);
        var passages = query(access, "passage", and(eq("version_id", versionId), eq("parse_revision", version.get("parse_revision"))), 10000)
            .stream().map(JSONObject::from).toList();
        return index(access, document.getString("space_id"), passages, false);
    }

    private Map<String, Object> index(QueryAccessService.Access access, String space, List<JSONObject> passages, boolean replace) {
        if (embeddingBatchSize < 1 || embeddingBatchSize > 64) throw new IllegalArgumentException("Embedding batch size must be between 1 and 64");
        var generation = embedding.selection(access.user().getDomainId());
        var vectors = new ArrayList<float[]>();
        for (int start = 0; start < passages.size(); start += embeddingBatchSize) {
            var end = Math.min(start + embeddingBatchSize, passages.size());
            vectors.addAll(embedding.embedAll(generation, passages.subList(start, end).stream().map(row -> row.getString("text")).toList(), access.user().getDomainId()));
        }
        String table = EpistemeSchema.table(access.user().getDomainId(), "episteme_index");
        jdbc.execute("CREATE EXTENSION IF NOT EXISTS vector");
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + table + " (id text PRIMARY KEY,space_id text NOT NULL,version_id text NOT NULL,lexical tsvector NOT NULL,embedding vector,model_ref text,dimensions integer)");
        var tx = new org.springframework.transaction.support.TransactionTemplate(new org.springframework.jdbc.datasource.DataSourceTransactionManager(jdbc.getDataSource()));
        tx.execute(status -> {
            if (replace) jdbc.update("DELETE FROM " + table + " WHERE space_id=?", space);
            for (int i = 0; i < passages.size(); i++) {
                var row = passages.get(i); var vector = vectors.get(i);
                jdbc.update("INSERT INTO " + table + " (id,space_id,version_id,lexical,embedding,model_ref,dimensions) VALUES (?,?,?,to_tsvector('simple',?),?::vector,?,?)"
                    + " ON CONFLICT(id) DO UPDATE SET lexical=EXCLUDED.lexical,embedding=EXCLUDED.embedding,model_ref=EXCLUDED.model_ref,dimensions=EXCLUDED.dimensions",
                    row.getString("id"), space, row.getString("version_id"), tokenize(row.getString("text")),
                    new com.pgvector.PGvector(vector), generation.getModelId(), vector.length);
            }
            return null;
        });
        return Map.of("passages", passages.size(), "model", generation.getModelId());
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
        var passages = passages(access, space, input.getList("object_ids", String.class), input.getString("object_type"), state);
        String documentType = input.getString("document_type");
        String from = input.getString("from"), to = input.getString("to");
        if (documentType != null || from != null || to != null) {
            var documents = documentsForSearch(access, space, state);
            var accepted = new HashSet<String>();
            for (var document : documents.values()) {
                if (documentType != null && !documentType.equals(document.getString("document_type"))) continue;
                var version = one(access, "version", document.getString("current_version_id"));
                var at = Instant.parse(version.getString("created_at"));
                if (from != null && at.isBefore(Instant.parse(from))) continue;
                if (to != null && at.isAfter(Instant.parse(to))) continue;
                accepted.add(document.getString("id"));
            }
            passages = passages.stream().filter(row -> accepted.contains(row.getString("document_id"))).toList();
        }
        return passages;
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
        var ids = passages.stream().map(row -> row.getString("id")).toList();
        String table = EpistemeSchema.table(access.user().getDomainId(), "episteme_index");
        String mode = input.getString("mode"); if (mode == null) mode = "hybrid";
        if (!Set.of("keyword", "vector", "hybrid").contains(mode)) throw new IllegalArgumentException("Invalid search mode");
        var scores = new HashMap<String, Double>();
        if (!"vector".equals(mode)) {
            var terms = tokenize(query).trim().split("\\s+");
            String tsquery = String.join(" | ", java.util.Arrays.stream(terms).map(term -> term.replaceAll("[^\\p{L}\\p{N}_]", "")).filter(term -> !term.isBlank()).distinct().toList());
            if (!tsquery.isBlank()) addRanks(scores, jdbc.queryForList("SELECT id FROM " + table + " WHERE space_id=? AND id = ANY(?) AND lexical @@ to_tsquery('simple',?) ORDER BY ts_rank(lexical,to_tsquery('simple',?)) DESC,id LIMIT 250",
                String.class, space, new org.springframework.jdbc.support.SqlArrayValue("text", ids.toArray()), tsquery, tsquery));
        }
        if (!"keyword".equals(mode)) {
            documentsForSearch(access, space, state).values().forEach(this::requireEgress);
            var generation = embedding.selection(access.user().getDomainId());
            float[] vector = embedding.embedding(query, access.user().getDomainId());
            addRanks(scores, jdbc.queryForList("SELECT id FROM " + table + " WHERE space_id=? AND id=ANY(?) AND dimensions=? AND model_ref=? ORDER BY embedding <=> ?::vector,id LIMIT 250",
                String.class, space, new org.springframework.jdbc.support.SqlArrayValue("text", ids.toArray()), vector.length, generation.getModelId(), new com.pgvector.PGvector(vector)));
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
