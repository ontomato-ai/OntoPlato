package io.ontomato.dataengine.service.sys.bean;

/**
 * Where a derived user attribute reads its values: every {@code valueField} of the records of {@code className}
 * whose {@code matchField} equals the member's account field {@code accountField}.
 */
public record PermissionAttributeSource(
        String attrName, String className, String matchField, String accountField, String valueField) {}
