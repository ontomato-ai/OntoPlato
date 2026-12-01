package io.ontomato.dataengine.service.sys.bean;

public record OrganizationRoleGrantView(
        String grantId,
        String grantType,
        String sourceId,
        String orgId,
        String roleId) {}
