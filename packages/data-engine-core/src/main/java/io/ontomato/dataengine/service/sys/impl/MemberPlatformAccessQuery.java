package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ManagementGroupGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class MemberPlatformAccessQuery {
    /** Fixed administrator groups are identified by the flag, alongside assigned management group grants. */
    public record RoleAccess(String roleId, String roleCode, List<ManagementGroupGrant> managementGroups,
                      boolean managementRole, boolean canCreateWorkflow) {}

    public record RoleName(String roleId, String roleCode) {}

    private final SysRoleDao roles;
    private final JdbcAuthorizationStore authorization;

    public long countRolesInDomain(String domainId) {
        if (domainId == null || domainId.isBlank()) return 0;
        return roles.countInDomain(domainId);
    }

    public List<RoleName> roleNamesInDomain(String domainId, Set<String> roleIds) {
        return roles.getByIds(roleIds).stream().filter(role -> domainId.equals(role.getDomainId()))
            .map(role -> new RoleName(role.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName())))
            .toList();
    }

    public List<RoleAccess> rolesInDomain(String domainId) {
        var rolePolicies = authorization.domainRolePolicies(domainId).stream()
                .collect(Collectors.groupingBy(PolicyRef::roleId));
        var groupGrantsByPolicy = authorization.domainManagementGroups(domainId);
        var workflowPolicies = authorization.domainObjectGrants(domainId).stream()
                .filter(grant -> grant.target().kind() == Kind.WORKFLOW && grant.verb() == Verb.CREATE)
                .map(grant -> grant.policyId()).collect(Collectors.toSet());
        return roles.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream().map(role -> {
            var policies = rolePolicies.getOrDefault(role.getId(), List.of());
            var merged = new LinkedHashMap<String, ManagementOperations.Access>();
            policies.stream().filter(policy -> policy.kind() == PolicyKind.MANAGEMENT)
                    .forEach(policy -> groupGrantsByPolicy.getOrDefault(policy.policyId(), Map.of())
                            .forEach((groupId, access) -> merged.merge(groupId, access, ManagementOperations.Access::max)));
            var managementGroups = merged.entrySet().stream()
                    .sorted(Map.Entry.comparingByKey())
                    .map(entry -> new ManagementGroupGrant(entry.getKey(), entry.getValue()))
                    .toList();
            boolean canCreateWorkflow = policies.stream().anyMatch(policy -> policy.kind() == PolicyKind.OBJECT
                    && workflowPolicies.contains(policy.policyId()));
            return new RoleAccess(role.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName()), managementGroups,
                    Integer.valueOf(1).equals(role.getRoleType()), canCreateWorkflow);
        }).toList();
    }
}
