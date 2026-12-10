package io.ontomato.dataengine.service.authorization;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;

import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.RequiredArgsConstructor;

@Component
@RequiredArgsConstructor
public class DomainMemberPolicy {
    public static final String ROLE_NAME = "domain_member";
    public static final String POLICY_NAME = "domain_member_default";
    public static final int ROLE_TYPE = 2;

    private static final String RESERVED_POLICY_LINKS = """
            FROM sys_role_post_rlt rp
            JOIN sys_role r ON r.id = rp.role_id
            WHERE r.domain_id = ? AND r.role_type = ?
            """;

    private final JdbcTemplate jdbc;

    public static boolean isReservedRole(SysRole role) {
        return role != null && isReservedRoleType(role.getRoleType());
    }

    public static boolean isReservedRoleType(Integer roleType) {
        return Integer.valueOf(ROLE_TYPE).equals(roleType);
    }

    public static String domainWideDisplayName() {
        return domainWideDisplayName(GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag()));
    }

    public static String domainWideDisplayName(GovernancePanelCopy copy) {
        return copy.get("objectPerm.domainWide");
    }

    public static String displayRoleName(SysRole role) {
        return role == null ? null : displayRoleName(isReservedRole(role), role.getRoleName());
    }

    public static String displayRoleName(SysRole role, GovernancePanelCopy copy) {
        return role == null ? null : displayRoleName(isReservedRole(role), role.getRoleName(), copy);
    }

    public static String displayRoleName(boolean reserved, String storedName) {
        return reserved ? domainWideDisplayName() : storedName;
    }

    public static String displayRoleName(boolean reserved, String storedName, GovernancePanelCopy copy) {
        return reserved ? domainWideDisplayName(copy) : storedName;
    }

    public static String displayPolicyName(SysPost post, boolean reserved) {
        return post == null ? null : displayPolicyName(reserved, post.getPostName());
    }

    public static String displayPolicyName(SysPost post, boolean reserved, GovernancePanelCopy copy) {
        return post == null ? null : displayPolicyName(reserved, post.getPostName(), copy);
    }

    public static String displayPolicyName(boolean reserved, String storedName) {
        return reserved ? domainWideDisplayName() : storedName;
    }

    public static String displayPolicyName(boolean reserved, String storedName, GovernancePanelCopy copy) {
        return reserved ? domainWideDisplayName(copy) : storedName;
    }

    public static void requireAssignable(SysRole role) {
        SystemUtils.assertTrue(!isReservedRole(role), "The domain member role is managed by the domain lifecycle");
    }

    public static void validateExplicitMemberLink(SysRole role, SysRoleUserRlt link) {
        SystemUtils.assertTrue(!isReservedRole(role), "Explicit role-member link " + link.getId()
                + " cannot use the domain member role " + role.getId());
    }

    public static void validateRole(SysRole role) {
        SystemUtils.assertTrue(isReservedRole(role) == ROLE_NAME.equals(role.getRoleName()),
                "Invalid domain member role_name or role_type for role " + role.getId());
    }

    public static void requireUniqueRole(SysRole role, boolean alreadyPresent) {
        SystemUtils.assertTrue(!isReservedRole(role) || !alreadyPresent,
                "Duplicate domain member role: " + role.getId());
    }

    public static void requireRestoredRole(String domainId, boolean present) {
        SystemUtils.assertTrue(present, "Missing domain member role in domain " + domainId);
    }

    public static void validateLinkCount(SysRole role, int count, String key) {
        SystemUtils.assertTrue(!isReservedRole(role) || count == 1,
                "Domain member role " + role.getId() + " requires exactly one object policy link: " + key);
    }

    public static void validatePolicyLink(SysRole role, SysPost policy) {
        SystemUtils.assertTrue(!isReservedRole(role) || Objects.equals(PolicyTypes.OBJECT, policy.getPostType()),
                "Domain member role " + role.getId() + " requires an object policy, got " + policy.getId());
    }

    public void requirePolicyTypeOnEdit(SysPost policy, Integer requestedType) {
        SystemUtils.assertTrue(Objects.equals(policy.getPostType(), requestedType)
                || !isReservedPolicy(policy.getDomainId(), policy.getId()),
                "The domain member policy must remain an object policy");
    }

    public void requirePolicyNameOnEdit(SysPost policy, String requestedName) {
        SystemUtils.assertTrue(Objects.equals(policy.getPostName(), requestedName)
                || !isReservedPolicy(policy.getDomainId(), policy.getId()),
                "The domain member policy cannot be renamed");
    }

    public static void create(String domainId, SysRoleDao roles, PostSvc policies, SysRolePostRltDao links) {
        SysRole role = new SysRole();
        role.setDomainId(domainId);
        role.setRoleName(ROLE_NAME);
        role.setRoleType(ROLE_TYPE);
        role.setRoleDesc("");
        validateRole(role);
        String roleId = roles.insert(role);

        SysPost policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName(POLICY_NAME);
        policy.setPostType(PolicyTypes.OBJECT);
        policy.setFullData(0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        validatePolicyLink(role, policy);
        String policyId = policies.createPresetPolicy(policy);
        links.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(PolicyTypes.OBJECT).build());
    }

    public PolicyRef require(String domainId) {
        List<PolicyRef> policies = jdbc.query("""
                SELECT r.id AS role_id, p.id AS policy_id
                FROM sys_role r
                LEFT JOIN sys_role_post_rlt rp ON rp.role_id = r.id
                LEFT JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = r.domain_id
                    AND p.post_type = ? AND rp.post_type = ?
                WHERE r.domain_id = ? AND r.role_type = ?
                """, (rs, row) -> new PolicyRef(rs.getString("role_id"), rs.getString("policy_id"), PolicyKind.OBJECT),
                PolicyTypes.OBJECT, PolicyTypes.OBJECT, domainId, ROLE_TYPE);
        if (policies.size() != 1 || policies.getFirst().policyId() == null) {
            throw new IllegalStateException("Missing or invalid domain member policy in domain " + domainId);
        }
        return policies.getFirst();
    }

    public Set<String> reservedPolicyIds(String domainId, Collection<String> ids) {
        if (ids.isEmpty()) return Set.of();
        var params = new ArrayList<Object>(ids.size() + 2);
        params.add(domainId);
        params.add(ROLE_TYPE);
        params.addAll(ids);
        String placeholders = String.join(", ", Collections.nCopies(ids.size(), "?"));
        return new HashSet<>(jdbc.queryForList("SELECT rp.post_id " + RESERVED_POLICY_LINKS
                + "AND rp.post_id IN (" + placeholders + ")", String.class, params.toArray()));
    }

    public boolean isReservedPolicy(String domainId, String policyId) {
        return jdbc.queryForObject("SELECT EXISTS (SELECT 1 " + RESERVED_POLICY_LINKS + "AND rp.post_id = ?)",
                Boolean.class, domainId, ROLE_TYPE, policyId);
    }
}
