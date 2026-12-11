package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import java.time.Instant;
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
        PANEL, PROJECTION, COMPONENT, OBJECT_TYPE, ACTION, METRIC, READ_FUNCTION,
        AGENT, SKILL, DASHBOARD_CARD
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
            @JsonInclude(JsonInclude.Include.ALWAYS) String ownerId, String name, String status,
            int revision, String storageVersion, String createdAt, String updatedAt,
            JsonNode definition, List<Reference> references) {
        Key key() { return new Key(domainId, kind, id); }
    }

    public record GetInput(String domainId, Kind kind, List<String> ids,
            Map<String, KnownRevision> knownRevisions, boolean includeReferences) {}
    public record GetResult(List<StoredRecord> items, List<String> unchangedIds) {}
    public record RevisionsInput(String domainId, List<Target> targets) {}
    public record Items(List<StoredRecord> items) {}

    public record TargetFilter(TargetKind targetKind, List<String> targetIds, String usage) {}
    public record ListInput(String domainId, boolean allDomains, Kind kind, List<String> ids, List<String> ownerIds,
            TargetFilter targetFilter, boolean includeDefinition, boolean includeReferences, Integer limit) {}
    public record ListResult(List<StoredRecord> items, long total) {}


    public record FirstPublication(String access, String policyId) {}
    public record UpsertInput(String domainId, Kind kind, String id, String ownerId, String name, String status,
            Integer expectedRevision, JsonNode definition, List<Reference> references, FirstPublication firstPublication,
            boolean enforceUserAuthorization) {}
    public record UpsertResult(StoredRecord record, boolean created) {}
    public record BatchInput(String domainId, List<UpsertInput> items, boolean enforceUserAuthorization) {}
    public record BatchResult(List<StoredRecord> records) {}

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

    public record InitializePresetAgentsInput(List<String> domainIds) {}
    public record InitializePresetAgentsResult(int domainsProcessed, int insertedCount, int updatedCount) {}

    public record MigrationItem(String domainId, Kind kind, String id,
            @JsonInclude(JsonInclude.Include.ALWAYS) String ownerId, String name, String status,
            int revision, JsonNode definition, Instant createdAt, Instant updatedAt, List<Reference> references) {}
    public record MigrationInput(List<MigrationItem> items) {}
    public record MigrationResult(int inserted, int skippedExisting, List<Key> skippedMissingDomains) {}

    public record GraphInput(String domainId, String locale) {}

    static ResponseStatusException badRequest(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }
}
