package io.ontomato.dataengine.service;

import java.util.regex.Pattern;

/**
 * Single Java source of truth for component reference classification, mirroring
 * {@code packages/contracts/src/component-reference.ts}.
 */
public final class ComponentReferences {
    public static final String DOMAIN_COMPONENT_PREFIX = "domain-component:";
    public static final String DOMAIN_PACKAGE_PREFIX = "domain-package:";
    public static final String SDK_PACKAGE = "@ontomato/sdk";
    public static final int MAX_ID_LENGTH = 200;

    private static final Pattern PACKAGE_NAME = Pattern.compile(
            "^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$");
    private static final Pattern LOCAL_COMPONENT_ID = Pattern.compile(
            "^(?:@[^@\\s/:]+/)?[^@\\s/:]+:[^@\\s/:]+$");

    public enum Source {
        SDK,
        PLATFORM_PACKAGE,
        DOMAIN_PACKAGE,
        DOMAIN_COMPONENT
    }

    public record Reference(
            Source source,
            String componentId,
            String packageRef,
            String packageName,
            String memberName,
            String declarationId) {}

    private ComponentReferences() {}

    public static boolean isValidPackageName(String name) {
        return name != null
                && !name.isEmpty()
                && PACKAGE_NAME.matcher(name).matches()
                && !(name + ":").equals(DOMAIN_COMPONENT_PREFIX);
    }

    public static boolean isValidLocalComponentId(String declarationId) {
        return declarationId != null
                && declarationId.length() <= MAX_ID_LENGTH
                && LOCAL_COMPONENT_ID.matcher(declarationId).matches();
    }

    /**
     * Parses a site component reference into its exact source classification.
     * Returns {@code null} when the input does not conform to any valid component reference form.
     */
    public static Reference parse(String componentId) {
        if (componentId == null || componentId.isEmpty() || componentId.length() > MAX_ID_LENGTH) {
            return null;
        }
        if (componentId.startsWith(DOMAIN_COMPONENT_PREFIX)) {
            if (!LOCAL_COMPONENT_ID.matcher(componentId).matches()) {
                return null;
            }
            String memberName = componentId.substring(DOMAIN_COMPONENT_PREFIX.length());
            return new Reference(Source.DOMAIN_COMPONENT, componentId, null, null, memberName, componentId);
        }

        // Split the member first: "domain-package:Pie" still identifies the platform package named "domain-package".
        int separator = componentId.lastIndexOf(':');
        if (separator <= 0 || separator == componentId.length() - 1) {
            return null;
        }
        String packageRef = componentId.substring(0, separator);
        String memberName = componentId.substring(separator + 1);
        if (packageRef.startsWith(DOMAIN_PACKAGE_PREFIX)) {
            String packageName = packageRef.substring(DOMAIN_PACKAGE_PREFIX.length());
            String declarationId = packageName + ":" + memberName;
            if (!isValidPackageName(packageName) || !LOCAL_COMPONENT_ID.matcher(declarationId).matches()) {
                return null;
            }
            return new Reference(Source.DOMAIN_PACKAGE, componentId, packageRef, packageName, memberName, declarationId);
        }

        if (!LOCAL_COMPONENT_ID.matcher(componentId).matches()) {
            return null;
        }
        Source source = SDK_PACKAGE.equals(packageRef) ? Source.SDK : Source.PLATFORM_PACKAGE;
        return new Reference(source, componentId, packageRef, packageRef, memberName, componentId);
    }

    public static String domainPackageComponentId(String packageName, String declarationId) {
        if (!isValidPackageName(packageName) || declarationId == null
                || !declarationId.startsWith(packageName + ":")) {
            throw new IllegalArgumentException("Invalid domain package declaration ID: " + declarationId);
        }
        String fullId = DOMAIN_PACKAGE_PREFIX + declarationId;
        Reference parsed = parse(fullId);
        if (parsed == null || parsed.source() != Source.DOMAIN_PACKAGE || !packageName.equals(parsed.packageName())) {
            throw new IllegalArgumentException("Invalid domain package component ID: " + fullId);
        }
        return fullId;
    }

    public static boolean isDomainComponentId(String id) {
        Reference ref = parse(id);
        return ref != null && ref.source() == Source.DOMAIN_COMPONENT;
    }

    public static boolean isDomainPackageComponentId(String id) {
        Reference ref = parse(id);
        return ref != null && ref.source() == Source.DOMAIN_PACKAGE;
    }

    /** True for domain-owned standalone components and domain package members. */
    public static boolean isDomainOwnedComponent(String id) {
        Reference ref = parse(id);
        return ref != null && (ref.source() == Source.DOMAIN_COMPONENT || ref.source() == Source.DOMAIN_PACKAGE);
    }

    /** True for platform-provided SDK and platform package components only. */
    public static boolean isPlatformComponent(String id) {
        Reference ref = parse(id);
        return ref != null && (ref.source() == Source.SDK || ref.source() == Source.PLATFORM_PACKAGE);
    }

    /** True when the ID is domain-owned or carries a malformed domain-component/domain-package prefix. */
    public static boolean isDomainScopedOrReserved(String id) {
        if (id == null) return false;
        if (id.startsWith(DOMAIN_COMPONENT_PREFIX)) return true;
        int separator = id.lastIndexOf(':');
        if (separator > 0 && id.substring(0, separator).startsWith(DOMAIN_PACKAGE_PREFIX)) return true;
        return isDomainOwnedComponent(id);
    }
}
