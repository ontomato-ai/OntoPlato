package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.episteme.EpistemeGovernance;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayList;
import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * Single owner of default role policy names and target policy lookup for built-in roles
 * ({@code admin} and {@code user}) across domain creation, 4.1.9 upgrade, and startup reconciliation.
 */
final class DomainDefaultPolicies {
    static final String ADMIN_DATA_POLICY_NAME = "All Data Permissions";
    static final String ADMIN_MANAGEMENT_POLICY_NAME = "All Management Operations (Administrator)";
    static final String ADMIN_OBJECT_POLICY_NAME = "Application entries (Administrator)";
    static final String USER_OBJECT_POLICY_NAME = "Application entries (User)";
    static final String USER_READ_MANAGEMENT_POLICY_NAME = "Application read operations (User)";
    static final String LEGACY_UPGRADE_ADMIN_POLICY_NAME = "升级保留的域管理员对象权限";

    record RolePolicy(String roleId, String policyId) {}

    private DomainDefaultPolicies() {}

    static String createObjectPolicy(String domainId, String roleId, String policyName,
            PostSvc policies, SysRolePostRltDao rolePolicies) {
        return createPolicy(domainId, roleId, policyName, PolicyTypes.OBJECT, policies, rolePolicies);
    }

    static String createManagementPolicy(String domainId, String roleId, String policyName,
            PostSvc policies, SysRolePostRltDao rolePolicies) {
        return createPolicy(domainId, roleId, policyName, PolicyTypes.MANAGEMENT, policies, rolePolicies);
    }

    static String createPolicy(String domainId, String roleId, String policyName, int postType,
            PostSvc policies, SysRolePostRltDao rolePolicies) {
        var policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName(policyName);
        policy.setPostType(postType);
        policy.setFullData(postType == PolicyTypes.BUSINESS_DATA ? 1 : 0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String policyId = policies.createPresetPolicy(policy);
        rolePolicies.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(postType).build());
        return policyId;
    }

    static String findExclusiveDefault(JdbcTemplate jdbc, String domain, String roleId, String name, int type) {
        return jdbc.queryForList("""
                SELECT p.id FROM sys_post p
                JOIN sys_role_post_rlt link ON link.post_id = p.id AND link.post_type = p.post_type
                WHERE p.domain_id = ? AND link.role_id = ? AND p.post_name = ? AND p.post_type = ?
                  AND NOT EXISTS (SELECT 1 FROM sys_role_post_rlt shared
                                  WHERE shared.post_id = p.id AND shared.role_id IS DISTINCT FROM link.role_id)
                ORDER BY p.id LIMIT 1
                """, String.class, domain, roleId, name, type).stream().findFirst().orElse(null);
    }

    static void grantAdministratorObjects(JdbcAuthorizationStore store, String domain, String policy) {
        store.grantObject(new ObjectGrant(policy, new ObjectTarget(domain, Kind.ENTRY, AuthorizationWildcards.ALL),
                Verb.ENTER, null));
        for (var spec : ObjectPermissionVocabulary.objectSpecs()) {
            var target = new ObjectTarget(domain, spec.kind(), AuthorizationWildcards.ALL);
            store.grantObject(new ObjectGrant(policy, target, spec.highestAuthorVerb(), null));
            if (spec.action()) store.grantObject(new ObjectGrant(policy, target, Verb.EXECUTE, GrantScope.ALL));
        }
    }

    /**
     * Resolves the exclusive default object policy for each domain administrator role ({@code role_type = 1}),
     * creating {@value #ADMIN_OBJECT_POLICY_NAME} when none exists. Prefers canonical default policy names
     * over arbitrary entry-bearing policies so emptying the canonical default policy never diverts future
     * grants to another policy, and never targets {@code Episteme operators} or policies shared with other roles.
     */
    static List<String> findOrCreateAdministratorObjectPolicies(
            JdbcTemplate jdbc, PostSvc policies, SysRolePostRltDao rolePolicies, String domainId) {
        var roles = jdbc.query("""
                SELECT r.id AS role_id, existing.policy_id
                FROM sys_role r
                LEFT JOIN LATERAL (
                    SELECT p.id AS policy_id
                    FROM sys_post p
                    JOIN sys_role_post_rlt link ON link.post_id = p.id AND link.post_type = ?
                    WHERE p.domain_id = r.domain_id
                      AND p.post_type = ?
                      AND link.role_id = r.id
                      AND p.post_name <> ?
                      AND NOT EXISTS (
                          SELECT 1 FROM sys_role_post_rlt shared
                          WHERE shared.post_id = p.id AND shared.role_id IS DISTINCT FROM r.id
                      )
                    ORDER BY
                        CASE
                            WHEN p.post_name = ? THEN 0
                            WHEN p.post_name = ? THEN 1
                            WHEN EXISTS (
                                SELECT 1 FROM object_policy_grant g
                                WHERE g.domain_id = p.domain_id AND g.policy_id = p.id
                                  AND g.target_kind = 'ENTRY' AND g.verb = 'ENTER'
                            ) THEN 2
                            ELSE 3
                        END,
                        p.id
                    LIMIT 1
                ) existing ON true
                WHERE r.domain_id = ? AND r.role_type = 1
                ORDER BY r.id
                """,
                (rs, row) -> new RolePolicy(rs.getString("role_id"), rs.getString("policy_id")),
                PolicyTypes.OBJECT,
                PolicyTypes.OBJECT,
                EpistemeGovernance.OPERATOR_POLICY_NAME,
                ADMIN_OBJECT_POLICY_NAME,
                LEGACY_UPGRADE_ADMIN_POLICY_NAME,
                domainId);
        var result = new ArrayList<String>(roles.size());
        for (var role : roles) {
            String policyId = role.policyId() != null
                    ? role.policyId()
                    : createObjectPolicy(domainId, role.roleId(), ADMIN_OBJECT_POLICY_NAME, policies, rolePolicies);
            result.add(policyId);
        }
        return List.copyOf(result);
    }

    /**
     * Finds existing exclusive entry object policies attached to the domain's default regular {@code user}
     * role ({@code role_name = 'user' AND role_type = 0}). Prefers {@value #USER_OBJECT_POLICY_NAME} over
     * renamed entry-bearing policies, and returns empty when the role or its exclusive entry policy is absent.
     */
    static List<RolePolicy> findDefaultUserObjectPolicies(JdbcTemplate jdbc, String domainId) {
        return jdbc.query("""
                SELECT r.id AS role_id, existing.policy_id
                FROM sys_role r
                JOIN LATERAL (
                    SELECT p.id AS policy_id
                    FROM sys_post p
                    JOIN sys_role_post_rlt link ON link.post_id = p.id AND link.post_type = ?
                    WHERE p.domain_id = r.domain_id
                      AND p.post_type = ?
                      AND link.role_id = r.id
                      AND p.post_name <> ?
                      AND NOT EXISTS (
                          SELECT 1 FROM sys_role_post_rlt shared
                          WHERE shared.post_id = p.id AND shared.role_id IS DISTINCT FROM r.id
                      )
                      AND (
                          p.post_name = ?
                          OR EXISTS (
                              SELECT 1 FROM object_policy_grant g
                              WHERE g.domain_id = p.domain_id AND g.policy_id = p.id
                                AND g.target_kind = 'ENTRY' AND g.verb = 'ENTER'
                          )
                      )
                    ORDER BY
                        CASE WHEN p.post_name = ? THEN 0 ELSE 1 END,
                        p.id
                    LIMIT 1
                ) existing ON true
                WHERE r.domain_id = ? AND r.role_name = 'user' AND r.role_type = 0
                ORDER BY r.id
                """,
                (rs, row) -> new RolePolicy(rs.getString("role_id"), rs.getString("policy_id")),
                PolicyTypes.OBJECT,
                PolicyTypes.OBJECT,
                EpistemeGovernance.OPERATOR_POLICY_NAME,
                USER_OBJECT_POLICY_NAME,
                USER_OBJECT_POLICY_NAME,
                domainId);
    }

    /**
     * Resolves an existing exclusive management policy for {@code userRoleId} (preferring
     * {@value #USER_READ_MANAGEMENT_POLICY_NAME}) or creates {@value #USER_READ_MANAGEMENT_POLICY_NAME}
     * when none exists. Never mutates management policies shared with other roles.
     */
    static String findOrCreateUserManagementPolicy(
            JdbcTemplate jdbc, PostSvc policies, SysRolePostRltDao rolePolicies, String domainId, String userRoleId) {
        var existing = jdbc.queryForList("""
                SELECT p.id
                FROM sys_post p
                JOIN sys_role_post_rlt link ON link.post_id = p.id AND link.post_type = ?
                WHERE p.domain_id = ?
                  AND p.post_type = ?
                  AND link.role_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM sys_role_post_rlt shared
                      WHERE shared.post_id = p.id AND shared.role_id IS DISTINCT FROM ?
                  )
                ORDER BY
                    CASE WHEN p.post_name = ? THEN 0 ELSE 1 END,
                    p.id
                LIMIT 1
                """,
                String.class,
                PolicyTypes.MANAGEMENT,
                domainId,
                PolicyTypes.MANAGEMENT,
                userRoleId,
                userRoleId,
                USER_READ_MANAGEMENT_POLICY_NAME);
        if (!existing.isEmpty()) {
            return existing.getFirst();
        }
        return createManagementPolicy(domainId, userRoleId, USER_READ_MANAGEMENT_POLICY_NAME, policies, rolePolicies);
    }
}
