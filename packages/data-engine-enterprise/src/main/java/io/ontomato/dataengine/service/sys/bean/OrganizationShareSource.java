package io.ontomato.dataengine.service.sys.bean;

import java.util.List;

import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * One share reaching a user and what it contributes to the user's shared organization rows: the organizations its
 * scope covers, the number of current people in them, and each organization-granted role of those people with the
 * number of people it is given to and the rows it adds. These are the parts the shared rows are merged from.
 */
public record OrganizationShareSource(
        OrganizationShareView share,
        List<String> organizationIds,
        int coveredUsers,
        List<RoleContribution> roles) {

    /** Rows holds the role's row conditions bound with its contributors, and its full-row grants. */
    public record RoleContribution(String roleId, String roleName, int contributors, UserDataPermission rows) {}
}
