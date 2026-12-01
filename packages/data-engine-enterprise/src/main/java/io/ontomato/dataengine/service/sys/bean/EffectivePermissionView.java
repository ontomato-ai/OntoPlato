package io.ontomato.dataengine.service.sys.bean;

import java.util.List;
import java.util.Map;

import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.service.sys.UserSvc.AccountSummary;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

public record EffectivePermissionView(
        List<SysRole> directRoles,
        List<OrganizationRoleGrantView> organizationRoleGrants,
        List<SysRole> effectiveRoles,
        UserDataPermission subjectDataPermission,
        UserDataPermission managedOrganizationDataPermission,
        UserDataPermission effectiveDataPermission,
        /**
         * Organization data shared with the user, each with the grant that shares it and the parts
         * managedOrganizationDataPermission is merged from.
         */
        List<OrganizationShareSource> organizationShares,
        /** Root-to-node names of every organization referenced above. */
        Map<String, List<String>> organizationPaths,
        /** Organization path and name of every position referenced above. */
        Map<String, List<String>> positionPaths,
        /** Accounts of the members named by member scopes. */
        Map<String, AccountSummary> memberAccounts) {}
