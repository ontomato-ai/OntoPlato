package io.ontomato.dataengine.identity.spi;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import io.ontomato.dataengine.identity.spi.IdentityPlugin.VerifiedExternalIdentity;

/** Desired state read from an external directory. The engine alone applies it. */
public record DirectorySnapshot(
        String snapshotId, String generatedAt, List<DomainDirectorySnapshot> domains,
        List<GlobalDeparture> globalDepartures, List<PluginSkipped> skipped) {

    public DirectorySnapshot {
        domains = List.copyOf(domains);
        globalDepartures = globalDepartures == null ? List.of() : List.copyOf(globalDepartures);
        skipped = skipped == null ? List.of() : List.copyOf(skipped);
    }

    public enum AbsencePolicy { IGNORE, REVOKE_DOMAIN }

    public enum DepartureMatchBy { LOGIN_CODE, USER_NAME }

    public record ManagedScope(List<List<String>> rootOrgPaths, List<String> managedAttributeKeys,
            AbsencePolicy absencePolicy) {
        public ManagedScope {
            rootOrgPaths = rootOrgPaths.stream().map(DirectorySnapshot::trimSegments).toList();
            managedAttributeKeys = managedAttributeKeys == null ? List.of() : trimSegments(managedAttributeKeys);
            absencePolicy = absencePolicy == null ? AbsencePolicy.IGNORE : absencePolicy;
        }
    }

    public record SnapshotOrganization(List<String> path) {
        public SnapshotOrganization {
            path = trimSegments(path);
        }
    }

    /** Null orgPaths skips membership reconciliation for this member (existing memberships in surviving organizations stay untouched). */
    public record SnapshotMember(String loginCode, VerifiedExternalIdentity profile, List<List<String>> orgPaths,
            Map<String, List<String>> attributes) {
        public SnapshotMember {
            loginCode = loginCode == null ? null : loginCode.trim();
            orgPaths = orgPaths == null ? null : orgPaths.stream().map(DirectorySnapshot::trimSegments).toList();
            if (attributes == null) {
                attributes = Map.of();
            } else {
                Map<String, List<String>> normalized = new LinkedHashMap<>();
                attributes.forEach((key, values) -> normalized.put(key.trim(), values == null ? List.of()
                        : trimSegments(values).stream().filter(value -> !value.isEmpty()).distinct().toList()));
                attributes = Map.copyOf(normalized);
            }
        }
    }

    public record PluginSkipped(String who, String reason) {}

    public record DomainDirectorySnapshot(String domainId, ManagedScope managedScope,
            List<SnapshotOrganization> organizations, List<SnapshotMember> members, List<PluginSkipped> skipped) {
        public DomainDirectorySnapshot {
            domainId = domainId == null ? null : domainId.trim();
            organizations = organizations == null ? List.of() : List.copyOf(organizations);
            members = members == null ? List.of() : List.copyOf(members);
            skipped = skipped == null ? List.of() : List.copyOf(skipped);
        }
    }

    public record GlobalDeparture(DepartureMatchBy matchBy, String loginCode, String userName) {
        public GlobalDeparture {
            matchBy = matchBy == null ? DepartureMatchBy.LOGIN_CODE : matchBy;
            loginCode = loginCode == null ? null : loginCode.trim();
            userName = userName == null ? null : userName.trim();
        }
    }

    private static List<String> trimSegments(List<String> segments) {
        return segments.stream().map(String::trim).toList();
    }
}
