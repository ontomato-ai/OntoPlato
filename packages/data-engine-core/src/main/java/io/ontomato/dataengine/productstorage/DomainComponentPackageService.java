package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Facts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Grant;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.PackageFacts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Product;
import io.ontomato.dataengine.service.ComponentReferences;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

/**
 * Owns atomic domain component package persistence, member governance, authorization,
 * reference protection, and authorized asset delivery in the data engine.
 */
@Service
public class DomainComponentPackageService {
    public static final String PRODUCT_KIND = "DOMAIN_COMPONENT_PACKAGE";
    private static final Pattern DIGEST = Pattern.compile("^[0-9a-f]{64}$");
    private static final Pattern ENTRY_SUBPATH = Pattern.compile("^[a-zA-Z0-9._/-]+$");
    private static final int MAX_RESOLVE_BATCH = 200;

    public record PackageListInput(String domainId) {}
    public record PackageListResult(List<JsonNode> releases) {}
    public record PublicationAccess(String kind, String policyId) {}
    public record PrepareInput(String domainId, String name, String operation, PublicationAccess publicationAccess) {}
    public record PrepareResult(@JsonInclude(JsonInclude.Include.ALWAYS) JsonNode current) {}

    public record SaveMetadata(String domainId, String expectedDigest, JsonNode release,
                               Map<String, List<String>> memberFiles, PublicationAccess publicationAccess) {}
    public record MarketSaveMetadata(String domainId, String expectedDigest, JsonNode release,
                                     Map<String, List<String>> memberFiles, PublicationAccess publicationAccess,
                                     PackageFacts artifact) {}
    public record PackageSummary(String name, String version, String digest, List<String> componentIds) {}
    public record MarketSaveResult(PackageSummary summary, Installation installation) {}

    public record DeleteInput(String domainId, String name, String expectedDigest) {}
    public record MarketDeleteInput(String domainId, UUID instanceId, String name, String expectedDigest) {}
    public record MarketAdoptInput(String domainId, String name, String expectedDigest, PackageFacts artifact) {}

    public record ResolveInput(String domainId, List<String> componentIds) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record ResolvedPackage(String name, String version, String digest,
                                  Map<String, String> entries, List<String> styles, List<JsonNode> components) {}
    public record ResolveResult(List<ResolvedPackage> packages) {}

    public record AssetInput(String domainId, String componentId, String digest, String path) {}
    public record AssetBytes(byte[] bytes, MediaType contentType) {}

    private record ValidatedRelease(String name, String version, String digest,
                                    Map<String, String> entries, List<String> styles,
                                    List<DeclaredMember> members, Map<String, List<String>> memberFiles) {}
    private record DeclaredMember(String fullId, String declarationId, JsonNode declaration) {}

    private final DomainComponentPackageStore packages;
    private final GovernedProductStore products;
    private final GovernedProductStorageService storage;
    private final TransactionTemplate transactions;
    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final JdbcAuthorizationStore grants;
    private final MarketInstallationStore installations;
    private final AuditLogDao audit;
    private final ObjectMapper json;

    DomainComponentPackageService(
            DomainComponentPackageStore packages,
            GovernedProductStore products,
            GovernedProductStorageService storage,
            TransactionTemplate transactions,
            AuthorizationService authorization,
            AuthorizationPolicies policies,
            JdbcAuthorizationStore grants,
            MarketInstallationStore installations,
            AuditLogDao audit,
            ObjectMapper json) {
        this.packages = packages;
        this.products = products;
        this.storage = storage;
        this.transactions = transactions;
        this.authorization = authorization;
        this.policies = policies;
        this.grants = grants;
        this.installations = installations;
        this.audit = audit;
        this.json = json;
    }

    static String packageProductId(String name) {
        return "domain-package:" + name;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public PackageListResult list(String domainId) {
        requireDomain(domainId);
        return new PackageListResult(packages.listPackages(domainId).stream()
                .map(DomainComponentPackageStore.PackageRecord::release)
                .toList());
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public PrepareResult prepare(PrepareInput input, SubjectContext subject) {
        if (input == null) throw invalidRequest("Prepare request body is required.");
        requireDomain(input.domainId());
        requirePackageName(input.name());
        if (!"install".equals(input.operation()) && !"delete".equals(input.operation())) {
            throw invalidRequest("Operation must be 'install' or 'delete'.");
        }
        var selection = parsePublicationAccess(input.publicationAccess());
        var existing = packages.findPackage(input.domainId(), input.name());
        if ("delete".equals(input.operation())) {
            if (existing == null) throw packageNotFound(input.name());
            var members = packages.findMembersByPackage(input.domainId(), input.name());
            requireEditAll(subject, members);
            return new PrepareResult(existing.release());
        }

        requireAllowed(authorization.decide(subject, ObjectSave.request(AuthorizationTypes.Kind.COMPONENT)));
        validateFirstPublication(subject, selection);
        if (existing != null) {
            var members = packages.findMembersByPackage(input.domainId(), input.name());
            requireEditAll(subject, members);
        }
        return new PrepareResult(existing == null ? null : existing.release());
    }

    public PackageSummary save(SaveMetadata metadata, Map<String, byte[]> files, SubjectContext subject) {
        if (metadata == null) throw invalidRequest("Package save metadata is required.");
        requireDomain(metadata.domainId());
        if (metadata.expectedDigest() != null && !isValidDigest(metadata.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }
        var selection = parsePublicationAccess(metadata.publicationAccess());
        var validatedFiles = validateUploadedFiles(files);
        var validated = validateRelease(metadata.release(), metadata.memberFiles(), validatedFiles);

        return transactions.execute(tx -> {
            String domainId = metadata.domainId();
            products.lockDomain(domainId);
            var summary = persistPackage(domainId, metadata.expectedDigest(), metadata.release(),
                    validated, validatedFiles, selection, subject, null);
            installations.deleteByProduct(domainId, PRODUCT_KIND, packageProductId(validated.name()));
            return summary;
        });
    }

    public MarketSaveResult marketSave(MarketSaveMetadata metadata, Map<String, byte[]> files, SubjectContext subject) {
        if (metadata == null || metadata.artifact() == null) {
            throw invalidRequest("Market package save metadata and artifact facts are required.");
        }
        requireDomain(metadata.domainId());
        if (metadata.expectedDigest() != null && !isValidDigest(metadata.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }
        var selection = parsePublicationAccess(metadata.publicationAccess());
        var validatedFiles = validateUploadedFiles(files);
        var validated = validateRelease(metadata.release(), metadata.memberFiles(), validatedFiles);
        var artifact = metadata.artifact();

        return transactions.execute(tx -> {
            String domainId = metadata.domainId();
            products.lockDomain(domainId);

            String productId = packageProductId(validated.name());
            var slotOwners = installations.findByProduct(domainId, PRODUCT_KIND, productId);
            Installation prior = null;
            if (!slotOwners.isEmpty()) {
                var owner = slotOwners.getFirst();
                if (!owner.facts().id().equals(artifact.id())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT",
                            "Domain component package '" + validated.name() + "' is already managed by " + owner.facts().id());
                }
                if (!owner.instanceId().equals(artifact.instanceId())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                            "Domain component package installation changed");
                }
                prior = owner;
            }
            for (var existingById : installations.findByMarketId(domainId, artifact.id())) {
                if (prior == null || !existingById.instanceId().equals(prior.instanceId())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT",
                            "Market package " + artifact.id() + " is already installed in this domain.");
                }
            }

            var createdGrants = new ArrayList<Grant>();
            var summary = persistPackage(domainId, metadata.expectedDigest(), metadata.release(),
                    validated, validatedFiles, selection, subject, createdGrants);
            if (prior != null && grants != null) {
                var currentIds = new LinkedHashSet<>(summary.componentIds());
                for (var grant : prior.facts().grants()) {
                    if (currentIds.contains(grant.targetId())
                            && grants.policyObjectGrants(domainId, grant.policyId()).stream()
                                    .anyMatch(row -> matchesGrant(grant, row))) {
                        createdGrants.add(grant);
                    }
                }
            }
            var facts = buildFacts(artifact, validated.name(), validated.version(), validated.members(),
                    createdGrants.stream().distinct().toList());
            var record = new Installation(artifact.instanceId(), domainId, facts);
            var saved = prior == null ? installations.create(record) : installations.update(record);
            return new MarketSaveResult(summary, saved);
        });
    }

    public void delete(DeleteInput input, SubjectContext subject) {
        if (input == null) throw invalidRequest("Delete request body is required.");
        requireDomain(input.domainId());
        requirePackageName(input.name());
        if (!isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }

        transactions.executeWithoutResult(tx -> {
            String domainId = input.domainId();
            products.lockDomain(domainId);
            removePackage(domainId, input.name(), input.expectedDigest(), subject);
            installations.deleteByProduct(domainId, PRODUCT_KIND, packageProductId(input.name()));
        });
    }

    public void marketDelete(MarketDeleteInput input, SubjectContext subject) {
        if (input == null || input.instanceId() == null) {
            throw invalidRequest("Market delete request and instanceId are required.");
        }
        requireDomain(input.domainId());
        requirePackageName(input.name());
        if (!isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }

        transactions.executeWithoutResult(tx -> {
            String domainId = input.domainId();
            products.lockDomain(domainId);
            var prior = installations.get(domainId, input.instanceId());
            String productId = packageProductId(input.name());
            boolean ownsPackage = prior.facts().products().stream().anyMatch(product ->
                    PRODUCT_KIND.equals(product.kind()) && productId.equals(product.id())
                            && "installed".equals(product.ownership()));
            if (!ownsPackage) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                        "Installation does not own domain component package: " + input.name());
            }
            removePackage(domainId, input.name(), input.expectedDigest(), subject);
            installations.delete(domainId, input.instanceId());
        });
    }

    public Installation marketAdopt(MarketAdoptInput input, SubjectContext subject) {
        if (input == null || input.artifact() == null) {
            throw invalidRequest("Market adopt request and artifact facts are required.");
        }
        requireDomain(input.domainId());
        requirePackageName(input.name());
        if (!isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }
        var artifact = input.artifact();

        return transactions.execute(tx -> {
            String domainId = input.domainId();
            products.lockDomain(domainId);

            var existing = packages.findPackage(domainId, input.name());
            if (existing == null) throw packageNotFound(input.name());
            if (!input.expectedDigest().equals(existing.digest())) {
                throw revisionConflict("Package digest has changed: " + input.name());
            }
            var members = packages.findMembersByPackage(domainId, input.name());
            requireEditAll(subject, members);

            String productId = packageProductId(input.name());
            if (!installations.findByProduct(domainId, PRODUCT_KIND, productId).isEmpty()) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_ALREADY_MANAGED",
                        "Domain component package is already managed by the market: " + input.name());
            }
            if (!installations.findByMarketId(domainId, artifact.id()).isEmpty()) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_ALREADY_INSTALLED",
                        "Market package is already installed in this domain: " + artifact.id());
            }

            var productRecords = new ArrayList<Product>(members.size() + 1);
            productRecords.add(new Product(PRODUCT_KIND, productId, existing.version(), "installed", existing.name()));
            for (var member : members) {
                productRecords.add(new Product("COMPONENT", member.componentId(), existing.version(), "installed",
                        member.declarationId()));
            }
            var facts = new Facts(artifact.id(), artifact.title(), artifact.version(), artifact.platformRange(),
                    artifact.checksum(), artifact.sourceLevel(), artifact.acquisition(),
                    artifact.inputs() == null ? Map.of() : artifact.inputs(),
                    List.copyOf(productRecords), List.of());
            return installations.create(new Installation(artifact.instanceId(), domainId, facts));
        });
    }

    private PackageSummary persistPackage(
            String domainId,
            String expectedDigest,
            JsonNode release,
            ValidatedRelease validated,
            Map<String, byte[]> validatedFiles,
            AuthorizationPolicies.Selection selection,
            SubjectContext subject,
            List<Grant> createdGrants) {
        requireAllowed(authorization.decide(subject, ObjectSave.request(AuthorizationTypes.Kind.COMPONENT)));
        var existing = packages.findPackage(domainId, validated.name());
        var existingMembers = existing == null
                ? List.<DomainComponentPackageStore.MemberRecord>of()
                : packages.findMembersByPackage(domainId, validated.name());

        if (existing != null) {
            requireEditAll(subject, existingMembers);
        }
        if (existing == null) {
            if (expectedDigest != null) {
                throw revisionConflict("Package does not exist in this domain: " + validated.name());
            }
        } else if (expectedDigest == null || !expectedDigest.equals(existing.digest())) {
            throw revisionConflict("Package digest has changed: " + validated.name());
        }

        validateFirstPublication(subject, selection);

        var existingById = new LinkedHashMap<String, DomainComponentPackageStore.MemberRecord>();
        for (var member : existingMembers) {
            existingById.put(member.componentId(), member);
        }
        var nextIds = new LinkedHashSet<String>();
        for (var member : validated.members()) {
            nextIds.add(member.fullId());
        }

        var added = new ArrayList<DeclaredMember>();
        var retained = new ArrayList<DeclaredMember>();
        for (var member : validated.members()) {
            if (existingById.containsKey(member.fullId())) {
                retained.add(member);
            } else {
                added.add(member);
            }
        }
        var removed = existingMembers.stream()
                .filter(member -> !nextIds.contains(member.componentId()))
                .toList();

        for (var member : added) {
            var key = new Key(domainId, Kind.COMPONENT, member.fullId());
            if (products.sharedIdTaken(key)) {
                throw new Failure(HttpStatus.CONFLICT, "ID_CONFLICT",
                        "Component ID is already taken: " + member.fullId(), null);
            }
        }

        if (!removed.isEmpty()) {
            var removedIds = removed.stream().map(DomainComponentPackageStore.MemberRecord::componentId).toList();
            var usedBy = storage.componentReferences(domainId, removedIds, subject);
            if (usedBy != null) {
                throw new Failure(HttpStatus.CONFLICT, "OBJECT_IN_USE",
                        "Removed package component is still in use: " + String.join(", ", removedIds), usedBy);
            }
        }

        packages.upsertPackage(domainId, validated.name(), validated.version(), validated.digest(),
                writeJson(release));
        packages.replaceFiles(domainId, validated.name(), validatedFiles);

        for (var member : removed) {
            var key = new Key(domainId, Kind.COMPONENT, member.componentId());
            packages.deleteMember(domainId, member.componentId());
            policies.retireObject(componentTarget(domainId, member.componentId()));
            products.delete(key);
            audit(key, subject, AuditLog.OPERATION_DEL);
        }

        for (var member : retained) {
            var prev = existingById.get(member.fullId());
            var key = new Key(domainId, Kind.COMPONENT, member.fullId());
            products.update(key, prev.ownerId(), member.declarationId(), "ACTIVE",
                    memberPointerJson(validated.name(), member.declarationId(), validated.digest()));
            packages.upsertMember(domainId, validated.name(), member.fullId(), member.declarationId(),
                    writeJson(validated.memberFiles().get(member.fullId())));
            audit(key, subject, AuditLog.OPERATION_UPD);
        }

        String actorId = subject.identity().userId();
        boolean trackGrants = createdGrants != null && grants != null
                && !added.isEmpty() && selection != null && selection.kind() != AuthorizationPolicies.Audience.self;
        String grantPolicyId = null;
        Set<AuthorizationTypes.ObjectGrant> beforeGrants = Set.of();
        if (trackGrants) {
            grantPolicyId = selection.kind() == AuthorizationPolicies.Audience.domain
                    ? grants.domainPolicy(domainId).policyId()
                    : selection.policyId();
            beforeGrants = Set.copyOf(grants.policyObjectGrants(domainId, grantPolicyId));
        }
        for (var member : added) {
            var key = new Key(domainId, Kind.COMPONENT, member.fullId());
            products.insert(key, actorId, member.declarationId(), "ACTIVE", 1,
                    memberPointerJson(validated.name(), member.declarationId(), validated.digest()),
                    null, null, false);
            packages.upsertMember(domainId, validated.name(), member.fullId(), member.declarationId(),
                    writeJson(validated.memberFiles().get(member.fullId())));
            if (selection != null && selection.kind() != AuthorizationPolicies.Audience.self) {
                applyFirstPublication(subject, componentTarget(domainId, member.fullId()), actorId, selection);
            }
            audit(key, subject, AuditLog.OPERATION_ADD);
        }
        if (trackGrants) {
            String resolvedPolicy = grantPolicyId;
            Set<AuthorizationTypes.ObjectGrant> before = beforeGrants;
            grants.policyObjectGrants(domainId, resolvedPolicy).stream()
                    .filter(grant -> !before.contains(grant))
                    .forEach(grant -> createdGrants.add(new Grant(
                            resolvedPolicy, grant.target().kind().name(), grant.target().id(), grant.verb().name())));
        }

        var componentIds = validated.members().stream().map(DeclaredMember::fullId).toList();
        return new PackageSummary(validated.name(), validated.version(), validated.digest(), componentIds);
    }

    private void removePackage(String domainId, String name, String expectedDigest, SubjectContext subject) {
        var existing = packages.findPackage(domainId, name);
        if (existing == null) throw packageNotFound(name);

        var members = packages.findMembersByPackage(domainId, name);
        requireEditAll(subject, members);

        if (!expectedDigest.equals(existing.digest())) {
            throw revisionConflict("Package digest has changed: " + name);
        }

        var memberIds = members.stream().map(DomainComponentPackageStore.MemberRecord::componentId).toList();
        var usedBy = storage.componentReferences(domainId, memberIds, subject);
        if (usedBy != null) {
            throw new Failure(HttpStatus.CONFLICT, "OBJECT_IN_USE",
                    "Component package is still in use: " + name, usedBy);
        }

        for (var member : members) {
            var key = new Key(domainId, Kind.COMPONENT, member.componentId());
            packages.deleteMember(domainId, member.componentId());
            policies.retireObject(componentTarget(domainId, member.componentId()));
            products.delete(key);
            audit(key, subject, AuditLog.OPERATION_DEL);
        }
        packages.deletePackage(domainId, name);
    }

    private static boolean matchesGrant(Grant record, AuthorizationTypes.ObjectGrant row) {
        return row.policyId().equals(record.policyId())
                && row.target().kind().name().equals(record.targetKind())
                && row.target().id().equals(record.targetId())
                && row.verb().name().equals(record.verb());
    }

    private static Facts buildFacts(PackageFacts artifact, String name, String version,
            List<DeclaredMember> members, List<Grant> recordedGrants) {
        var productRecords = new ArrayList<Product>(members.size() + 1);
        productRecords.add(new Product(PRODUCT_KIND, packageProductId(name), version, "installed", name));
        for (var member : members) {
            productRecords.add(new Product("COMPONENT", member.fullId(), version, "installed", member.declarationId()));
        }
        return new Facts(artifact.id(), artifact.title(), artifact.version(), artifact.platformRange(),
                artifact.checksum(), artifact.sourceLevel(), artifact.acquisition(),
                artifact.inputs() == null ? Map.of() : artifact.inputs(),
                List.copyOf(productRecords), recordedGrants);
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public ResolveResult resolve(ResolveInput input, SubjectContext subject) {
        if (input == null) throw invalidRequest("Resolve request body is required.");
        requireDomain(input.domainId());
        if (input.componentIds() == null || input.componentIds().isEmpty()
                || input.componentIds().size() > MAX_RESOLVE_BATCH) {
            throw invalidRequest("componentIds must contain between 1 and " + MAX_RESOLVE_BATCH + " entries.");
        }
        var uniqueIds = new LinkedHashSet<String>();
        for (String id : input.componentIds()) {
            if (!ComponentReferences.isDomainPackageComponentId(id)) {
                throw invalidRequest("Expected a domain package component ID: " + id);
            }
            uniqueIds.add(id);
        }

        var members = packages.findMembersByIds(input.domainId(), List.copyOf(uniqueIds));
        var byId = new LinkedHashMap<String, DomainComponentPackageStore.MemberRecord>();
        for (var member : members) {
            byId.put(member.componentId(), member);
        }

        var approvedByPackage = new LinkedHashMap<String, List<DomainComponentPackageStore.MemberRecord>>();
        for (String id : uniqueIds) {
            var member = byId.get(id);
            if (member == null) throw componentUnavailable(id);
            requireAllowed(use(subject, member));
            approvedByPackage.computeIfAbsent(member.packageName(), ignored -> new ArrayList<>()).add(member);
        }

        var packageNames = approvedByPackage.keySet().stream().sorted().toList();
        var loaded = packages.findPackagesByNames(input.domainId(), packageNames);
        var byName = new LinkedHashMap<String, DomainComponentPackageStore.PackageRecord>();
        for (var pkg : loaded) {
            byName.put(pkg.name(), pkg);
        }

        var resolved = new ArrayList<ResolvedPackage>(packageNames.size());
        for (String name : packageNames) {
            var pkg = byName.get(name);
            if (pkg == null) throw packageNotFound(name);
            var approvedMembers = approvedByPackage.get(name);
            var requestedDeclarations = new LinkedHashSet<String>();
            var allowedPaths = new LinkedHashSet<String>();
            for (var member : approvedMembers) {
                requestedDeclarations.add(member.declarationId());
                allowedPaths.addAll(member.files());
            }

            var filteredComponents = new ArrayList<JsonNode>();
            var requiredModules = new LinkedHashSet<String>();
            for (var component : pkg.release().path("components")) {
                String localId = component.path("componentId").asText("");
                if (requestedDeclarations.contains(localId)) {
                    filteredComponents.add(component);
                    requiredModules.add(component.path("module").asText(""));
                }
            }
            if (filteredComponents.size() != requestedDeclarations.size()) {
                throw componentUnavailable(name);
            }

            var filteredEntries = new LinkedHashMap<String, String>();
            for (var entry : pkg.release().path("entries").properties()) {
                String specifier = entry.getKey();
                String entryPath = entry.getValue().asText("");
                if (requiredModules.contains(specifier) || allowedPaths.contains(entryPath)) {
                    filteredEntries.put(specifier, entryPath);
                }
            }

            List<String> filteredStyles = null;
            var stylesNode = pkg.release().get("styles");
            if (stylesNode != null && stylesNode.isArray()) {
                var kept = new ArrayList<String>();
                for (var style : stylesNode) {
                    String stylePath = style.asText("");
                    if (allowedPaths.contains(stylePath)) {
                        kept.add(stylePath);
                    }
                }
                if (!kept.isEmpty()) {
                    filteredStyles = List.copyOf(kept);
                }
            }

            resolved.add(new ResolvedPackage(
                    pkg.name(),
                    pkg.version(),
                    pkg.digest(),
                    filteredEntries,
                    filteredStyles,
                    filteredComponents));
        }

        return new ResolveResult(resolved);
    }

    @Transactional(readOnly = true)
    public AssetBytes asset(AssetInput input, SubjectContext subject) {
        if (input == null) throw invalidRequest("Asset request body is required.");
        requireDomain(input.domainId());
        if (!ComponentReferences.isDomainPackageComponentId(input.componentId())) {
            throw invalidRequest("Expected a domain package component ID.");
        }
        if (!isValidDigest(input.digest())) {
            throw invalidRequest("Expected a 64-character lowercase SHA-256 digest.");
        }
        if (!isValidRelativePath(input.path())) {
            throw invalidRequest("Expected a valid package-relative asset path.");
        }

        var member = packages.findMember(input.domainId(), input.componentId());
        if (member == null) throw componentUnavailable(input.componentId());

        requireAllowed(use(subject, member));

        var pkg = packages.findPackage(input.domainId(), member.packageName());
        if (pkg == null) throw componentUnavailable(input.componentId());
        if (!input.digest().equals(pkg.digest())) {
            throw revisionConflict("Component package digest is outdated.");
        }
        if (!member.files().contains(input.path())) {
            throw componentUnavailable(input.path());
        }

        byte[] content = packages.findFileBytes(input.domainId(), member.packageName(), input.path());
        if (content == null) throw componentUnavailable(input.path());
        return new AssetBytes(content, mediaTypeFor(input.path()));
    }

    private Map<String, byte[]> validateUploadedFiles(Map<String, byte[]> files) {
        if (files == null || files.isEmpty()) {
            throw packageInvalid("At least one package file is required.");
        }
        var validated = new LinkedHashMap<String, byte[]>();
        for (var entry : files.entrySet()) {
            String path = entry.getKey();
            byte[] bytes = entry.getValue();
            if (!isValidRelativePath(path) || bytes == null) {
                throw packageInvalid("Invalid package file path: " + path);
            }
            if (validated.put(path, bytes) != null) {
                throw packageInvalid("Duplicate package file: " + path);
            }
        }
        for (String filePath : validated.keySet()) {
            int slash = filePath.lastIndexOf('/');
            while (slash > 0) {
                String parent = filePath.substring(0, slash);
                if (validated.containsKey(parent)) {
                    throw packageInvalid("Package path is both a file and a directory: " + parent);
                }
                slash = parent.lastIndexOf('/');
            }
        }
        return validated;
    }

    private ValidatedRelease validateRelease(
            JsonNode release,
            Map<String, List<String>> memberFiles,
            Map<String, byte[]> uploadedFiles) {
        if (release == null || !release.isObject()) {
            throw packageInvalid("Release metadata object is required.");
        }
        String name = textField(release, "name");
        if (!ComponentReferences.isValidPackageName(name)) {
            throw packageInvalid("Invalid component package name: " + name);
        }
        String version = textField(release, "version");
        if (blank(version)) {
            throw packageInvalid("Release version is required.");
        }
        String digest = textField(release, "digest");
        if (!isValidDigest(digest)) {
            throw packageInvalid("Release digest must be a 64-character lowercase SHA-256 hex string.");
        }
        validateAuthor(release.get("author"));

        var entriesNode = release.get("entries");
        if (entriesNode == null || !entriesNode.isObject() || entriesNode.isEmpty()) {
            throw packageInvalid("Release entries must declare at least one module entry.");
        }
        var entries = new LinkedHashMap<String, String>();
        for (var entry : entriesNode.properties()) {
            String specifier = entry.getKey();
            if (!isValidEntrySpecifier(name, specifier)) {
                throw packageInvalid("Expected module '" + name + "' or a subpath of it: " + specifier);
            }
            if (!entry.getValue().isTextual()) {
                throw packageInvalid("Entry path must be a string: " + specifier);
            }
            String entryPath = entry.getValue().asText();
            if (!isValidRelativePath(entryPath) || !uploadedFiles.containsKey(entryPath)) {
                throw packageInvalid("Entry file is missing from uploaded package files: " + entryPath);
            }
            entries.put(specifier, entryPath);
        }

        List<String> styles = null;
        var stylesNode = release.get("styles");
        if (stylesNode != null && !stylesNode.isNull()) {
            if (!stylesNode.isArray()) {
                throw packageInvalid("Release styles must be an array of relative paths.");
            }
            var parsedStyles = new ArrayList<String>();
            for (var styleNode : stylesNode) {
                if (!styleNode.isTextual()) {
                    throw packageInvalid("Release style path must be a string.");
                }
                String stylePath = styleNode.asText();
                if (!isValidRelativePath(stylePath) || !uploadedFiles.containsKey(stylePath)) {
                    throw packageInvalid("Stylesheet file is missing from uploaded package files: " + stylePath);
                }
                parsedStyles.add(stylePath);
            }
            styles = List.copyOf(parsedStyles);
        }

        var componentsNode = release.get("components");
        if (componentsNode == null || !componentsNode.isArray() || componentsNode.isEmpty()) {
            throw packageInvalid("Release components must declare at least one component.");
        }
        var members = new ArrayList<DeclaredMember>();
        var seenLocalIds = new LinkedHashSet<String>();
        for (var component : componentsNode) {
            if (component == null || !component.isObject()) {
                throw packageInvalid("Each component declaration must be a JSON object.");
            }
            String declarationId = textField(component, "componentId");
            if (blank(declarationId) || !declarationId.startsWith(name + ":")
                    || !ComponentReferences.isValidLocalComponentId(declarationId)) {
                throw packageInvalid("Expected component ID prefixed with '" + name + ":': " + declarationId);
            }
            if (!seenLocalIds.add(declarationId)) {
                throw packageInvalid("Duplicate component declaration: " + declarationId);
            }
            String module = textField(component, "module");
            if (blank(module) || !entries.containsKey(module)) {
                throw packageInvalid("Component '" + declarationId + "' references unknown module entry: " + module);
            }
            String exportName = textField(component, "exportName");
            if (blank(exportName)) {
                throw packageInvalid("Component '" + declarationId + "' requires exportName.");
            }
            String meaning = textField(component, "meaning");
            if (blank(meaning)) {
                throw packageInvalid("Component '" + declarationId + "' requires meaning.");
            }
            String fullId;
            try {
                fullId = ComponentReferences.domainPackageComponentId(name, declarationId);
            } catch (IllegalArgumentException e) {
                throw packageInvalid(e.getMessage());
            }
            members.add(new DeclaredMember(fullId, declarationId, component));
        }

        if (memberFiles == null || memberFiles.isEmpty()) {
            throw packageInvalid("memberFiles mapping is required for all declared components.");
        }
        var expectedFullIds = new LinkedHashSet<String>();
        for (var member : members) expectedFullIds.add(member.fullId());
        if (!memberFiles.keySet().equals(expectedFullIds)) {
            throw packageInvalid("memberFiles keys must match the exact set of full domain package component IDs.");
        }
        var normalizedMemberFiles = new LinkedHashMap<String, List<String>>();
        for (var entry : memberFiles.entrySet()) {
            String memberId = entry.getKey();
            var ref = ComponentReferences.parse(memberId);
            if (ref == null || ref.source() != ComponentReferences.Source.DOMAIN_PACKAGE
                    || !name.equals(ref.packageName())) {
                throw packageInvalid("Invalid memberFiles key for package '" + name + "': " + memberId);
            }
            var paths = entry.getValue();
            if (paths == null) {
                throw packageInvalid("memberFiles list is required for component: " + memberId);
            }
            var deduped = new LinkedHashSet<String>();
            for (String path : paths) {
                if (!isValidRelativePath(path) || !uploadedFiles.containsKey(path)) {
                    throw packageInvalid("Member file dependency is missing from package files: " + path);
                }
                deduped.add(path);
            }
            normalizedMemberFiles.put(memberId, List.copyOf(deduped));
        }

        return new ValidatedRelease(name, version, digest, entries, styles, members, normalizedMemberFiles);
    }

    private static void validateAuthor(JsonNode author) {
        if (author == null || author.isNull()) {
            throw packageInvalid("Release author is required.");
        }
        if (author.isTextual()) {
            if (blank(author.asText())) throw packageInvalid("Release author cannot be blank.");
            return;
        }
        if (!author.isObject()) {
            throw packageInvalid("Release author must be a string or author object.");
        }
        if (blank(textField(author, "name"))) {
            throw packageInvalid("Release author name is required.");
        }
        for (var field : author.properties()) {
            String key = field.getKey();
            if (!Set.of("name", "email", "url").contains(key)) {
                throw packageInvalid("Unexpected author field: " + key);
            }
            if (!field.getValue().isTextual() || blank(field.getValue().asText())) {
                throw packageInvalid("Author field '" + key + "' must be a non-blank string.");
            }
        }
    }

    private static boolean isValidEntrySpecifier(String name, String specifier) {
        if (specifier == null || specifier.isEmpty()) return false;
        if (specifier.equals(name)) return true;
        if (!specifier.startsWith(name + "/")) return false;
        String subpath = specifier.substring(name.length() + 1);
        return isValidRelativePath(subpath) && ENTRY_SUBPATH.matcher(subpath).matches();
    }

    private AuthorizationPolicies.Selection parsePublicationAccess(PublicationAccess access) {
        if (access == null) return AuthorizationPolicies.Selection.SELF;
        if (access.kind() == null) throw invalidRequest("publicationAccess.kind is required.");
        return switch (access.kind()) {
            case "self" -> {
                if (access.policyId() != null) throw invalidRequest("policyId is not allowed for self publicationAccess.");
                yield AuthorizationPolicies.Selection.SELF;
            }
            case "domain" -> {
                if (access.policyId() != null) throw invalidRequest("policyId is not allowed for domain publicationAccess.");
                yield new AuthorizationPolicies.Selection(AuthorizationPolicies.Audience.domain, null);
            }
            case "policy" -> {
                if (blank(access.policyId())) throw invalidRequest("policyId is required for policy publicationAccess.");
                yield new AuthorizationPolicies.Selection(AuthorizationPolicies.Audience.policy, access.policyId().trim());
            }
            default -> throw invalidRequest("Unsupported publicationAccess.kind: " + access.kind());
        };
    }

    private void validateFirstPublication(SubjectContext subject, AuthorizationPolicies.Selection selection) {
        try {
            policies.validateFirstPublication(subject, selection);
        } catch (ResponseStatusException e) {
            throw translatePolicyError(e);
        }
    }

    private void applyFirstPublication(SubjectContext subject, AuthorizationTypes.ObjectTarget target,
            String ownerId, AuthorizationPolicies.Selection selection) {
        try {
            policies.firstPublication(subject, target,
                    new AuthorizationTypes.OwnerFacts(ownerId, AuthorizationTypes.DefinitionState.DRAFT),
                    selection);
        } catch (ResponseStatusException e) {
            throw translatePolicyError(e);
        }
    }

    private static Failure translatePolicyError(ResponseStatusException e) {
        int status = e.getStatusCode().value();
        String message = e.getReason() != null ? e.getReason() : e.getMessage();
        if (status == HttpStatus.FORBIDDEN.value()) {
            return new Failure(HttpStatus.FORBIDDEN, "MANAGEMENT_FORBIDDEN", message, null);
        }
        return new Failure(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message, null);
    }

    private void requireEditAll(SubjectContext subject, List<DomainComponentPackageStore.MemberRecord> members) {
        for (var member : members) {
            requireAllowed(edit(subject, member));
        }
    }

    private AuthorizationService.Decision edit(SubjectContext subject, DomainComponentPackageStore.MemberRecord member) {
        return authorization.decide(subject, new AuthorizationService.ObjectAccess(
                componentTarget(member.domainId(), member.componentId()),
                AuthorizationTypes.Verb.EDIT,
                new AuthorizationTypes.OwnerFacts(member.ownerId(), AuthorizationTypes.DefinitionState.PUBLISHED)));
    }

    private AuthorizationService.Decision use(SubjectContext subject, DomainComponentPackageStore.MemberRecord member) {
        return authorization.decide(subject, new AuthorizationService.ObjectAccess(
                componentTarget(member.domainId(), member.componentId()),
                AuthorizationTypes.Verb.USE,
                new AuthorizationTypes.OwnerFacts(member.ownerId(), AuthorizationTypes.DefinitionState.PUBLISHED)));
    }

    private static void requireAllowed(AuthorizationService.Decision decision) {
        if (!decision.allowed()) {
            String code = blank(decision.code()) ? "FORBIDDEN" : decision.code();
            String message = blank(decision.reason()) ? "Forbidden" : decision.reason();
            throw new Failure(HttpStatus.FORBIDDEN, code, message, null);
        }
    }

    private static AuthorizationTypes.ObjectTarget componentTarget(String domainId, String componentId) {
        return new AuthorizationTypes.ObjectTarget(domainId, AuthorizationTypes.Kind.COMPONENT, componentId);
    }

    private String memberPointerJson(String packageName, String declarationId, String digest) {
        var pointer = new LinkedHashMap<String, Object>();
        pointer.put("delivery", "domain-package");
        pointer.put("packageName", packageName);
        pointer.put("declarationId", declarationId);
        pointer.put("digest", digest);
        return writeJson(pointer);
    }

    private String writeJson(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Failed to serialize domain component package payload", e);
        }
    }

    private void audit(Key key, SubjectContext subject, String operation) {
        var event = new AuditLog();
        event.setId(UUID.randomUUID().toString());
        event.setBussiness(key.kind().name());
        event.setByAi(false);
        event.setUserId(subject == null ? "workbench" : subject.identity().userId());
        event.setOperation(operation);
        event.setDescription(key.id());
        event.setOperateTime(System.currentTimeMillis());
        audit.save(event, key.domainId());
    }

    static boolean isValidRelativePath(String path) {
        return SkillPackageValidator.isValidRelativePath(path);
    }

    static boolean isValidDigest(String digest) {
        return digest != null && DIGEST.matcher(digest).matches();
    }

    static MediaType mediaTypeFor(String path) {
        String lower = path.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".js") || lower.endsWith(".mjs")) return MediaType.parseMediaType("text/javascript;charset=UTF-8");
        if (lower.endsWith(".css")) return MediaType.parseMediaType("text/css;charset=UTF-8");
        if (lower.endsWith(".json") || lower.endsWith(".map")) return MediaType.APPLICATION_JSON;
        if (lower.endsWith(".svg")) return MediaType.parseMediaType("image/svg+xml");
        if (lower.endsWith(".png")) return MediaType.IMAGE_PNG;
        if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return MediaType.IMAGE_JPEG;
        if (lower.endsWith(".webp")) return MediaType.parseMediaType("image/webp");
        if (lower.endsWith(".gif")) return MediaType.IMAGE_GIF;
        if (lower.endsWith(".woff2")) return MediaType.parseMediaType("font/woff2");
        if (lower.endsWith(".woff")) return MediaType.parseMediaType("font/woff");
        if (lower.endsWith(".ttf")) return MediaType.parseMediaType("font/ttf");
        if (lower.endsWith(".otf")) return MediaType.parseMediaType("font/otf");
        if (lower.endsWith(".wasm")) return MediaType.parseMediaType("application/wasm");
        return MediaType.APPLICATION_OCTET_STREAM;
    }

    private static void requireDomain(String domainId) {
        if (blank(domainId) || domainId.length() > 64) {
            throw invalidRequest("A valid domainId is required.");
        }
    }

    private static void requirePackageName(String name) {
        if (!ComponentReferences.isValidPackageName(name)) {
            throw invalidRequest("A valid component package name is required.");
        }
    }

    private static String textField(JsonNode node, String field) {
        JsonNode value = node.get(field);
        return value != null && value.isTextual() ? value.asText() : null;
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }

    static Failure invalidRequest(String message) {
        return new Failure(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message, null);
    }

    static Failure packageInvalid(String message) {
        return new Failure(HttpStatus.BAD_REQUEST, "COMPONENT_PACKAGE_INVALID", message, null);
    }

    static Failure packageNotFound(String name) {
        return new Failure(HttpStatus.NOT_FOUND, "COMPONENT_PACKAGE_NOT_FOUND",
                "Component package is not installed: " + name, null);
    }

    static Failure componentUnavailable(String id) {
        return new Failure(HttpStatus.NOT_FOUND, "COMPONENT_UNAVAILABLE",
                "Component is unavailable in this domain: " + id, null);
    }

    static Failure revisionConflict(String message) {
        return new Failure(HttpStatus.CONFLICT, "REVISION_CONFLICT", message, null);
    }

    static final class Failure extends RuntimeException {
        final HttpStatus status;
        final String code;
        final UsedBy usedBy;

        Failure(HttpStatus status, String code, String message, UsedBy usedBy) {
            super(message);
            this.status = status;
            this.code = code;
            this.usedBy = usedBy;
        }

        Map<String, Object> body() {
            return usedBy == null ? Map.of("code", code, "message", getMessage())
                    : Map.of("code", code, "message", getMessage(), "usedBy", usedBy);
        }
    }
}
