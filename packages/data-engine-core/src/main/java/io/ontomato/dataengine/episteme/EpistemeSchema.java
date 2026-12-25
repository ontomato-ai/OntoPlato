package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataSourceRouter;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.util.DslUtil;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Knowledge facts are ordinary ontology classes on Episteme's own managed PostgreSQL schema. */
@Component
public class EpistemeSchema {
    public static final Map<String, Map<String, String>> TABLES = tables();
    private static final List<String> AUXILIARY_TABLES = List.of("episteme_media", "episteme_receipt",
        "episteme_attribute_document_binding", "episteme_opportunity_history_outbox", "episteme_opportunity_archive");
    private static final Set<String> ATTRIBUTE_BINDING_COLUMNS = Set.of(
        "class_name", "object_id", "attribute_name", "document_id", "space_id", "created_by", "created_at", "updated_at");
    private static final String[][] INTERNAL_RELATIONSHIPS = {
        {"document_space", "episteme_document", "space_id", "episteme_space", "所属知识空间"},
        {"version_document", "episteme_version", "document_id", "episteme_document", "所属知识文档"},
        {"passage_version", "episteme_passage", "version_id", "episteme_version", "来自文档版本"},
        {"mention_passage", "episteme_mention", "passage_id", "episteme_passage", "对象提及的证据"},
        {"assertion_passage", "episteme_assertion", "passage_id", "episteme_passage", "文档声称的证据"},
        {"extraction_version", "episteme_extraction", "version_id", "episteme_version", "抽取来源版本"},
        {"term_space", "episteme_term", "space_id", "episteme_space", "术语所属空间"},
        {"feedback_passage", "episteme_feedback", "passage_id", "episteme_passage", "反馈关联段落"}
    };

    /** Read-only snapshot of schema, ontology model, and storage-metadata drift for one domain. */
    public record Drift(
            boolean needsInstall,
            List<String> missingTables,
            Map<String, Set<String>> newlyAddedColumnsByTable,
            boolean jsonRuleDrift,
            boolean storageDrift) {}

    private final JdbcTemplate jdbc;
    private final AdminService ontology;
    private final BusinessConfigService configurations;

    public EpistemeSchema(JdbcTemplate jdbc, AdminService ontology, BusinessConfigService configurations) {
        this.jdbc = jdbc;
        this.ontology = ontology;
        this.configurations = configurations;
    }

    private static Map<String, String> fields(String... fields) {
        var result = new LinkedHashMap<String, String>();
        result.put("id", "varchar");
        for (var field : fields) {
            var pair = field.split(":", 2);
            result.put(pair[0], pair.length == 2 ? pair[1] : "text");
        }
        return Map.copyOf(result);
    }

    private static Map<String, Map<String, String>> tables() {
        var result = new LinkedHashMap<String, Map<String, String>>();
        result.put("episteme_space", fields("title", "owner_id", "labels", "state", "scope_type", "organization_id", "include_descendants", "access_json", "document_ids", "revision:int"));
        result.put("episteme_document", fields("space_id", "title", "document_type", "owner_id", "labels", "state", "current_version_id", "current_parse_revision:int", "effective_from", "effective_to", "review_at", "revision:int", "updated_at", "deleted_at", "deleted_by"));
        result.put("episteme_document_relation", fields("space_id", "document_id", "target_document_id", "kind", "note", "labels", "state", "created_by", "created_at"));
        result.put("episteme_version", fields("document_id", "filename", "mime", "file_hash", "media_ref", "version_no:int", "parse_revision:int", "parser_version", "chunking_json", "model_snapshot", "processing_state", "processing_error_code", "enhancement_state", "quality_json", "state", "run_ref", "created_by", "created_at"));
        result.put("episteme_passage", fields("space_id", "document_id", "version_id", "parse_revision:int", "ordinal:int", "text", "content_hash", "heading_path", "location", "lineage_id", "kind", "structure_json", "image_ref", "image_mime", "description_state", "parent_id", "retrieval_text", "retrieval_enabled", "labels"));
        result.put("episteme_mention", fields("document_id", "passage_id", "target_domain", "target_class", "target_id", "property_name", "start_offset:int", "end_offset:int", "confidence:double", "state", "confirmed_by", "labels"));
        result.put("episteme_assertion", fields("document_id", "passage_id", "subject_class", "subject_id", "predicate", "value_json", "object_class", "object_id", "confidence:double", "state", "confirmed_by", "run_ref", "origin_assertion_id", "applied_action_ref", "evidence_state", "labels"));
        result.put("episteme_extraction", fields("document_id", "version_id", "passage_id", "run_ref", "input_json", "output_json", "labels"));
        result.put("episteme_term", fields("space_id", "text", "language", "target_kind", "target_class", "target_id", "source"));
        result.put("episteme_feedback", fields("space_id", "document_id", "labels", "passage_id", "qa_id", "query", "helpful", "comment", "state", "reviewed_by", "created_by", "created_at"));
        result.put("episteme_qa", fields("space_id", "question", "answer", "route", "context_json", "fact_sources_json", "sources_json", "labels", "state", "reviewed_by", "created_by", "created_at"));
        result.put("episteme_article", fields("space_id", "title", "text", "context_json", "subject_class", "subject_id", "sources_json", "labels", "state", "human_edited", "run_ref", "created_by", "created_at"));
        result.put("episteme_evaluation", fields("space_id", "title", "question", "sources_json", "labels", "state", "created_by", "created_at"));
        result.put("episteme_evaluation_run", fields("space_id", "evaluation_id", "result_json", "configuration_json", "sources_json", "labels", "state", "created_by", "created_at"));
        result.put("episteme_proposal", fields("space_id", "title", "kind", "details_json", "sources_json", "labels", "state", "reviewed_by", "created_by", "created_at", "applied_ref"));
        result.put("episteme_source", fields("space_id", "title", "connector_id", "owner_id", "labels", "state"));
        result.put("episteme_source_item", fields("space_id", "source_id", "external_id", "document_id", "version_id", "content_hash", "labels", "state", "synced_at"));
        result.put("episteme_subscription", fields("space_id", "title", "scope_json", "created_by", "created_at", "labels", "state"));
        result.put("episteme_change", fields("space_id", "document_id", "version_id", "kind", "object_refs_json", "labels", "created_at"));
        result.put("episteme_notice", fields("space_id", "subscription_id", "change_id", "created_by", "created_at", "labels", "state"));
        return Map.copyOf(result);
    }

    public static String schema(String domain) {
        try {
            return "episteme_" + HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(domain.getBytes(StandardCharsets.UTF_8))).substring(0, 24);
        } catch (Exception error) { throw new IllegalStateException(error); }
    }

    public static String table(String domain, String name) {
        if (!TABLES.containsKey(name) && !AUXILIARY_TABLES.contains(name) && !"episteme_index".equals(name))
            throw new IllegalArgumentException("Unknown knowledge table");
        return '"' + schema(domain) + "\".\"" + name + '"';
    }

    /** Returns true iff {@code className} is routed to Episteme's managed schema (never guessed by prefix). */
    public static boolean isManagedClass(BusinessConfig.EpistemeStorage storage, String className) {
        if (storage == null) {
            return false;
        }
        String key = DataSourceRouter.key(className);
        return key != null && (TABLES.containsKey(key) || storage.getManagedClasses().contains(key));
    }

    /** Builds the runtime PostgreSQL connection for a domain's Episteme schema from platform DB props. */
    public static DataAdapterConnection connection(JdbcProps database, String schemaName) {
        var connection = new DataAdapterConnection();
        String url = database.getUrl();
        connection.put("url", url + (url.contains("?") ? "&" : "?") + "currentSchema=" + schemaName);
        connection.put("user", database.getUsername());
        connection.put("password", database.getPassword());
        return connection;
    }

    /** Returns true iff this domain's business configuration carries the Episteme storage block. */
    public boolean isInstalled(String domain) {
        return configurations.get(domain).getEpisteme() != null;
    }

    /**
     * Inspects an installed domain without writing anything, returning whether {@link #install(String)}
     * is needed and which {@link #TABLES} columns are currently missing from existing PostgreSQL tables.
     */
    public Drift inspectDrift(String domain) {
        Map<String, Set<String>> existingColumnsByTable = queryExistingColumnsByTable(schema(domain));
        List<String> missingTables = new ArrayList<>();
        Map<String, Set<String>> newlyAddedColumnsByTable = new LinkedHashMap<>();

        for (var entry : TABLES.entrySet()) {
            String tableName = entry.getKey();
            Set<String> existingCols = existingColumnsByTable.get(tableName);
            if (existingCols == null) {
                missingTables.add(tableName);
                continue;
            }
            Set<String> missingCols = new LinkedHashSet<>();
            for (String column : entry.getValue().keySet()) {
                if (!existingCols.contains(column)) {
                    missingCols.add(column);
                }
            }
            if (!missingCols.isEmpty()) {
                newlyAddedColumnsByTable.put(tableName, Set.copyOf(missingCols));
            }
        }
        for (String auxiliary : AUXILIARY_TABLES) {
            Set<String> columns = existingColumnsByTable.get(auxiliary);
            if (columns == null) {
                missingTables.add(auxiliary);
            } else if ("episteme_attribute_document_binding".equals(auxiliary)) {
                Set<String> missing = new LinkedHashSet<>(ATTRIBUTE_BINDING_COLUMNS);
                missing.removeAll(columns);
                if (!missing.isEmpty()) newlyAddedColumnsByTable.put(auxiliary, Set.copyOf(missing));
            }
        }

        boolean jsonRuleDrift = hasJsonRuleDrift(domain, existingColumnsByTable);
        boolean storageDrift = hasStorageDrift(domain);
        boolean versionIndexDrift = !Boolean.TRUE.equals(jdbc.queryForObject(
            "SELECT to_regclass(?) IS NOT NULL AND to_regclass(?) IS NULL", Boolean.class,
            schema(domain) + ".episteme_version_chunking_hash", schema(domain) + ".episteme_version_hash"));
        boolean needsInstall = versionIndexDrift || !missingTables.isEmpty()
                || !newlyAddedColumnsByTable.isEmpty()
                || jsonRuleDrift
                || storageDrift;
        return new Drift(needsInstall, List.copyOf(missingTables), Map.copyOf(newlyAddedColumnsByTable),
                jsonRuleDrift, storageDrift);
    }

    private Map<String, Set<String>> queryExistingColumnsByTable(String schemaName) {
        List<Map<String, Object>> rows = jdbc.queryForList("""
                SELECT c.relname AS table_name, a.attname AS column_name
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                WHERE n.nspname = ? AND c.relkind IN ('r', 'p')
                """, schemaName);
        Map<String, Set<String>> byTable = new LinkedHashMap<>();
        for (Map<String, Object> row : rows) {
            Object tableObj = row.get("table_name");
            if (tableObj == null) continue;
            Set<String> cols = byTable.computeIfAbsent(tableObj.toString(), ignored -> new HashSet<>());
            Object colObj = row.get("column_name");
            if (colObj != null) {
                cols.add(colObj.toString());
            }
        }
        return byTable;
    }

    private boolean hasJsonRuleDrift(String domain, Map<String, Set<String>> existingColumnsByTable) {
        JSONObject existing = ontology.getPrettyJSONRule(domain);
        if (existing == null) return true;
        JSONArray definitions = existing.getJSONArray("classDefs");
        if (definitions == null) return true;

        Map<String, Set<String>> classAttrs = new LinkedHashMap<>();
        List<String> businessClasses = new ArrayList<>();
        for (Object item : definitions) {
            JSONObject definition = JSONObject.from(item);
            if (definition == null) continue;
            String name = definition.getString("name");
            if (name == null) continue;
            Set<String> attrNames = new HashSet<>();
            JSONArray attrs = definition.getJSONArray("attrs");
            if (attrs != null) {
                for (Object attrObj : attrs) {
                    JSONObject attr = JSONObject.from(attrObj);
                    if (attr == null) continue;
                    String attrName = attr.getString("name");
                    if (attrName != null) attrNames.add(attrName);
                }
            }
            classAttrs.put(name, attrNames);
            if (!name.startsWith("episteme_") && !name.startsWith("platform:")) {
                businessClasses.add(name);
            }
        }

        for (var entry : TABLES.entrySet()) {
            Set<String> attrNames = classAttrs.get(entry.getKey());
            if (attrNames == null || !attrNames.containsAll(entry.getValue().keySet())) {
                return true;
            }
        }

        JSONArray classList = existing.getJSONArray("classList");
        Set<String> listed = new HashSet<>();
        if (classList != null) {
            for (Object item : classList) {
                if (item != null) listed.add(item.toString());
            }
        }
        if (!listed.containsAll(TABLES.keySet())) {
            return true;
        }

        JSONObject relations = existing.getJSONObject("relationshipDefs");
        if (relations == null) return true;
        for (String[] edge : INTERNAL_RELATIONSHIPS) {
            if (!relations.containsKey("episteme_" + edge[0])) {
                return true;
            }
        }

        Set<String> mentionDbCols = existingColumnsByTable.getOrDefault("episteme_mention", Set.of());
        Set<String> mentionAttrs = classAttrs.getOrDefault("episteme_mention", Set.of());
        for (String businessClass : businessClasses) {
            String field = referenceField(businessClass);
            if (!mentionDbCols.contains(field)
                    || !mentionAttrs.contains(field)
                    || !relations.containsKey("episteme_business_" + field)) {
                return true;
            }
        }
        return false;
    }

    private boolean hasStorageDrift(String domain) {
        var storage = configurations.get(domain).getEpisteme();
        return storage == null || !schema(domain).equals(storage.getSchema());
    }

    /** Create an initial empty space without replacing an existing space or seeding business content. */
    public void initializeDefaultSpace(String domain, String ownerId) {
        jdbc.update("INSERT INTO " + table(domain, "episteme_space")
                + " (id,title,owner_id,labels,state) SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM "
                + table(domain, "episteme_space") + ") ON CONFLICT (id) DO NOTHING",
                java.util.UUID.nameUUIDFromBytes(("episteme-default-space:1:" + domain)
                        .getBytes(StandardCharsets.UTF_8)).toString(),
                "默认知识空间", ownerId, "[]", "active");
    }

    public void install(String domain) {
        var config = configurations.get(domain);
        var existing = ontology.getPrettyJSONRule(domain);
        var definitions = existing.getJSONArray("classDefs");
        if (definitions == null) definitions = new JSONArray();
        var classNames = new java.util.HashSet<String>();
        for (Object item : definitions) classNames.add(JSONObject.from(item).getString("name"));
        if (config.getEpisteme() == null && classNames.stream().anyMatch(TABLES::containsKey))
            throw new IllegalArgumentException("A knowledge class name is already in use");
        jdbc.execute("CREATE SCHEMA IF NOT EXISTS \"" + schema(domain) + "\"");
        for (var entry : TABLES.entrySet()) {
            String columns = String.join(",", entry.getValue().entrySet().stream().map(field ->
                '"' + field.getKey() + "\" " + switch (field.getValue()) {
                    case "int" -> "integer"; case "double" -> "double precision"; default -> "text";
                } + ("id".equals(field.getKey()) ? " PRIMARY KEY" : "")).toList());
            jdbc.execute("CREATE TABLE IF NOT EXISTS " + table(domain, entry.getKey()) + " (" + columns + ")");
            for (var field : entry.getValue().entrySet()) jdbc.execute("ALTER TABLE " + table(domain, entry.getKey()) + " ADD COLUMN IF NOT EXISTS \"" + field.getKey() + "\" "
                + switch (field.getValue()) { case "int" -> "integer"; case "double" -> "double precision"; default -> "text"; });
            for (String field : List.of("space_id", "document_id", "version_id", "passage_id", "state")) {
                if (entry.getValue().containsKey(field)) jdbc.execute("CREATE INDEX IF NOT EXISTS \"" + entry.getKey() + "_" + field + "\" ON " + table(domain, entry.getKey()) + " (\"" + field + "\")");
            }
            if (!classNames.contains(entry.getKey())) {
                var attrs = new JSONArray();
                entry.getValue().forEach((name, type) -> attrs.add(JSONObject.of("name", name, "showName", EpistemeLabels.field(name),
                    "type", type, "enable", true, "primaryKey", "id".equals(name))));
                definitions.add(JSONObject.of("name", entry.getKey(), "showName", EpistemeLabels.CLASSES.get(entry.getKey()), "desc", "致知知识库：" + EpistemeLabels.CLASSES.get(entry.getKey()), "attrs", attrs));
            } else {
                for (int position = 0; position < definitions.size(); position++) {
                    var definition = JSONObject.from(definitions.get(position));
                    if (!entry.getKey().equals(definition.getString("name"))) continue;
                    definition.put("showName", EpistemeLabels.CLASSES.get(entry.getKey()));
                    definition.put("desc", "致知知识库：" + EpistemeLabels.CLASSES.get(entry.getKey()));
                    var attrs = definition.getJSONArray("attrs");
                    for (Object value : attrs) { var attr = (JSONObject) value; if (entry.getValue().containsKey(attr.getString("name"))) attr.put("showName", EpistemeLabels.field(attr.getString("name"))); }
                    for (var field : entry.getValue().entrySet()) {
                        if (attrs.stream().map(JSONObject::from).noneMatch(attr -> field.getKey().equals(attr.getString("name"))))
                            attrs.add(JSONObject.of("name", field.getKey(), "showName", EpistemeLabels.field(field.getKey()), "type", field.getValue(), "enable", true, "primaryKey", "id".equals(field.getKey())));
                    }
                    definitions.set(position, definition);
                }
            }
        }
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + table(domain, "episteme_media") + " (id text PRIMARY KEY, bytes bytea NOT NULL)");
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + table(domain, "episteme_receipt") + " (id text PRIMARY KEY, request_hash text NOT NULL, result text NOT NULL)");
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + table(domain, "episteme_opportunity_archive") +
            " (document_id text PRIMARY KEY, object_id text NOT NULL UNIQUE, created_at timestamp NOT NULL DEFAULT now())");
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + table(domain, "episteme_opportunity_history_outbox") +
            " (id text PRIMARY KEY, request_hash text NOT NULL, user_id text NOT NULL, object_id text NOT NULL, payload text NOT NULL, " +
            "state text NOT NULL DEFAULT 'pending', attempts integer NOT NULL DEFAULT 0, last_error text, created_at timestamp NOT NULL DEFAULT now(), updated_at timestamp NOT NULL DEFAULT now(), completed_at timestamp)");
        jdbc.execute("CREATE INDEX IF NOT EXISTS episteme_opportunity_history_pending ON " + table(domain, "episteme_opportunity_history_outbox") +
            " (state,created_at)");
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + table(domain, "episteme_attribute_document_binding")
            + " (class_name text NOT NULL, object_id text NOT NULL, attribute_name text NOT NULL, document_id text NOT NULL, space_id text NOT NULL, created_by text NOT NULL, created_at timestamp NOT NULL DEFAULT now(), updated_at timestamp NOT NULL DEFAULT now(), PRIMARY KEY (class_name, object_id, attribute_name))");
        // Pre-instance bindings migrate to the empty object key and are intentionally never treated as a customer's binding.
        jdbc.execute("ALTER TABLE " + table(domain, "episteme_attribute_document_binding")
            + " ADD COLUMN IF NOT EXISTS object_id text NOT NULL DEFAULT ''");
        jdbc.execute("ALTER TABLE " + table(domain, "episteme_attribute_document_binding")
            + " DROP CONSTRAINT IF EXISTS episteme_attribute_document_binding_pkey");
        jdbc.execute("ALTER TABLE " + table(domain, "episteme_attribute_document_binding")
            + " ADD CONSTRAINT episteme_attribute_document_binding_pkey PRIMARY KEY (class_name, object_id, attribute_name)");
        jdbc.execute("CREATE INDEX IF NOT EXISTS episteme_attribute_document_binding_document ON "
            + table(domain, "episteme_attribute_document_binding") + " (document_id)");
        // Index the settings hash so large transcription corrections do not exceed PostgreSQL's btree key limit.
        jdbc.execute("CREATE UNIQUE INDEX IF NOT EXISTS episteme_version_chunking_hash ON " + table(domain, "episteme_version")
            + " (document_id,file_hash,md5(COALESCE(chunking_json, '{\"maxLength\":1600,\"overlap\":0}')))");
        jdbc.execute("DROP INDEX IF EXISTS \"" + schema(domain) + "\".episteme_version_hash");
        jdbc.execute("CREATE UNIQUE INDEX IF NOT EXISTS episteme_passage_ordinal ON " + table(domain, "episteme_passage") + " (version_id,parse_revision,ordinal)");
        jdbc.update("UPDATE " + table(domain, "episteme_feedback") + " f SET document_id=p.document_id,labels=p.labels FROM "
            + table(domain, "episteme_passage") + " p WHERE f.passage_id=p.id");
        addRelationships(domain, existing, definitions);
        existing.put("classDefs", definitions);
        existing.put("classList", definitions.stream().map(JSONObject::from).map(row -> row.getString("name")).toList());
        ontology.setPrettyJSONRule(existing, domain);
        var storage = config.getEpisteme() == null ? new BusinessConfig.EpistemeStorage() : config.getEpisteme();
        storage.setSchema(schema(domain));
        configurations.setEpisteme(storage, domain);
    }

    /** Approved new types use Episteme's managed PostgreSQL schema in this domain. */
    public void provisionProposedType(String domain, String name) {
        if (!name.matches("[a-z][a-z0-9_]{2,62}") || name.startsWith("episteme_"))
            throw new IllegalArgumentException("Use a new lower-case model name of 3 to 63 characters");
        var config = configurations.get(domain);
        var storage = config.getEpisteme();
        if (storage == null || isManagedClass(storage, name))
            throw new IllegalArgumentException("A new model type requires an available managed source");
        if (config.getMultiDataSource() != null
                && config.getMultiDataSource().getClasses().stream()
                        .anyMatch(route -> name.equals(DataSourceRouter.key(route.getForOntoMap()))))
            throw new IllegalArgumentException("A new model type requires an available managed source");
        var definitions = ontology.getPrettyJSONRule(domain).getJSONArray("classDefs");
        if (definitions != null && definitions.stream().map(JSONObject::from)
                .anyMatch(item -> name.equals(DataSourceRouter.key(item.getString("name")))))
            throw new IllegalArgumentException("A new model type requires a class name not already in the ontology");
        jdbc.execute("CREATE TABLE \"" + schema(domain) + "\".\"" + name + "\" (id text PRIMARY KEY)");
        var updated = new BusinessConfig.EpistemeStorage();
        updated.setSchema(schema(domain));
        var managed = new ArrayList<>(storage.getManagedClasses());
        managed.add(name);
        updated.setManagedClasses(managed);
        configurations.setEpisteme(updated, domain);
    }

    public void provisionProposedProperty(String domain, String owner, String name, String type) {
        if (!owner.matches("[a-z][a-z0-9_]{2,62}") || owner.startsWith("episteme_") ||
            !name.matches("[a-z][a-z0-9_]{0,62}") || "id".equals(name))
            throw new IllegalArgumentException("Property storage requires a managed model type and a valid column name");
        var storage = configurations.get(domain).getEpisteme();
        if (storage == null || !storage.getManagedClasses().contains(owner))
            throw new IllegalArgumentException("Add the column through its owning data source before applying the model change");
        String sqlType = switch (type) {
            case "int" -> "integer"; case "double" -> "double precision"; case "boolean" -> "boolean";
            case "date" -> "date"; case "text", "varchar" -> "text"; default -> throw new IllegalArgumentException("Invalid property type");
        };
        jdbc.execute("ALTER TABLE \"" + schema(domain) + "\".\"" + owner + "\" ADD COLUMN \"" + name + "\" " + sqlType);
    }

    public static String referenceField(String type) {
        try { return "ref_" + HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(type.getBytes(StandardCharsets.UTF_8))).substring(0, 16); }
        catch (Exception error) { throw new IllegalStateException(error); }
    }

    private void addRelationships(String domain, JSONObject existing, JSONArray definitions) {
        var relations = existing.getJSONObject("relationshipDefs");
        if (relations == null) relations = new JSONObject();
        for (var edge : INTERNAL_RELATIONSHIPS) relations.put("episteme_" + edge[0], JSONObject.of(
            "fromClass", edge[1], "fromField", edge[2], "toClass", edge[3], "toField", "id", "desc", edge[4]));
        var mention = definitions.stream().map(JSONObject::from).filter(row -> "episteme_mention".equals(row.getString("name"))).findFirst().orElseThrow();
        var attrs = mention.getJSONArray("attrs");
        for (Object value : definitions) {
            var type = JSONObject.from(value); String name = type.getString("name");
            if (name.startsWith("episteme_") || name.startsWith("platform:")) continue;
            String key = DslUtil.getPrimaryKey(type);
            String field = referenceField(name), label = type.getString("showName");
            if (label == null || label.isBlank()) label = name;
            jdbc.execute("ALTER TABLE " + table(domain, "episteme_mention") + " ADD COLUMN IF NOT EXISTS \"" + field + "\" text");
            jdbc.update("UPDATE " + table(domain, "episteme_mention") + " SET \"" + field + "\"=CASE WHEN target_class=? AND target_domain=? AND state='confirmed' THEN target_id ELSE NULL END", name, domain);
            if (attrs.stream().map(JSONObject::from).noneMatch(row -> field.equals(row.getString("name"))))
                attrs.add(JSONObject.of("name", field, "showName", "关联" + label, "type", "varchar", "enable", true, "primaryKey", false));
            relations.put("episteme_business_" + field, JSONObject.of("fromClass", "episteme_mention", "fromField", field,
                "toClass", name, "toField", key, "desc", "知识提及关联" + label));
        }
        existing.put("relationshipDefs", relations);
    }

}
