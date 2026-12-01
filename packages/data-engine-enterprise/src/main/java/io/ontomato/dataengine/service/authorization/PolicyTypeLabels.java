package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;

/** The three policy types as an administrator sees them: name, tone and the copy key behind it. */
public final class PolicyTypeLabels {
    private PolicyTypeLabels() {}

    public static int type(Integer postType) {
        if (postType == null) return PolicyTypes.MANAGEMENT;
        return switch (postType) {
            case PolicyTypes.OBJECT -> PolicyTypes.OBJECT;
            case PolicyTypes.BUSINESS_DATA -> PolicyTypes.BUSINESS_DATA;
            default -> PolicyTypes.MANAGEMENT;
        };
    }

    public static String key(int policyType) {
        return switch (policyType) {
            case PolicyTypes.OBJECT -> "policy.type.object";
            case PolicyTypes.BUSINESS_DATA -> "policy.type.businessData";
            default -> "policy.type.management";
        };
    }

    public static String label(int policyType, GovernancePanelCopy copy) {
        return copy.get(key(policyType));
    }

    public static String tone(int policyType) {
        return switch (policyType) {
            case PolicyTypes.BUSINESS_DATA -> "warning";
            case PolicyTypes.OBJECT -> "success";
            default -> "info";
        };
    }
}
