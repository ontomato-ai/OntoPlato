package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.OntologyNeighborFacts.ID_PADDING;

import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import java.util.List;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.stereotype.Component;

@Component
public class MemberPermissionPolicyDirectory {
    public record Policy(String id, String name, Integer type, Boolean fullData, String parentId) {}

    public record PolicyName(String id, String name) {}

    public record RolePolicy(String roleId, String policyId) {}

    public record PolicyDataPermission(String policyId, String className) {}

    public record PolicyDataNeighbor(String policyId, String className, String policyName) {}

    private static final String DATA_PERMISSIONS = """
        FROM sys_data_permission permission
        JOIN sys_post post ON post.id=permission.post_id
        %s
        WHERE post.domain_id=? AND post.post_type=? AND permission.class_name ~ '[^[:space:]]'
        """;
    private static final String DATA_PERMISSION_ORDER = " ORDER BY permission.post_id, permission.class_name";

    private final JdbcTemplate db;

    public MemberPermissionPolicyDirectory(JdbcTemplate db) {
        this.db = db;
    }

    public List<Policy> listPolicies(String domainId) {
        return db.query("""
            SELECT p.id, p.post_name, p.post_type, p.full_data, p.parent_id,
                   EXISTS (
                       SELECT 1 FROM sys_role_post_rlt rp
                       JOIN sys_role r ON r.id = rp.role_id
                       WHERE rp.post_id = p.id AND r.domain_id = p.domain_id AND r.role_type = ?
                   ) AS reserved
            FROM sys_post p WHERE p.domain_id=? ORDER BY p.id
            """, (row, index) -> new Policy(row.getString("id"),
                DomainMemberPolicy.displayPolicyName(row.getBoolean("reserved"), row.getString("post_name")),
                row.getObject("post_type", Integer.class), row.getInt("full_data") == 1, row.getString("parent_id")),
            DomainMemberPolicy.ROLE_TYPE, domainId);
    }

    public List<PolicyName> policyNamesInDomain(String domainId, Set<String> policyIds) {
        if (policyIds.isEmpty()) return List.of();
        return db.query("""
            SELECT p.id, p.post_name,
                   EXISTS (
                       SELECT 1 FROM sys_role_post_rlt rp
                       JOIN sys_role r ON r.id = rp.role_id
                       WHERE rp.post_id = p.id AND r.domain_id = p.domain_id AND r.role_type = ?
                   ) AS reserved
            FROM sys_post p WHERE p.domain_id=? AND p.id = ANY (?)
            """,
            (row, index) -> new PolicyName(row.getString("id"),
                DomainMemberPolicy.displayPolicyName(row.getBoolean("reserved"), row.getString("post_name"))),
            DomainMemberPolicy.ROLE_TYPE, domainId,
            new SqlArrayValue("varchar", policyIds.toArray()));
    }

    public long countInDomain(String domainId) {
        return db.queryForObject("SELECT COUNT(*) FROM sys_post WHERE domain_id=?", Long.class, domainId);
    }

    public List<RolePolicy> listRolePolicies(String domainId) {
        return db.query("""
            SELECT DISTINCT r.role_id, r.post_id
            FROM sys_role_post_rlt r
            JOIN sys_role role ON role.id=r.role_id
            JOIN sys_post post ON post.id=r.post_id AND post.domain_id=role.domain_id
            WHERE role.domain_id=? ORDER BY r.role_id, r.post_id
            """, (row, index) -> new RolePolicy(row.getString("role_id"), row.getString("post_id")), domainId);
    }

    public List<PolicyDataPermission> listPolicyDataPermissions(String domainId) {
        return db.query("SELECT DISTINCT permission.post_id, permission.class_name\n"
            + DATA_PERMISSIONS.formatted("") + DATA_PERMISSION_ORDER,
            (row, index) -> new PolicyDataPermission(row.getString("post_id"), row.getString("class_name")), domainId, PolicyTypes.BUSINESS_DATA);
    }

    public List<PolicyDataNeighbor> policyDataNeighbors(String domainId, String centerId, boolean outgoing) {
        // Preserve the original row order before the graph deduplicates normalized IDs.
        var scope = outgoing ? " AND post.id=? AND scoped.type_id<>''" : " AND scoped.type_id=?";
        return db.query("SELECT DISTINCT permission.post_id, permission.class_name, post.post_name, scoped.type_id\n"
            + DATA_PERMISSIONS.formatted("CROSS JOIN LATERAL (SELECT btrim(permission.class_name, ?) AS type_id) scoped")
            + scope + DATA_PERMISSION_ORDER,
            (row, index) -> new PolicyDataNeighbor(row.getString("post_id"), row.getString("type_id"), row.getString("post_name")),
            ID_PADDING, domainId, PolicyTypes.BUSINESS_DATA, centerId);
    }
}
