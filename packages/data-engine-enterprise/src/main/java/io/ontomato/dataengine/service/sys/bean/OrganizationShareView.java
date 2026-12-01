package io.ontomato.dataengine.service.sys.bean;

/**
 * One shared data scope reaching a user: the grant recipient (grantType, sourceId, in organization orgId) and the
 * scope (scopeType, targetId, userId) whose organization-granted rows the user also sees. A relative scope is
 * reported once per base organization of the user, with that base as targetId.
 */
public record OrganizationShareView(
        String grantType,
        String sourceId,
        String orgId,
        String scopeType,
        String targetId,
        String userId) {}
