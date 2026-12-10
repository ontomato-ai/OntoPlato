package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.context.annotation.DependsOn;
import org.springframework.dao.support.DataAccessUtils;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
@DependsOn("governedProductStorageSchema")
class GovernedProductStore {
    private static final String OBJECTS = " FROM governed_product_object o ";
    private static final String METADATA = """
            SELECT o.domain_id, o.kind, o.id, o.owner_id, o.name, o.status, o.revision,
                   o.xmin::text AS storage_version, o.created_at, o.updated_at
            """;
    private static final String REFERENCES = """
            , (SELECT coalesce(jsonb_agg(jsonb_build_object(
                       'targetKind', r.target_kind, 'targetId', r.target_id, 'usage', r.usage)
                       ORDER BY r.target_kind, r.target_id, r.usage), '[]'::jsonb)
               FROM governed_product_reference r
               WHERE (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id))::text
               AS references_json
            """;
    private static final String KEY = "o.domain_id = :domain AND o.kind = :kind AND o.id = :id";
    private static final String INSERT = """
            INSERT INTO governed_product_object
                (domain_id, kind, id, owner_id, name, status, revision, definition, created_at, updated_at)
            VALUES (:domain, :kind, :id, :owner, :name, :status, :revision, CAST(:definition AS jsonb),
                    coalesce(:created, now()), coalesce(:updated, now()))
            """;
    private static final String NAME_BUCKET = "CASE WHEN btrim(o.name) = '' THEN 1 ELSE 0 END";

    private final JdbcTemplate db;
    private final NamedParameterJdbcTemplate sql;
    private final ObjectMapper json;

    GovernedProductStore(JdbcTemplate db, ObjectMapper json) {
        this.db = db;
        this.sql = new NamedParameterJdbcTemplate(db);
        this.json = json;
    }

    void lockDomain(String domain) {
        db.queryForObject("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", Object.class, "governed-product:" + domain);
    }

    boolean exists(Key key) {
        return sql.queryForObject("SELECT EXISTS (SELECT 1" + OBJECTS + "WHERE " + KEY + ")", params(key), Boolean.class);
    }

    boolean sharedIdTaken(Key key) {
        return db.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM governed_product_object
                WHERE domain_id = ? AND id = ? AND kind IN ('PANEL', 'PROJECTION', 'COMPONENT'))
                """, Boolean.class, key.domainId(), key.id());
    }

    StoredRecord find(Key key, boolean definition, boolean references) {
        return DataAccessUtils.singleResult(sql.query(select(definition, references) + "WHERE " + KEY,
                params(key), mapper(definition, references)));
    }

    List<StoredRecord> byIds(String domain, Kind kind, List<String> ids, boolean definition, boolean references) {
        if (ids.isEmpty()) return List.of();
        return sql.query(select(definition, references) + "WHERE o.domain_id = :domain AND o.kind = :kind AND o.id IN (:ids) ORDER BY o.id",
                Map.of("domain", domain, "kind", kind.name(), "ids", ids), mapper(definition, references));
    }

    List<StoredRecord> revisions(String domain, List<Target> targets) {
        if (targets.isEmpty()) return List.of();
        var pairs = targets.stream().map(t -> new Object[]{t.kind().name(), t.id()}).toList();
        return sql.query(select(false, false) + "WHERE o.domain_id = :domain AND (o.kind, o.id) IN (:pairs) ORDER BY o.kind, o.id",
                Map.of("domain", domain, "pairs", pairs), mapper(false, false));
    }

    ListResult list(ListInput input) {
        if ((input.ids() != null && input.ids().isEmpty()) || (input.ownerIds() != null && input.ownerIds().isEmpty())
                || (input.targetFilter() != null && input.targetFilter().targetIds().isEmpty())) {
            return new ListResult(List.of(), 0, null);
        }

        var filters = new ArrayList<String>();
        var values = new LinkedHashMap<String, Object>();
        filter(filters, values, "o.kind = :kind", "kind", input.kind().name());
        if (!input.allDomains()) filter(filters, values, "o.domain_id = :domain", "domain", input.domainId());
        filter(filters, values, "o.id IN (:ids)", "ids", input.ids());
        filter(filters, values, "o.owner_id IN (:owners)", "owners", input.ownerIds());
        filter(filters, values, "o.status = :status", "status", input.status());
        filter(filters, values, "(strpos(lower(o.name), lower(:query)) > 0 OR strpos(lower(o.id), lower(:query)) > 0)",
                "query", input.query());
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
        if (total == 0) return new ListResult(List.of(), 0, null);

        boolean byName = input.sort() == Sort.name;
        String key = byName ? "lower(o.name)" : "o.updated_at";
        String order = byName ? NAME_BUCKET + " ASC, " + key + " ASC, o.id ASC" : key + " DESC, o.id DESC";
        String domainColumn = input.allDomains() ? ", o.domain_id" : "";
        String domainParam = input.allDomains() ? ", :cursorDomain" : "";
        if (input.allDomains()) order += domainColumn + (byName ? " ASC" : " DESC");

        if (input.cursor() != null) {
            var cursor = input.cursor();
            String cursorKey = cursor.key();
            if (input.allDomains()) {
                int split = cursorKey.indexOf('\n');
                if (split <= 0) throw badRequest("Invalid cross-domain cursor.");
                values.put("cursorDomain", cursorKey.substring(0, split));
                cursorKey = cursorKey.substring(split + 1);
            }
            values.put("cursorKey", cursorKey);
            values.put("cursorId", cursor.id());
            where += byName
                    ? " AND (" + NAME_BUCKET + ", lower(o.name), o.id" + domainColumn + ") > "
                      + "(CASE WHEN btrim(:cursorKey) = '' THEN 1 ELSE 0 END, :cursorKey, :cursorId" + domainParam + ")"
                    : " AND (o.updated_at, o.id" + domainColumn + ") < (CAST(:cursorKey AS timestamptz), :cursorId" + domainParam + ")";
        }
        String page = "";
        if (input.limit() != null) {
            values.put("limit", input.limit().longValue() + 1);
            page += " LIMIT :limit";
        }
        if (input.offset() != null) {
            values.put("offset", input.offset());
            page += " OFFSET :offset";
        }
        var rows = sql.query(select(input.includeDefinition(), input.includeReferences())
                        .replace(METADATA, METADATA + ", " + key + "::text AS cursor_key")
                        + where + " ORDER BY " + order + page,
                values, (rs, row) -> new PageRow(mapper(input.includeDefinition(), input.includeReferences()).mapRow(rs, row),
                        byName ? rs.getString("cursor_key") : rs.getObject("updated_at", OffsetDateTime.class).toInstant().toString()));
        Cursor next = null;
        if (input.limit() != null && rows.size() > input.limit()) {
            rows = rows.subList(0, input.limit());
            var last = rows.getLast();
            next = new Cursor((input.allDomains() ? last.record().domainId() + "\n" : "") + last.key(), last.record().id());
        }
        return new ListResult(rows.stream().map(PageRow::record).toList(), total, next);
    }

    private record PageRow(StoredRecord record, String key) {}

    record GraphRow(StoredRecord record, Boolean template) {}

    List<GraphRow> graphRecords(String domain) {
        return sql.query((METADATA + ", CASE WHEN o.kind = 'PANEL' THEN o.definition -> 'template' = 'true'::jsonb END AS template"
                + REFERENCES + OBJECTS) + """
                WHERE o.domain_id = :domain AND o.kind IN ('PANEL', 'PROJECTION', 'OBJECT_DETAIL')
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
                WHERE EXISTS (SELECT 1 FROM governed_product_reference r
                WHERE (r.domain_id, r.source_kind, r.source_id) = (o.domain_id, o.kind, o.id)
                AND r.target_kind = :kind AND r.target_id = :id
                """ + domain + ") ORDER BY o.domain_id, o.kind, o.id", values, mapper(false, false));
    }

    List<String> domainIds() {
        return db.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class);
    }

    List<StoredRecord> presetAgents(String domain, List<String> kinds) {
        return sql.query(select(true, false) + """
                WHERE o.domain_id = :domain AND o.kind = 'AGENT' AND o.definition ->> 'kind' IN (:kinds)
                """, Map.of("domain", domain, "kinds", kinds), mapper(true, false));
    }

    int updatePresetPlacement(Key key, int sortOrder, String applicationId) {
        var values = new LinkedHashMap<>(params(key));
        values.put("sortOrder", sortOrder);
        values.put("applicationId", applicationId);
        return sql.update("""
                UPDATE governed_product_object o SET definition = jsonb_set(
                    jsonb_set(definition, '{sortOrder}', to_jsonb(CAST(:sortOrder AS integer))),
                    '{applicationId}', to_jsonb(CAST(:applicationId AS text))),
                    revision = revision + 1, updated_at = now()
                WHERE
                """ + KEY + """
                 AND (definition -> 'sortOrder' IS DISTINCT FROM to_jsonb(CAST(:sortOrder AS integer))
                  OR definition -> 'applicationId' IS DISTINCT FROM to_jsonb(CAST(:applicationId AS text)))
                """, values);
    }

    boolean hasCoreAssetReferrer(String domain, TargetKind kind, String id) {
        return db.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM governed_product_reference
                WHERE domain_id = ? AND target_kind = ? AND target_id = ?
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
        var values = writeParams(key, owner, name, status, definition);
        values.put("revision", revision);
        values.put("created", created == null ? null : created.atOffset(ZoneOffset.UTC));
        values.put("updated", updated == null ? null : updated.atOffset(ZoneOffset.UTC));
        return sql.update(INSERT + (migrate ? " ON CONFLICT (domain_id, kind, id) DO NOTHING" : ""), values);
    }

    void update(Key key, String owner, String name, String status, String definition) {
        sql.update("""
                UPDATE governed_product_object o SET owner_id = :owner, name = :name, status = :status,
                    revision = revision + 1, definition = CAST(:definition AS jsonb), updated_at = now()
                WHERE
                """ + KEY, writeParams(key, owner, name, status, definition));
    }

    void delete(Key key) {
        sql.update("DELETE FROM governed_product_object o WHERE " + KEY, params(key));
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

    private static Map<String, Object> writeParams(Key key, String owner, String name, String status, String definition) {
        var values = new LinkedHashMap<>(params(key));
        values.put("owner", owner);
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
                return new StoredRecord(rs.getString("domain_id"), Kind.valueOf(rs.getString("kind")), rs.getString("id"),
                        rs.getString("owner_id"), rs.getString("name"), rs.getString("status"), rs.getInt("revision"),
                        rs.getString("storage_version"), rs.getObject("created_at", OffsetDateTime.class).toInstant().toString(),
                        rs.getObject("updated_at", OffsetDateTime.class).toInstant().toString(),
                        definition ? json.readTree(rs.getString("definition_json")) : null,
                        references ? json.readValue(rs.getString("references_json"),
                                json.getTypeFactory().constructCollectionType(List.class, Reference.class)) : null);
            } catch (JsonProcessingException e) {
                throw new IllegalStateException("Invalid persisted governed product JSON", e);
            }
        };
    }
}
