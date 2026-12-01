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
public final class EnterpriseAuthorizationSubjects implements AuthorizationSubjects {
    private final UserPermissionSvc permissions;
    private final OrganizationSvc organizations;
    private final DomainMemberPolicy members;

    public EnterpriseAuthorizationSubjects(UserPermissionSvc permissions, OrganizationSvc organizations,
                                            DomainMemberPolicy members) {
        this.permissions = permissions;
        this.organizations = organizations;
        this.members = members;
    }

    @Override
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

    @Override public boolean entryEntitlement(ObjectTarget entry) { return false; }

    @Override public boolean objectEntitlement(String userId, ObjectTarget target, Verb verb) { return false; }
    @Override public boolean domainWideObjectEntitlement(Kind kind, Verb verb) { return false; }

    @Override public boolean managementEntitlement(String operationId) { return false; }
    @Override public boolean unrestrictedStandaloneActions() { return false; }

    @Override
    public List<String> organizationCodes(String domainId, Set<String> roots, GrantScope.Kind kind) {
        return organizations.codesFromRoots(roots, OrganizationScope.valueOf(kind.name().toUpperCase(Locale.ROOT)), domainId);
    }
}
