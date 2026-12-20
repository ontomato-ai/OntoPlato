package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Map;
import org.springframework.context.annotation.DependsOn;
import org.springframework.dao.support.DataAccessUtils;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Repository;

/** Persistence repository for domain-scoped component package releases, binary files, and member links. */
@Repository
@DependsOn("governedProductStorageSchema")
class DomainComponentPackageStore {
    record PackageRecord(String domainId, String name, String version, String digest, JsonNode release) {}
    record MemberRecord(String domainId, String packageName, String componentId, String declarationId,
                        String ownerId, List<String> coauthorIds, int revision, List<String> files) {
        MemberRecord(String domainId, String packageName, String componentId, String declarationId,
                String ownerId, int revision, List<String> files) {
            this(domainId, packageName, componentId, declarationId, ownerId, List.of(), revision, files);
        }
    }

    private final JdbcTemplate db;
    private final NamedParameterJdbcTemplate sql;
    private final ObjectMapper json;

    DomainComponentPackageStore(JdbcTemplate db, ObjectMapper json) {
        this.db = db;
        this.sql = new NamedParameterJdbcTemplate(db);
        this.json = json;
    }

    List<PackageRecord> listPackages(String domainId) {
        return sql.query("""
                SELECT domain_id, name, version, digest, release::text AS release_json
                FROM domain_component_package
                WHERE domain_id = :domain
                ORDER BY name ASC
                """, Map.of("domain", domainId), packageMapper());
    }

    PackageRecord findPackage(String domainId, String name) {
        return DataAccessUtils.singleResult(sql.query("""
                SELECT domain_id, name, version, digest, release::text AS release_json
                FROM domain_component_package
                WHERE domain_id = :domain AND name = :name
                """, Map.of("domain", domainId, "name", name), packageMapper()));
    }

    List<PackageRecord> findPackagesByNames(String domainId, List<String> names) {
        if (names.isEmpty()) return List.of();
        return sql.query("""
                SELECT domain_id, name, version, digest, release::text AS release_json
                FROM domain_component_package
                WHERE domain_id = :domain AND name IN (:names)
                ORDER BY name ASC
                """, Map.of("domain", domainId, "names", names), packageMapper());
    }

    List<MemberRecord> findMembersByPackage(String domainId, String packageName) {
        return sql.query("""
                SELECT m.domain_id, m.package_name, m.component_id, m.declaration_id,
                       o.owner_id, o.coauthor_ids::text AS coauthor_ids_json, o.revision, m.files::text AS files_json
                FROM domain_component_package_member m
                JOIN governed_product_object o
                  ON o.domain_id = m.domain_id AND o.kind = m.kind AND o.id = m.component_id
                WHERE m.domain_id = :domain AND m.package_name = :pkg
                ORDER BY m.component_id ASC
                """, Map.of("domain", domainId, "pkg", packageName), memberMapper());
    }

    List<MemberRecord> findMembersByIds(String domainId, List<String> componentIds) {
        if (componentIds.isEmpty()) return List.of();
        return sql.query("""
                SELECT m.domain_id, m.package_name, m.component_id, m.declaration_id,
                       o.owner_id, o.coauthor_ids::text AS coauthor_ids_json, o.revision, m.files::text AS files_json
                FROM domain_component_package_member m
                JOIN governed_product_object o
                  ON o.domain_id = m.domain_id AND o.kind = m.kind AND o.id = m.component_id
                WHERE m.domain_id = :domain AND m.component_id IN (:ids)
                ORDER BY m.package_name ASC, m.component_id ASC
                """, Map.of("domain", domainId, "ids", componentIds), memberMapper());
    }

    MemberRecord findMember(String domainId, String componentId) {
        return DataAccessUtils.singleResult(sql.query("""
                SELECT m.domain_id, m.package_name, m.component_id, m.declaration_id,
                       o.owner_id, o.coauthor_ids::text AS coauthor_ids_json, o.revision, m.files::text AS files_json
                FROM domain_component_package_member m
                JOIN governed_product_object o
                  ON o.domain_id = m.domain_id AND o.kind = m.kind AND o.id = m.component_id
                WHERE m.domain_id = :domain AND m.component_id = :id
                """, Map.of("domain", domainId, "id", componentId), memberMapper()));
    }

    byte[] findFileBytes(String domainId, String packageName, String path) {
        return DataAccessUtils.singleResult(db.query("""
                SELECT content FROM domain_component_package_file
                WHERE domain_id = ? AND package_name = ? AND path = ?
                """, (rs, rowNum) -> rs.getBytes("content"), domainId, packageName, path));
    }

    void upsertPackage(String domainId, String name, String version, String digest, String releaseJson) {
        db.update("""
                INSERT INTO domain_component_package (domain_id, name, version, digest, release, created_at, updated_at)
                VALUES (?, ?, ?, ?, CAST(? AS jsonb), now(), now())
                ON CONFLICT (domain_id, name) DO UPDATE
                SET version = EXCLUDED.version,
                    digest = EXCLUDED.digest,
                    release = EXCLUDED.release,
                    updated_at = now()
                """, domainId, name, version, digest, releaseJson);
    }

    void replaceFiles(String domainId, String packageName, Map<String, byte[]> files) {
        db.update("DELETE FROM domain_component_package_file WHERE domain_id = ? AND package_name = ?",
                domainId, packageName);
        if (files.isEmpty()) return;
        var rows = files.entrySet().stream()
                .map(entry -> new Object[]{domainId, packageName, entry.getKey(), entry.getValue()})
                .toList();
        db.batchUpdate("""
                INSERT INTO domain_component_package_file (domain_id, package_name, path, content)
                VALUES (?, ?, ?, ?)
                """, rows);
    }

    void upsertMember(String domainId, String packageName, String componentId, String declarationId, String filesJson) {
        db.update("""
                INSERT INTO domain_component_package_member (domain_id, package_name, kind, component_id, declaration_id, files)
                VALUES (?, ?, 'COMPONENT', ?, ?, CAST(? AS jsonb))
                ON CONFLICT (domain_id, component_id) DO UPDATE
                SET package_name = EXCLUDED.package_name,
                    declaration_id = EXCLUDED.declaration_id,
                    files = EXCLUDED.files
                """, domainId, packageName, componentId, declarationId, filesJson);
    }

    void deleteMember(String domainId, String componentId) {
        db.update("DELETE FROM domain_component_package_member WHERE domain_id = ? AND component_id = ?",
                domainId, componentId);
    }

    void deletePackage(String domainId, String name) {
        db.update("DELETE FROM domain_component_package_file WHERE domain_id = ? AND package_name = ?",
                domainId, name);
        db.update("DELETE FROM domain_component_package WHERE domain_id = ? AND name = ?",
                domainId, name);
    }

    private RowMapper<PackageRecord> packageMapper() {
        return (rs, rowNum) -> {
            try {
                return new PackageRecord(
                        rs.getString("domain_id"),
                        rs.getString("name"),
                        rs.getString("version"),
                        rs.getString("digest"),
                        json.readTree(rs.getString("release_json")));
            } catch (JsonProcessingException e) {
                throw new IllegalStateException("Invalid persisted domain component package JSON", e);
            }
        };
    }

    private RowMapper<MemberRecord> memberMapper() {
        return (rs, rowNum) -> {
            try {
                List<String> files = json.readValue(rs.getString("files_json"),
                        json.getTypeFactory().constructCollectionType(List.class, String.class));
                String rawCoauthors = rs.getString("coauthor_ids_json");
                List<String> coauthors = rawCoauthors == null || rawCoauthors.isBlank() ? List.of()
                        : json.readValue(rawCoauthors, json.getTypeFactory().constructCollectionType(List.class, String.class));
                return new MemberRecord(
                        rs.getString("domain_id"),
                        rs.getString("package_name"),
                        rs.getString("component_id"),
                        rs.getString("declaration_id"),
                        rs.getString("owner_id"),
                        coauthors == null ? List.of() : List.copyOf(coauthors),
                        rs.getInt("revision"),
                        List.copyOf(files));
            } catch (JsonProcessingException e) {
                throw new IllegalStateException("Invalid persisted domain component package member files JSON", e);
            }
        };
    }
}
