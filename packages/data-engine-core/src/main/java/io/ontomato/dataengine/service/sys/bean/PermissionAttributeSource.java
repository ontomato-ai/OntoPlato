package io.ontomato.dataengine.service.sys.bean;

/**
 * Where a derived user attribute reads its values: every {@code valueField} of the records of {@code className}
 * whose {@code matchField} equals the member's account field {@code accountField}. {@code match} is
 * {@code exact} (the default) or {@code ignoreCase}, which compares both sides lowercased.
 */
public record PermissionAttributeSource(
        String attrName, String className, String matchField, String accountField, String valueField, String match) {}
