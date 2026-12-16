package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.DomainDefaultObjectGrants;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * One-time reconciliation backfilling missing read-only management operations for the default
 * regular {@code user} role in existing domains where its object policies already grant
 * corresponding {@code USER} built-in entries (e.g. ontology graph, business knowledge, skills,
 * MCP services, and workflows). Runs once after {@code 20261212-p9-authorization-model} and never
 * mutates shared custom policies or restores entries/operations later revoked by an administrator.
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class DefaultUserRoleReadOperationsMigration implements DataEngineMigration {
    public static final String ID = "20261214-default-user-role-read-operations";

    private record DefaultUserRole(String domainId, String roleId) {}

    private final JdbcTemplate jdbc;
    private final ApplicationEntryPolicies entryPolicies;

    @Override
    public String id() {
        return ID;
    }

    @Override
    public void run() {
        if (!hasTable("sys_role")
                || !hasTable("sys_post")
                || !hasTable("sys_role_post_rlt")
                || !hasTable("object_policy_grant")
                || !hasTable("management_policy_operation")) {
            return;
        }

        List<DefaultUserRole> userRoles = jdbc.query("""
                SELECT r.domain_id, r.id AS role_id
                FROM sys_role r
                WHERE r.role_name = 'user' AND r.role_type = 0
                ORDER BY r.domain_id, r.id
                """, (rs, row) -> new DefaultUserRole(rs.getString("domain_id"), rs.getString("role_id")));

        int updatedRoles = 0;
        int grantedOperations = 0;
        for (DefaultUserRole role : userRoles) {
            Set<String> grantedEntries = new LinkedHashSet<>(jdbc.queryForList("""
                    SELECT DISTINCT g.target_key
                    FROM sys_role_post_rlt rp
                    JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = ? AND p.post_type = ?
                    JOIN object_policy_grant g ON g.domain_id = ? AND g.policy_id = rp.post_id
                    WHERE rp.role_id = ? AND rp.post_type = ?
                      AND g.target_kind = 'ENTRY' AND g.verb = 'ENTER'
                    """, String.class, role.domainId(), PolicyTypes.OBJECT, role.domainId(),
                    role.roleId(), PolicyTypes.OBJECT));

            Set<String> required = DomainDefaultObjectGrants.userManagementOperationsForEntries(grantedEntries);
            if (required.isEmpty()) continue;

            Set<String> existing = new LinkedHashSet<>(jdbc.queryForList("""
                    SELECT DISTINCT m.operation_id
                    FROM sys_role_post_rlt rp
                    JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = ? AND p.post_type = ?
                    JOIN management_policy_operation m ON m.domain_id = ? AND m.policy_id = rp.post_id
                    WHERE rp.role_id = ?
                    """, String.class, role.domainId(), PolicyTypes.MANAGEMENT, role.domainId(),
                    role.roleId()));

            var missing = new LinkedHashSet<String>();
            for (String operation : required) {
                if (!existing.contains(operation)) {
                    missing.add(operation);
                }
            }
            if (missing.isEmpty()) continue;

            entryPolicies.grantUserReadManagementOperations(role.domainId(), role.roleId(), missing);
            updatedRoles++;
            grantedOperations += missing.size();
        }

        if (updatedRoles > 0) {
            log.info("Backfilled {} read-only management operation(s) across {} default user role(s)",
                    grantedOperations, updatedRoles);
        }
    }

    private boolean hasTable(String table) {
        return Boolean.TRUE.equals(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, table));
    }
}
