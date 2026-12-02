package io.ontomato.dataengine.service.identityplugin;

import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import io.ontomato.dataengine.identity.spi.DirectorySnapshot;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.DepartureMatchBy;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.DomainDirectorySnapshot;

/** Checks external directory data before any synchronization writes occur. */
final class DirectorySnapshotValidator {
    private DirectorySnapshotValidator() {}

    static DirectorySnapshot validate(DirectorySnapshot snapshot, Set<String> targetDomains) {
        Set<String> seen = new HashSet<>();
        for (var domain : snapshot.domains()) {
            if (!targetDomains.contains(domain.domainId()) || !seen.add(domain.domainId())) {
                throw invalid("Unexpected or duplicate directory domain: " + domain.domainId());
            }
            validateDomain(domain);
        }
        for (var departure : snapshot.globalDepartures()) {
            String key = departure.matchBy() == DepartureMatchBy.LOGIN_CODE ? departure.loginCode() : departure.userName();
            if (key == null || key.isBlank()) {
                throw invalid("Directory departure is missing its matching value");
            }
        }
        return snapshot;
    }

    private static void validateDomain(DomainDirectorySnapshot domain) {
        var scope = domain.managedScope();
        var roots = scope.rootOrgPaths();
        if (roots.isEmpty()) {
            throw invalid("Domain " + domain.domainId() + " requires managed roots");
        }
        roots.forEach(path -> validatePath(path, true));
        if (scope.managedAttributeKeys().stream().anyMatch(String::isBlank)) {
            throw invalid("Managed attribute keys must not be blank");
        }
        for (var organization : domain.organizations()) {
            validateManagedPath(organization.path(), roots, false);
        }
        Set<String> members = new HashSet<>();
        for (var member : domain.members()) {
            if (member.loginCode() == null || member.loginCode().isBlank() || !members.add(member.loginCode())) {
                throw invalid("Blank or duplicate directory member login code");
            }
            if (member.orgPaths() != null) {
                member.orgPaths().forEach(path -> validateManagedPath(path, roots, true));
            }
            for (Map.Entry<String, List<String>> attribute : member.attributes().entrySet()) {
                if (!scope.managedAttributeKeys().contains(attribute.getKey())) {
                    throw invalid("Directory member attribute is outside the managed scope: " + attribute.getKey());
                }
            }
        }
    }

    private static void validateManagedPath(List<String> path, List<List<String>> roots, boolean allowEmpty) {
        validatePath(path, allowEmpty);
        if (!isPathUnderAnyRoot(path, roots, allowEmpty)) {
            throw invalid("Directory organization path is outside the managed scope");
        }
    }

    private static void validatePath(List<String> path, boolean allowEmpty) {
        if ((!allowEmpty && path.isEmpty()) || path.stream().anyMatch(String::isBlank)) {
            throw invalid("Directory organization path contains a blank segment or is empty");
        }
    }

    static boolean isPathUnderAnyRoot(List<String> path, List<List<String>> roots) {
        return isPathUnderAnyRoot(path, roots, false);
    }

    static boolean isPathUnderAnyRoot(List<String> path, List<List<String>> roots, boolean allowEmpty) {
        if (path.isEmpty()) {
            return allowEmpty && roots.stream().anyMatch(List::isEmpty);
        }
        return roots.stream().anyMatch(root -> path.size() >= root.size()
                && path.subList(0, root.size()).equals(root));
    }

    private static IdentityPluginException invalid(String message) {
        return new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED", message);
    }
}
