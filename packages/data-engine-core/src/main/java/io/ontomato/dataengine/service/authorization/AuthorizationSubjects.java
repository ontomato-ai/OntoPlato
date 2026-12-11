package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.OrganizationScope;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import org.springframework.stereotype.Component;

@Component
public final class AuthorizationSubjects {
    private final UserPermissionSvc permissions;
    private final OrganizationSvc organizations;
    private final DomainMemberPolicy members;

    public AuthorizationSubjects(UserPermissionSvc permissions, OrganizationSvc organizations,
                                            DomainMemberPolicy members) {
        this.permissions = permissions;
        this.organizations = organizations;
        this.members = members;
    }

    public RoleResolution resolveRoles(String domainId, String userId) {
        return permissions.withReadAuthorization(userId, domainId, () -> {
            var roles = permissions.resolveRoles(userId, domainId);
            var effective = new LinkedHashSet<>(roles.effectiveRoleIds());
            var organization = roles.organizationAuthorization();
            var rootsByRole = new LinkedHashMap<>(organization.grantRootsByRole());
            if (domainId != null) {
                var memberRole = members.require(domainId).roleId();
                effective.add(memberRole);
                rootsByRole.put(memberRole, organization.membershipRoots());
            }
            return new RoleResolution(Set.copyOf(effective), roles.directRoleIds(),
                    organization.grants().stream().map(grant -> new RoleSource(grant.grantId(), grant.grantType(),
                            grant.sourceId(), grant.orgId(), grant.roleId())).toList(),
                    organization.membershipRoots(), Map.copyOf(rootsByRole),
                    roles.administrator());
        });
    }






    public List<String> organizationCodes(String domainId, Set<String> roots, GrantScope.Kind kind) {
        return organizations.codesFromRoots(roots, OrganizationScope.valueOf(kind.name().toUpperCase(Locale.ROOT)), domainId);
    }

    public Map<String, Set<String>> organizationRoleUsers(String domainId, Set<String> roleIds) {
        return organizations.roleUsersFromOrganizationGrants(domainId, roleIds);
    }
}
