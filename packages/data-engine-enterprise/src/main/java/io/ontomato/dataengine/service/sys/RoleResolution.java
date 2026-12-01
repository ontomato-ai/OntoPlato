package io.ontomato.dataengine.service.sys;

import java.util.Set;

import io.ontomato.dataengine.service.sys.OrganizationSvc.UserOrganizationAuthorization;

/** The effective roles and their sources for one user in one domain. */
public record RoleResolution(
        Set<String> effectiveRoleIds,
        Set<String> directRoleIds,
        UserOrganizationAuthorization organizationAuthorization,
        boolean administrator) {
    public RoleResolution {
        effectiveRoleIds = Set.copyOf(effectiveRoleIds);
        directRoleIds = Set.copyOf(directRoleIds);
    }
}
