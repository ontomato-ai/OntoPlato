package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class MemberPlatformAccessQuery {
    /** Fixed administrator operations are identified by the flag, alongside assigned operation IDs. */
    public record RoleAccess(String roleId, String roleCode, Set<String> managementOperations,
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
            .map(role -> new RoleName(role.getId(), role.getRoleName())).toList();
    }

    public List<RoleAccess> rolesInDomain(String domainId) {
        var rolePolicies = authorization.domainRolePolicies(domainId).stream()
                .collect(Collectors.groupingBy(PolicyRef::roleId));
        var operationIds = authorization.domainManagementOperations(domainId);
        var workflowPolicies = authorization.domainObjectGrants(domainId).stream()
                .filter(grant -> grant.target().kind() == Kind.WORKFLOW && grant.verb() == Verb.CREATE)
                .map(grant -> grant.policyId()).collect(Collectors.toSet());
        return roles.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream().map(role -> {
            var policies = rolePolicies.getOrDefault(role.getId(), List.of());
            var operations = policies.stream().filter(policy -> policy.kind() == PolicyKind.MANAGEMENT)
                    .flatMap(policy -> operationIds.getOrDefault(policy.policyId(), Set.of()).stream())
                    .collect(Collectors.toUnmodifiableSet());
            boolean canCreateWorkflow = policies.stream().anyMatch(policy -> policy.kind() == PolicyKind.OBJECT
                    && workflowPolicies.contains(policy.policyId()));
            return new RoleAccess(role.getId(), role.getRoleName(), operations,
                    Integer.valueOf(1).equals(role.getRoleType()), canCreateWorkflow);
        }).toList();
    }
}
