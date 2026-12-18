package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

public final class ProductStorageTypes {
    private ProductStorageTypes() {}

    public enum Kind {
        PANEL, PROJECTION, COMPONENT, OBJECT_DETAIL, AGENT, SKILL;

        public boolean sharedIdSpace() {
            return this == PANEL || this == PROJECTION || this == COMPONENT;
        }
    }

    public enum TargetKind {
        PANEL, PROJECTION, COMPONENT, OBJECT_TYPE, INTERFACE, ACTION, METRIC,
        READ_FUNCTION, AGENT, SKILL
    }

    public record Reference(TargetKind targetKind, String targetId, String usage) {}
    public record Target(Kind kind, String id) {}
    public record Key(String domainId, Kind kind, String id) {}
    public record KnownRevision(int revision, String storageVersion) {
        boolean matches(StoredRecord record) {
            return revision == record.revision()
                    && (storageVersion == null || storageVersion.equals(record.storageVersion()));
        }
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record StoredRecord(String domainId, Kind kind, String id,
            @JsonInclude(JsonInclude.Include.ALWAYS) String ownerId,
            List<String> coauthorIds, List<String> effectiveCoauthorIds, String ownerAppId,
            String name, String status,
            int revision, String storageVersion, String createdAt, String updatedAt,
            JsonNode definition, List<Reference> references, String scope) {
        public StoredRecord {
            coauthorIds = coauthorIds == null ? List.of() : List.copyOf(coauthorIds);
            effectiveCoauthorIds = effectiveCoauthorIds == null ? List.of() : List.copyOf(effectiveCoauthorIds);
        }

        public StoredRecord(String domainId, Kind kind, String id, String ownerId, List<String> coauthorIds,
                List<String> effectiveCoauthorIds, String ownerAppId, String name, String status, int revision,
                String storageVersion, String createdAt, String updatedAt, JsonNode definition, List<Reference> references) {
            this(domainId, kind, id, ownerId, coauthorIds, effectiveCoauthorIds, ownerAppId, name, status, revision,
                    storageVersion, createdAt, updatedAt, definition, references, "domain");
        }

        StoredRecord withReferences(boolean include) {
            if (include) return this;
            return new StoredRecord(domainId, kind, id, ownerId, coauthorIds, effectiveCoauthorIds, ownerAppId,
                    name, status, revision, storageVersion, createdAt, updatedAt, definition, null, scope);
        }

        public StoredRecord(String domainId, Kind kind, String id, String ownerId, String name, String status,
                int revision, String storageVersion, String createdAt, String updatedAt,
                JsonNode definition, List<Reference> references) {
            this(domainId, kind, id, ownerId, List.of(), List.of(), null, name, status,
                    revision, storageVersion, createdAt, updatedAt, definition, references);
        }

        Key key() { return new Key(domainId, kind, id); }
    }

    public record GetInput(String domainId, Kind kind, List<String> ids,
            Map<String, KnownRevision> knownRevisions, boolean includeReferences) {}
    public record GetResult(List<StoredRecord> items, List<String> unchangedIds) {}
    public record RevisionsInput(String domainId, List<Target> targets, Boolean includePersonal) {
        public RevisionsInput(String domainId, List<Target> targets) {
            this(domainId, targets, false);
        }
    }
    public record Items(List<StoredRecord> items) {}

    public record TargetFilter(TargetKind targetKind, List<String> targetIds, String usage) {}
    public record ListInput(String domainId, boolean allDomains, Kind kind, List<String> ids, List<String> ownerIds,
            TargetFilter targetFilter, boolean includeDefinition, boolean includeReferences, Integer limit) {}
    public record ListResult(List<StoredRecord> items, long total) {}


    public record FirstPublication(String access, String policyId) {}
    public record UpsertInput(String domainId, Kind kind, String id, String ownerId, String ownerAppId, String name, String status,
            Integer expectedRevision, JsonNode definition, List<Reference> references, FirstPublication firstPublication,
            boolean enforceUserAuthorization) {
        public UpsertInput(String domainId, Kind kind, String id, String ownerId, String name, String status,
                Integer expectedRevision, JsonNode definition, List<Reference> references, FirstPublication firstPublication,
                boolean enforceUserAuthorization) {
            this(domainId, kind, id, ownerId, null, name, status, expectedRevision, definition, references, firstPublication,
                    enforceUserAuthorization);
        }
    }
    public record UpsertResult(StoredRecord record, boolean created) {}
    public record BatchInput(String domainId, List<UpsertInput> items, boolean enforceUserAuthorization) {}
    public record BatchResult(List<StoredRecord> records) {}

    public enum OwnerAppMigrationStatus { MIGRATED, ALREADY_MATCHED, ORPHANED, CONFLICT }
    public record OwnerAppMigrationItem(Kind kind, String id, String appId) {}
    public record MigrateOwnerAppsInput(String domainId, List<OwnerAppMigrationItem> items) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record OwnerAppMigrationOutcome(Kind kind, String id, String appId,
            OwnerAppMigrationStatus status, String existingOwnerAppId) {}
    public record MigrateOwnerAppsResult(List<OwnerAppMigrationOutcome> outcomes) {}

    public record DeleteInput(String domainId, Kind kind, String id, Integer expectedRevision,
            boolean cascadeExclusiveProjections, List<String> cascadeAllowedProjectionIds,
            List<String> cascadeExcludedProjectionIds, List<Target> ignoreReferrers, boolean enforceUserAuthorization) {}
    public record Deleted(Kind kind, String id, int revision) {}
    public record DeleteResult(List<Deleted> deleted, List<String> retainedProjectionIdsWithoutEdit) {}

    public record UsedByInput(String domainId, TargetKind targetKind, String targetId, boolean allDomains,
            boolean filterByViewer) {
        UsedByInput(String domainId, TargetKind targetKind, String targetId, boolean allDomains) {
            this(domainId, targetKind, targetId, allDomains, false);
        }
    }
    public record ApplicationUse(String applicationId, Map<String, String> names, String entryId, String path) {}
    public record FrameUse(String id, Map<String, String> names) {}
    public record ProductUse(String domainId, String id, String name, boolean builtin) {}
    public record ObjectDetailUse(String domainId, String className) {}
    public record ComponentUse(String domainId, String id, String name) {}
    public record AgentUse(String domainId, String id, String name) {}
    public record HiddenCounts(int panels, int projections, int components, int agents) {
        public static final HiddenCounts ZERO = new HiddenCounts(0, 0, 0, 0);
    }
    public record UsedBy(List<ApplicationUse> applications, List<FrameUse> frames, List<ProductUse> panels,
            List<ProductUse> projections, List<ObjectDetailUse> objectDetails, List<ComponentUse> components,
            List<AgentUse> agents, HiddenCounts hiddenCounts) {}

    public record GraphInput(String domainId, String locale) {}

    public record PolicyCatalogInput(String domainId, String locale, boolean includeDistribution) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PolicyCatalogItem(String id, String label, String description, String ownerId) {}
    public record PolicyCatalogResult(List<PolicyCatalogItem> panels, List<PolicyCatalogItem> projections,
            List<PolicyCatalogItem> components) {}

    static ResponseStatusException badRequest(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }
}
