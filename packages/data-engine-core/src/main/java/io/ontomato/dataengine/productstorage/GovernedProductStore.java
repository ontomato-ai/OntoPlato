package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.context.annotation.DependsOn;
import org.springframework.dao.support.DataAccessUtils;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.stereotype.Repository;

@Repository
@DependsOn({"governedProductStorageSchema", "applicationCatalogUpgrade"})
public class GovernedProductStore {
    private static final String OBJECTS_DIRECT = " FROM governed_product_object o ";
    private static final String OBJECTS = """
             FROM governed_product_object o
             LEFT JOIN sys_application a
               ON o.owner_app_id IS NOT NULL AND a.domain_id = o.domain_id AND a.id = o.owner_app_id
            """;
    private static final String METADATA = """
            SELECT o.domain_id, o.kind, o.id, o.owner_id,
                   o.coauthor_ids::text AS coauthor_ids_json, o.owner_app_id,
                   a.owner_user_id AS app_owner_id, a.coauthor_ids::text AS app_coauthor_ids_json,
                   o.name, o.status, o.revision,
                   CASE WHEN a.id IS NULL THEN o.xmin::text ELSE o.xmin::text || ':' || a.xmin::text END AS storage_version,
                   o.created_at, o.updated_at, o.scope
            """;
    private static final String METADATA_DIRECT = """
            SELECT o.domain_id, o.kind, o.id, o.owner_id,
                   o.coauthor_ids::text AS coauthor_ids_json, o.owner_app_id,
                   NULL::text AS app_owner_id, NULL::text AS app_coauthor_ids_json,
                   o.name, o.status, o.revision,
                   o.xmin::text AS storage_version,
                   o.created_at, o.updated_at, o.scope
            """;
    private static final String REFERENCES = """
            , (SELECT coalesce(jsonb_agg(jsonb_build_object(
                       'targetKind', r.target_kind, 'targetId', r.target_id, 'usage', r.usage)
                       ORDER BY r.target_kind, r.target_id, r.usage), '[]'::jsonb)
               FROM governed_product_reference r
               WHERE (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id))::text
               AS references_json
            """;
    private static final String DOMAIN = "o.scope = 'domain' AND ";
    private static final String KEY = "o.domain_id = :domain AND o.kind = :kind AND o.id = :id";
    private static final String INSERT = """
            INSERT INTO governed_product_object
                (domain_id, kind, id, owner_id, owner_app_id, name, status, revision, definition, created_at, updated_at, scope)
            VALUES (:domain, :kind, :id, :owner, :ownerApp, :name, :status, :revision, CAST(:definition AS jsonb),
                    coalesce(:created, now()), coalesce(:updated, now()), :scope)
            """;

    private final JdbcTemplate db;
    private final NamedParameterJdbcTemplate sql;
    private final ObjectMapper json;

    GovernedProductStore(JdbcTemplate db, ObjectMapper json) {
        this.db = db;
        this.sql = new NamedParameterJdbcTemplate(db);
        // A 20 MiB single binary file in a skill package becomes ~26.7 MiB of Base64 in JSONB.
        this.json = json.copy();
        this.json.getFactory().setStreamReadConstraints(StreamReadConstraints.builder()
                .maxStringLength(32 * 1024 * 1024)
                .maxDocumentLength(64L * 1024 * 1024)
                .build());
    }

    void lockDomain(String domain) {
        db.queryForObject("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", Object.class, "governed-product:" + domain);
    }

    boolean existsDomain(Key key) {
        return sql.queryForObject("SELECT EXISTS (SELECT 1" + OBJECTS_DIRECT + "WHERE " + DOMAIN + KEY + ")", params(key), Boolean.class);
    }

    boolean domainApplicationExists(String domainId, String appId) {
        return Boolean.TRUE.equals(db.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM sys_application WHERE domain_id = ? AND id = ?)",
                Boolean.class, domainId, appId));
    }

    boolean sharedIdTaken(Key key) {
        return db.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM governed_product_object
                WHERE domain_id = ? AND id = ? AND kind IN ('PANEL', 'PROJECTION', 'COMPONENT'))
                """, Boolean.class, key.domainId(), key.id());
    }

    boolean isDomainComponentPackageMember(String domain, String componentId) {
        return Boolean.TRUE.equals(db.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM domain_component_package_member
                WHERE domain_id = ? AND component_id = ?)
                """, Boolean.class, domain, componentId));
    }

    StoredRecord find(Key key, boolean definition, boolean references) {
        return DataAccessUtils.singleResult(sql.query(select(definition, references) + "WHERE " + DOMAIN + KEY,
                params(key), mapper(definition, references)));
    }

    StoredRecord findAnyScope(Key key) {
        return DataAccessUtils.singleResult(sql.query(select(false, false) + "WHERE " + KEY,
                params(key), mapper(false, false)));
    }

    List<StoredRecord> personalRecords(String domain, String owner, Kind kind, boolean definition, boolean references) {
        return sql.query(select(definition, references)
                + "WHERE o.scope = 'personal' AND o.domain_id = :domain AND o.owner_id = :owner AND o.kind = :kind"
                + " ORDER BY o.updated_at DESC, o.id DESC",
                Map.of("domain", domain, "owner", owner, "kind", kind.name()), mapper(definition, references));
    }

    public StoredRecord findPersonal(Key key, String owner) {
        return DataAccessUtils.singleResult(sql.query(select(true, true) + "WHERE " + KEY
                + " AND o.scope = 'personal' AND o.owner_id = :owner",
                new MapSqlParameterSource(params(key)).addValue("owner", owner), mapper(true, true)));
    }

    void insertPersonal(Key key, String owner, String name, String status, String definition) {
        insertScoped(key, owner, null, name, status, 1, definition, null, null, false, "personal");
    }

    void updatePersonal(Key key, String owner, String name, String status, String definition) {
        sql.update("""
                UPDATE governed_product_object o SET name = :name, status = :status,
                    definition = CAST(:definition AS jsonb), revision = revision + 1, updated_at = now()
                WHERE o.scope = 'personal' AND o.owner_id = :owner AND
                """ + KEY, writeParams(key, owner, null, name, status, definition));
    }

    void deletePersonal(Key key, String owner) {
        sql.update("DELETE FROM governed_product_object o WHERE o.scope = 'personal' AND o.owner_id = :owner AND " + KEY,
                new MapSqlParameterSource(params(key)).addValue("owner", owner));
    }

    boolean hasPersonalReferrer(String domain, String owner, Reference edge) {
        return db.queryForObject("""
                SELECT EXISTS (
                    SELECT 1 FROM governed_product_reference r JOIN governed_product_object o
                    ON (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id)
                    WHERE o.scope = 'personal' AND o.domain_id = ? AND o.owner_id = ?
                    AND r.target_kind = ? AND r.target_id = ?
                )
                """, Boolean.class, domain, owner, edge.targetKind().name(), edge.targetId());
    }

    List<StoredRecord> byIds(String domain, Kind kind, List<String> ids, boolean definition, boolean references) {
        if (ids.isEmpty()) return List.of();
        return sql.query(select(definition, references) + "WHERE o.scope = 'domain' AND o.domain_id = :domain AND o.kind = :kind AND o.id IN (:ids) ORDER BY o.id",
                Map.of("domain", domain, "kind", kind.name(), "ids", ids), mapper(definition, references));
    }

    List<StoredRecord> revisions(String domain, List<Target> targets) {
        return revisions(domain, targets, null);
    }

    List<StoredRecord> revisionsWithPersonal(String domain, String owner, List<Target> targets) {
        return revisions(domain, targets, java.util.Objects.requireNonNull(owner));
    }

    private List<StoredRecord> revisions(String domain, List<Target> targets, String personalOwner) {
        if (targets.isEmpty()) return List.of();
        var pairs = targets.stream().map(t -> new Object[]{t.kind().name(), t.id()}).toList();
        var params = new MapSqlParameterSource("domain", domain).addValue("pairs", pairs);
        String scope = "o.scope = 'domain'";
        if (personalOwner != null) {
            scope = "(" + scope + " OR (o.scope = 'personal' AND o.owner_id = :owner))";
            params.addValue("owner", personalOwner);
        }
        return sql.query(select(false, false) + "WHERE " + scope
                + " AND o.domain_id = :domain AND (o.kind, o.id) IN (:pairs) ORDER BY o.kind, o.id",
                params, mapper(false, false));
    }

    ListResult list(ListInput input) {
        if ((input.ids() != null && input.ids().isEmpty()) || (input.ownerIds() != null && input.ownerIds().isEmpty())
                || (input.targetFilter() != null && input.targetFilter().targetIds().isEmpty())) {
            return new ListResult(List.of(), 0);
        }

        var filters = new ArrayList<String>();
        filters.add("o.scope = 'domain'");
        var values = new LinkedHashMap<String, Object>();
        filter(filters, values, "o.kind = :kind", "kind", input.kind().name());
        if (!input.allDomains()) filter(filters, values, "o.domain_id = :domain", "domain", input.domainId());
        filter(filters, values, "o.id IN (:ids)", "ids", input.ids());
        filter(filters, values, """
                (o.owner_id IN (:owners)
                 OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(o.coauthor_ids) AS c(id) WHERE c.id IN (:owners))
                 OR (a.id IS NOT NULL AND (a.owner_user_id IN (:owners)
                     OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(a.coauthor_ids) AS ac(id) WHERE ac.id IN (:owners)))))
                """, "owners", input.ownerIds());
        if (input.targetFilter() != null) {
            var target = input.targetFilter();
            values.put("targetKind", target.targetKind().name());
            values.put("targetIds", target.targetIds());
            String usage = target.usage() == null ? "" : " AND r.usage = :usage";
            if (target.usage() != null) values.put("usage", target.usage());
            filters.add("""
                    EXISTS (SELECT 1 FROM governed_product_reference r
                    WHERE (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id)
                    AND r.target_kind = :targetKind AND r.target_id IN (:targetIds)
                    """ + usage + ")");
        }
        String where = "WHERE " + String.join(" AND ", filters);
        long total = sql.queryForObject("SELECT count(*)" + OBJECTS + where, values, Long.class);
        if (total == 0) return new ListResult(List.of(), 0);

        String order = input.allDomains() ? "o.domain_id ASC, o.id ASC" : "o.id ASC";
        String page = "";
        if (input.limit() != null) {
            values.put("limit", input.limit());
            page = " LIMIT :limit";
        }
        var rows = sql.query(select(input.includeDefinition(), input.includeReferences()) + where + " ORDER BY " + order + page,
                values, mapper(input.includeDefinition(), input.includeReferences()));
        return new ListResult(rows, total);
    }

    record GraphRow(StoredRecord record, Boolean template) {}

    List<GraphRow> graphRecords(String domain) {
        return sql.query((METADATA + ", CASE WHEN o.kind = 'PANEL' THEN o.definition -> 'template' = 'true'::jsonb END AS template"
                + REFERENCES + OBJECTS) + """
                WHERE o.scope = 'domain' AND o.domain_id = :domain AND o.kind IN ('PANEL', 'PROJECTION', 'OBJECT_DETAIL')
                ORDER BY o.kind, o.id
                """, Map.of("domain", domain), (rs, row) ->
                new GraphRow(mapper(false, true).mapRow(rs, row), rs.getObject("template", Boolean.class)));
    }

    List<StoredRecord> referring(UsedByInput input) {
        String domain = input.allDomains() ? "" : " AND r.domain_id = :domain";
        var values = new LinkedHashMap<String, Object>();
        values.put("domain", input.domainId());
        values.put("kind", input.targetKind().name());
        values.put("id", input.targetId());
        return sql.query(select(false, false) + """
                WHERE o.scope = 'domain' AND EXISTS (SELECT 1 FROM governed_product_reference r
                WHERE (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id)
                AND r.target_kind = :kind AND r.target_id = :id
                """ + domain + ") ORDER BY o.domain_id, o.kind, o.id", values, mapper(false, false));
    }

    List<StoredRecord> referringAny(String domain, TargetKind targetKind, List<String> targetIds) {
        if (targetIds.isEmpty()) return List.of();
        return sql.query(select(false, false) + """
                WHERE o.scope = 'domain' AND EXISTS (SELECT 1 FROM governed_product_reference r
                WHERE (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id)
                AND r.domain_id = :domain AND r.target_kind = :kind AND r.target_id IN (:ids))
                ORDER BY o.domain_id, o.kind, o.id
                """, Map.of("domain", domain, "kind", targetKind.name(), "ids", targetIds), mapper(false, false));
    }

    List<StoredRecord> referringAnyAllDomains(TargetKind targetKind, List<String> targetIds) {
        if (targetIds.isEmpty()) return List.of();
        return sql.query(select(false, false) + """
                WHERE o.scope = 'domain' AND EXISTS (SELECT 1 FROM governed_product_reference r
                WHERE (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id)
                AND r.target_kind = :kind AND r.target_id IN (:ids))
                ORDER BY o.domain_id, o.kind, o.id
                """, Map.of("kind", targetKind.name(), "ids", targetIds), mapper(false, false));
    }

    List<String> domainIds() {
        return db.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class);
    }

    List<StoredRecord> presetAgents(String domain, List<String> kinds) {
        return sql.query(METADATA_DIRECT + ", o.definition::text AS definition_json" + OBJECTS_DIRECT + """
                WHERE o.scope = 'domain' AND o.domain_id = :domain AND o.kind = 'AGENT' AND o.definition ->> 'kind' IN (:kinds)
                """, Map.of("domain", domain, "kinds", kinds), mapper(true, false));
    }

    int updatePresetPlacement(Key key, int sortOrder, String applicationId) {
        var values = new LinkedHashMap<>(params(key));
        values.put("sortOrder", sortOrder);
        values.put("applicationId", applicationId);
        return sql.update("""
                UPDATE governed_product_object o SET definition = jsonb_set(
                    jsonb_set(definition, '{sortOrder}', to_jsonb(CAST(:sortOrder AS integer))),
                    '{applicationId}', COALESCE(to_jsonb(CAST(:applicationId AS text)), 'null'::jsonb)),
                    revision = revision + 1, updated_at = now()
                WHERE
                """ + DOMAIN + KEY + """
                 AND (definition -> 'sortOrder' IS DISTINCT FROM to_jsonb(CAST(:sortOrder AS integer))
                  OR definition -> 'applicationId' IS DISTINCT FROM COALESCE(to_jsonb(CAST(:applicationId AS text)), 'null'::jsonb))
                """, values);
    }

    boolean hasCoreAssetReferrer(String domain, TargetKind kind, String id) {
        return db.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM governed_product_reference r
                JOIN governed_product_object o ON (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id)
                    AND o.scope = 'domain'
                WHERE r.domain_id = ? AND target_kind = ? AND target_id = ?
                AND (source_kind IN ('PANEL', 'PROJECTION')
                     OR (target_kind = 'OBJECT_TYPE' AND source_kind = 'OBJECT_DETAIL')))
                """, Boolean.class, domain, kind.name(), id);
    }

    Set<String> existingDomains(List<String> domains) {
        return Set.copyOf(sql.queryForList("SELECT id FROM sys_domain WHERE id IN (:domains)",
                Map.of("domains", domains), String.class));
    }

    int insert(Key key, String owner, String name, String status, int revision, String definition,
            Instant created, Instant updated, boolean migrate) {
        return insert(key, owner, null, name, status, revision, definition, created, updated, migrate);
    }

    int insert(Key key, String owner, String ownerAppId, String name, String status, int revision, String definition,
            Instant created, Instant updated, boolean migrate) {
        return insertScoped(key, owner, ownerAppId, name, status, revision, definition, created, updated, migrate, "domain");
    }

    private int insertScoped(Key key, String owner, String ownerAppId, String name, String status, int revision,
            String definition, Instant created, Instant updated, boolean migrate, String scope) {
        var values = writeParams(key, owner, ownerAppId, name, status, definition);
        values.put("scope", scope);
        values.put("revision", revision);
        values.put("created", created == null ? null : created.atOffset(ZoneOffset.UTC));
        values.put("updated", updated == null ? null : updated.atOffset(ZoneOffset.UTC));
        return sql.update(INSERT + (migrate ? " ON CONFLICT (domain_id, kind, id) DO NOTHING" : ""), values);
    }

    void update(Key key, String owner, String name, String status, String definition) {
        update(key, owner, null, name, status, definition);
    }

    void update(Key key, String owner, String ownerAppId, String name, String status, String definition) {
        sql.update("""
                UPDATE governed_product_object o SET owner_id = :owner, owner_app_id = :ownerApp, name = :name, status = :status,
                    revision = revision + 1, definition = CAST(:definition AS jsonb), updated_at = now()
                WHERE
                """ + DOMAIN + KEY, writeParams(key, owner, ownerAppId, name, status, definition));
    }

    void updateCoauthors(Key key, List<String> coauthorIds) {
        var values = new LinkedHashMap<>(params(key));
        try {
            values.put("coauthors", json.writeValueAsString(coauthorIds == null ? List.of() : coauthorIds));
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Failed to serialize coauthor IDs", e);
        }
        sql.update("""
                UPDATE governed_product_object o
                SET coauthor_ids = CAST(:coauthors AS jsonb), updated_at = now()
                WHERE
                """ + DOMAIN + KEY, values);
    }

    int setOwnerAppIfNull(Key key, String ownerAppId) {
        var values = new LinkedHashMap<>(params(key));
        values.put("ownerApp", ownerAppId);
        return sql.update("""
                UPDATE governed_product_object o
                SET owner_app_id = :ownerApp, updated_at = now()
                WHERE
                """ + DOMAIN + KEY + " AND o.owner_app_id IS NULL", values);
    }

    int clearOwnerApp(String domainId, String appId) {
        return db.update("""
                UPDATE governed_product_object
                SET owner_app_id = NULL, updated_at = now()
                WHERE scope = 'domain' AND domain_id = ? AND owner_app_id = ?
                """, domainId, appId);
    }

    void delete(Key key) {
        sql.update("DELETE FROM governed_product_object o WHERE " + DOMAIN + KEY, params(key));
    }

    void replaceReferences(Key key, List<Reference> edges) {
        db.update("DELETE FROM governed_product_reference WHERE domain_id = ? AND source_kind = ? AND source_id = ?",
                key.domainId(), key.kind().name(), key.id());
        insertReferences(key, edges);
    }

    void insertReferences(Key key, List<Reference> edges) {
        if (edges.isEmpty()) return;
        db.batchUpdate("""
                INSERT INTO governed_product_reference (domain_id, source_kind, source_id, target_kind, target_id, usage)
                VALUES (?, ?, ?, ?, ?, ?)
                """, edges.stream().distinct().map(edge -> new Object[]{
                    key.domainId(), key.kind().name(), key.id(), edge.targetKind().name(), edge.targetId(), edge.usage()
                }).toList());
    }

    private static void filter(List<String> filters, Map<String, Object> values, String condition, String key, Object value) {
        if (value != null) {
            filters.add(condition);
            values.put(key, value);
        }
    }

    private static Map<String, Object> params(Key key) {
        return Map.of("domain", key.domainId(), "kind", key.kind().name(), "id", key.id());
    }

    private static Map<String, Object> writeParams(Key key, String owner, String ownerAppId, String name, String status, String definition) {
        var values = new LinkedHashMap<>(params(key));
        values.put("owner", owner);
        values.put("ownerApp", ownerAppId);
        values.put("name", name);
        values.put("status", status);
        values.put("definition", definition);
        return values;
    }

    private static String select(boolean definition, boolean references) {
        return METADATA + (definition ? ", o.definition::text AS definition_json" : "")
                + (references ? REFERENCES : "") + OBJECTS;
    }

    private RowMapper<StoredRecord> mapper(boolean definition, boolean references) {
        return (rs, row) -> {
            try {
                String ownerId = rs.getString("owner_id");
                List<String> coauthorIds = parseStringList(rs.getString("coauthor_ids_json"));
                String ownerAppId = rs.getString("owner_app_id");
                var effective = new LinkedHashSet<String>(coauthorIds);
                String appOwnerId = rs.getString("app_owner_id");
                if (appOwnerId != null && !appOwnerId.isBlank()) effective.add(appOwnerId);
                effective.addAll(parseStringList(rs.getString("app_coauthor_ids_json")));
                if (ownerId != null && !ownerId.isBlank()) effective.remove(ownerId);
                return new StoredRecord(rs.getString("domain_id"), Kind.valueOf(rs.getString("kind")), rs.getString("id"),
                        ownerId, coauthorIds, List.copyOf(effective), ownerAppId,
                        rs.getString("name"), rs.getString("status"), rs.getInt("revision"),
                        rs.getString("storage_version"), rs.getObject("created_at", OffsetDateTime.class).toInstant().toString(),
                        rs.getObject("updated_at", OffsetDateTime.class).toInstant().toString(),
                        definition ? json.readTree(rs.getString("definition_json")) : null,
                        references ? json.readValue(rs.getString("references_json"),
                                json.getTypeFactory().constructCollectionType(List.class, Reference.class)) : null, rs.getString("scope"));
            } catch (JsonProcessingException e) {
                throw new IllegalStateException("Invalid persisted governed product JSON", e);
            }
        };
    }

    private List<String> parseStringList(String raw) throws JsonProcessingException {
        if (raw == null || raw.isBlank()) return List.of();
        List<String> parsed = json.readValue(raw, json.getTypeFactory().constructCollectionType(List.class, String.class));
        if (parsed == null || parsed.isEmpty()) return List.of();
        var clean = new LinkedHashSet<String>();
        for (String item : parsed) {
            if (item != null && !item.isBlank()) clean.add(item);
        }
        return List.copyOf(clean);
    }
}
