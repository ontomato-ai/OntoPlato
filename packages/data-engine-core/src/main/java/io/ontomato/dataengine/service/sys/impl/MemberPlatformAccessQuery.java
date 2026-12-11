package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import java.util.TreeSet;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class MemberPlatformAccessQuery {
    /** Fixed administrator groups are identified by the flag, alongside assigned management group grants. */
    public record RoleAccess(String roleId, String roleCode, List<String> managementOperations,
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
        var grantsByPolicy = authorization.domainManagementOperations(domainId);
        return roles.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream().map(role -> {
            var policies = rolePolicies.getOrDefault(role.getId(), List.of());
            var operations = new TreeSet<String>();
            policies.stream().filter(policy -> policy.kind() == PolicyKind.MANAGEMENT)
                    .forEach(policy -> operations.addAll(grantsByPolicy.getOrDefault(policy.policyId(), Set.of())));
            boolean canCreateWorkflow = Integer.valueOf(1).equals(role.getRoleType()) || operations.contains(ObjectSave.WORKFLOW);
            return new RoleAccess(role.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName()), List.copyOf(operations),
                    Integer.valueOf(1).equals(role.getRoleType()), canCreateWorkflow);
        }).toList();
    }
}
