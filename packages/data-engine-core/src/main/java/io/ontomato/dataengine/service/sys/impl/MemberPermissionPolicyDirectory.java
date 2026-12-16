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
        WHERE post.domain_id=? AND post.post_type=? AND post.full_data IS DISTINCT FROM ? AND permission.class_name ~ '[^[:space:]]'
        """;
    private static final String DATA_PERMISSION_ORDER = " ORDER BY permission.post_id, permission.class_name";

    private final JdbcTemplate db;
    private final DomainMemberPolicy domainMemberPolicy;

    public MemberPermissionPolicyDirectory(JdbcTemplate db, DomainMemberPolicy domainMemberPolicy) {
        this.db = db;
        this.domainMemberPolicy = domainMemberPolicy;
    }

    public List<Policy> listPolicies(String domainId) {
        Set<String> reservedPolicyIds = domainMemberPolicy.reservedPolicyIds(domainId);
        return db.query("""
            SELECT id, post_name, post_type, full_data, parent_id
            FROM sys_post WHERE domain_id=? ORDER BY id
            """, (row, index) -> {
                String id = row.getString("id");
                Integer postType = row.getObject("post_type", Integer.class);
                return new Policy(id,
                    DomainMemberPolicy.displayName(reservedPolicyIds.contains(id), row.getString("post_name")),
                    postType, PolicyTypes.isFullData(postType, row.getInt("full_data")), row.getString("parent_id"));
            }, domainId);
    }

    public List<PolicyName> policyNamesInDomain(String domainId, Set<String> policyIds) {
        if (policyIds.isEmpty()) return List.of();
        Set<String> reservedPolicyIds = domainMemberPolicy.reservedPolicyIds(domainId);
        return db.query("SELECT id, post_name FROM sys_post WHERE domain_id=? AND id = ANY (?)",
            (row, index) -> {
                String id = row.getString("id");
                return new PolicyName(id,
                    DomainMemberPolicy.displayName(reservedPolicyIds.contains(id), row.getString("post_name")));
            },
            domainId, new SqlArrayValue("varchar", policyIds.toArray()));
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
            (row, index) -> new PolicyDataPermission(row.getString("post_id"), row.getString("class_name")),
            domainId, PolicyTypes.BUSINESS_DATA, PolicyTypes.FULL_DATA_FLAG);
    }

    public List<PolicyDataNeighbor> policyDataNeighbors(String domainId, String centerId, boolean outgoing) {
        // Preserve the original row order before the graph deduplicates normalized IDs.
        var scope = outgoing ? " AND post.id=? AND scoped.type_id<>''" : " AND scoped.type_id=?";
        return db.query("SELECT DISTINCT permission.post_id, permission.class_name, post.post_name, scoped.type_id\n"
            + DATA_PERMISSIONS.formatted("CROSS JOIN LATERAL (SELECT btrim(permission.class_name, ?) AS type_id) scoped")
            + scope + DATA_PERMISSION_ORDER,
            (row, index) -> new PolicyDataNeighbor(row.getString("post_id"), row.getString("type_id"), row.getString("post_name")),
            ID_PADDING, domainId, PolicyTypes.BUSINESS_DATA, PolicyTypes.FULL_DATA_FLAG, centerId);
    }
}
