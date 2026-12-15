package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Collection;
import java.util.List;
import java.util.Set;
import org.springframework.context.annotation.DependsOn;
import org.springframework.dao.support.DataAccessUtils;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.stereotype.Repository;

/** Single authoritative registry for deployment-wide shared component packages and their declared members. */
@Repository
@DependsOn("governedProductStorageSchema")
public class PlatformComponentPackageStore {
    public record PackageRecord(String name, String version, String digest, JsonNode release) {}

    private final JdbcTemplate db;
    private final ObjectMapper json;

    public PlatformComponentPackageStore(JdbcTemplate db, ObjectMapper json) {
        this.db = db;
        this.json = json;
    }

    public List<PackageRecord> listPackages() {
        return db.query("""
                SELECT name, version, digest, release::text AS release_json
                FROM platform_component_package
                ORDER BY name ASC
                """, packageMapper());
    }

    public PackageRecord findPackage(String name) {
        return DataAccessUtils.singleResult(db.query("""
                SELECT name, version, digest, release::text AS release_json
                FROM platform_component_package
                WHERE name = ?
                """, packageMapper(), name));
    }

    public List<String> findMemberIdsByPackage(String packageName) {
        return db.queryForList("""
                SELECT component_id
                FROM platform_component_package_member
                WHERE package_name = ?
                ORDER BY component_id ASC
                """, String.class, packageName);
    }

    public List<String> listComponentIds() {
        return db.queryForList("""
                SELECT component_id
                FROM platform_component_package_member
                ORDER BY component_id ASC
                """, String.class);
    }

    public Set<String> findExistingComponentIds(Collection<String> componentIds) {
        if (componentIds.isEmpty()) return Set.of();
        return Set.copyOf(db.queryForList("""
                SELECT component_id
                FROM platform_component_package_member
                WHERE component_id = ANY (?)
                """, String.class, new SqlArrayValue("varchar", componentIds.toArray())));
    }

    public boolean existsComponent(String componentId) {
        if (componentId == null || componentId.isBlank()) return false;
        return Boolean.TRUE.equals(db.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM platform_component_package_member WHERE component_id = ?)",
                Boolean.class, componentId));
    }

    public void upsertPackage(String name, String version, String digest, String releaseJson) {
        db.update("""
                INSERT INTO platform_component_package (name, version, digest, release, created_at, updated_at)
                VALUES (?, ?, ?, CAST(? AS jsonb), now(), now())
                ON CONFLICT (name) DO UPDATE
                SET version = EXCLUDED.version,
                    digest = EXCLUDED.digest,
                    release = EXCLUDED.release,
                    updated_at = now()
                """, name, version, digest, releaseJson);
    }

    public void insertMember(String packageName, String componentId) {
        db.update("""
                INSERT INTO platform_component_package_member (package_name, component_id)
                VALUES (?, ?)
                """, packageName, componentId);
    }

    public void deleteMember(String componentId) {
        db.update("DELETE FROM platform_component_package_member WHERE component_id = ?", componentId);
    }

    public void deletePackage(String name) {
        db.update("DELETE FROM platform_component_package WHERE name = ?", name);
    }

    private RowMapper<PackageRecord> packageMapper() {
        return (rs, rowNum) -> {
            try {
                return new PackageRecord(
                        rs.getString("name"),
                        rs.getString("version"),
                        rs.getString("digest"),
                        json.readTree(rs.getString("release_json")));
            } catch (JsonProcessingException e) {
                throw new IllegalStateException("Invalid persisted platform component package JSON", e);
            }
        };
    }
}
