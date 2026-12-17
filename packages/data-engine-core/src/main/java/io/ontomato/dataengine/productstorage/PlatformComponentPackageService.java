package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Facts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.PackageFacts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Product;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.UsedBy;
import io.ontomato.dataengine.service.ComponentReferences;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Single authoritative owner of deployment-wide shared component package registrations and their
 * unified default authorization lifecycle (first registration grants {@code COMPONENT/USE} to every
 * domain's {@code domain_member_default}; member removal or package uninstallation retires grants
 * across all domains).
 */
@Service
public class PlatformComponentPackageService {
    public static final String PRODUCT_KIND = "PLATFORM_COMPONENT_PACKAGE";
    private static final Pattern DIGEST = Pattern.compile("^[0-9a-f]{64}$");

    public record GetInput(String name) {}
    public record GetResult(@JsonInclude(JsonInclude.Include.ALWAYS) JsonNode release) {}
    public record ListResult(List<JsonNode> releases) {}
    public record SaveInput(String expectedDigest, JsonNode release) {}
    public record DeleteInput(String name, String expectedDigest) {}
    public record MarketSaveInput(String expectedDigest, JsonNode release, PackageFacts artifact) {}
    public record MarketSaveResult(JsonNode release, Installation installation) {}
    public record MarketDeleteInput(UUID instanceId, String name, String expectedDigest) {}
    public record MarketAdoptInput(String name, String expectedDigest, PackageFacts artifact) {}

    private record ValidatedRelease(String name, String version, String digest, List<String> memberIds) {}

    private final PlatformComponentPackageStore packages;
    private final GovernedProductStorageService storage;
    private final AuthorizationPolicies policies;
    private final ApplicationEntryPolicies entryPolicies;
    private final MarketInstallationStore installations;
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final ObjectMapper json;

    public PlatformComponentPackageService(
            PlatformComponentPackageStore packages,
            GovernedProductStorageService storage,
            AuthorizationPolicies policies,
            ApplicationEntryPolicies entryPolicies,
            MarketInstallationStore installations,
            JdbcTemplate jdbc,
            TransactionTemplate transactions,
            ObjectMapper json) {
        this.packages = packages;
        this.storage = storage;
        this.policies = policies;
        this.entryPolicies = entryPolicies;
        this.installations = installations;
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.json = json;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public ListResult list() {
        var releases = packages.listPackages().stream()
                .map(PlatformComponentPackageStore.PackageRecord::release)
                .toList();
        return new ListResult(releases);
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public GetResult get(GetInput input) {
        if (input == null) throw invalidRequest("Package name is required.");
        requirePackageName(input.name());
        var existing = packages.findPackage(input.name());
        return new GetResult(existing == null ? null : existing.release());
    }

    public GetResult save(SaveInput input) {
        if (input == null) throw invalidRequest("Package save request body is required.");
        if (input.expectedDigest() != null && !isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }
        var validated = validateRelease(input.release());

        return transactions.execute(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + ApplicationEntryPolicies.PLATFORM_COMPONENT_LOCK_KEY + ")");
            persistPackage(validated, input.expectedDigest(), input.release());
            installations.deleteByProduct(null, PRODUCT_KIND, validated.name());
            return new GetResult(input.release());
        });
    }

    public MarketSaveResult marketSave(MarketSaveInput input) {
        if (input == null || input.artifact() == null) {
            throw invalidRequest("Market package save request and artifact facts are required.");
        }
        if (input.expectedDigest() != null && !isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }
        var validated = validateRelease(input.release());
        var artifact = input.artifact();

        return transactions.execute(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + ApplicationEntryPolicies.PLATFORM_COMPONENT_LOCK_KEY + ")");

            var slotOwners = installations.findByProduct(null, PRODUCT_KIND, validated.name());
            Installation prior = null;
            if (!slotOwners.isEmpty()) {
                var owner = slotOwners.getFirst();
                if (!owner.facts().id().equals(artifact.id())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT",
                            "Platform component package '" + validated.name() + "' is already managed by " + owner.facts().id());
                }
                if (!owner.instanceId().equals(artifact.instanceId())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                            "Platform component package installation changed");
                }
                prior = owner;
            }
            for (var existingById : installations.findByMarketId(null, artifact.id())) {
                if (prior == null || !existingById.instanceId().equals(prior.instanceId())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT",
                            "Market package " + artifact.id() + " is already installed in deployment scope.");
                }
            }

            persistPackage(validated, input.expectedDigest(), input.release());
            var facts = buildFacts(artifact, validated.name(), validated.version(), validated.memberIds());
            var record = new Installation(artifact.instanceId(), null, facts);
            var saved = prior == null ? installations.create(record) : installations.update(record);
            return new MarketSaveResult(input.release(), saved);
        });
    }

    public void delete(DeleteInput input) {
        if (input == null) throw invalidRequest("Delete request body is required.");
        requirePackageName(input.name());
        if (!isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }

        transactions.executeWithoutResult(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + ApplicationEntryPolicies.PLATFORM_COMPONENT_LOCK_KEY + ")");
            removePackage(input.name(), input.expectedDigest());
            installations.deleteByProduct(null, PRODUCT_KIND, input.name());
        });
    }

    public void marketDelete(MarketDeleteInput input) {
        if (input == null || input.instanceId() == null) {
            throw invalidRequest("Market delete request and instanceId are required.");
        }
        requirePackageName(input.name());
        if (!isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }

        transactions.executeWithoutResult(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + ApplicationEntryPolicies.PLATFORM_COMPONENT_LOCK_KEY + ")");
            var prior = installations.get(null, input.instanceId());
            boolean ownsPackage = prior.facts().products().stream().anyMatch(product ->
                    PRODUCT_KIND.equals(product.kind()) && input.name().equals(product.id())
                            && "installed".equals(product.ownership()));
            if (!ownsPackage) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                        "Installation does not own platform component package: " + input.name());
            }
            removePackage(input.name(), input.expectedDigest());
            installations.delete(null, input.instanceId());
        });
    }

    public Installation marketAdopt(MarketAdoptInput input) {
        if (input == null || input.artifact() == null) {
            throw invalidRequest("Market adopt request and artifact facts are required.");
        }
        requirePackageName(input.name());
        if (!isValidDigest(input.expectedDigest())) {
            throw invalidRequest("Expected digest must be a 64-character lowercase SHA-256 hex string.");
        }
        var artifact = input.artifact();

        return transactions.execute(tx -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + ApplicationEntryPolicies.PLATFORM_COMPONENT_LOCK_KEY + ")");
            var existing = packages.findPackage(input.name());
            if (existing == null) throw packageNotFound(input.name());
            if (!input.expectedDigest().equals(existing.digest())) {
                throw revisionConflict("Platform component package digest has changed: " + input.name());
            }
            if (!installations.findByProduct(null, PRODUCT_KIND, input.name()).isEmpty()) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_ALREADY_MANAGED",
                        "Platform component package is already managed by the market: " + input.name());
            }
            if (!installations.findByMarketId(null, artifact.id()).isEmpty()) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_ALREADY_INSTALLED",
                        "Market package is already installed in deployment scope: " + artifact.id());
            }
            var memberIds = packages.findMemberIdsByPackage(input.name());
            var facts = buildFacts(artifact, existing.name(), existing.version(), memberIds);
            return installations.create(new Installation(artifact.instanceId(), null, facts));
        });
    }

    private void persistPackage(ValidatedRelease validated, String expectedDigest, JsonNode release) {
        var existing = packages.findPackage(validated.name());
        if (existing == null) {
            if (expectedDigest != null) {
                throw revisionConflict("Platform component package does not exist: " + validated.name());
            }
        } else if (expectedDigest == null || !expectedDigest.equals(existing.digest())) {
            throw revisionConflict("Platform component package digest has changed: " + validated.name());
        }

        var existingMembers = existing == null
                ? new LinkedHashSet<String>()
                : new LinkedHashSet<>(packages.findMemberIdsByPackage(validated.name()));
        var nextMembers = new LinkedHashSet<>(validated.memberIds());

        var added = new ArrayList<String>();
        for (String memberId : nextMembers) {
            if (!existingMembers.contains(memberId)) {
                added.add(memberId);
            }
        }
        var removed = new ArrayList<String>();
        for (String memberId : existingMembers) {
            if (!nextMembers.contains(memberId)) {
                removed.add(memberId);
            }
        }

        if (!removed.isEmpty()) {
            var usedBy = storage.platformComponentReferences(removed);
            if (usedBy != null) {
                throw new Failure(HttpStatus.CONFLICT, "OBJECT_IN_USE",
                        "Removed platform package component is still in use: " + String.join(", ", removed), usedBy);
            }
        }

        packages.upsertPackage(validated.name(), validated.version(), validated.digest(), writeJson(release));

        var domains = (!removed.isEmpty() || !added.isEmpty()) ? entryPolicies.lockAllDomains() : List.<String>of();
        for (String removedId : removed) {
            packages.deleteMember(removedId);
            policies.retireObjectAllDomains(Kind.COMPONENT, removedId);
        }
        for (String addedId : added) {
            packages.insertMember(validated.name(), addedId);
        }
        if (!added.isEmpty()) {
            entryPolicies.grantDefaultPlatformComponentsToDomains(domains, added);
        }
    }

    private void removePackage(String name, String expectedDigest) {
        var existing = packages.findPackage(name);
        if (existing == null) throw packageNotFound(name);
        if (!expectedDigest.equals(existing.digest())) {
            throw revisionConflict("Platform component package digest has changed: " + name);
        }

        var memberIds = packages.findMemberIdsByPackage(name);
        if (!memberIds.isEmpty()) {
            var usedBy = storage.platformComponentReferences(memberIds);
            if (usedBy != null) {
                throw new Failure(HttpStatus.CONFLICT, "OBJECT_IN_USE",
                        "Platform component package is still in use: " + name, usedBy);
            }
        }

        if (!memberIds.isEmpty()) {
            entryPolicies.lockAllDomains();
        }
        for (String memberId : memberIds) {
            policies.retireObjectAllDomains(Kind.COMPONENT, memberId);
        }
        packages.deletePackage(name);
    }

    private static Facts buildFacts(PackageFacts artifact, String name, String version, List<String> memberIds) {
        var products = new ArrayList<Product>(memberIds.size() + 1);
        products.add(new Product(PRODUCT_KIND, name, version, "installed", name));
        for (String memberId : memberIds) {
            products.add(new Product("COMPONENT", memberId, version, "installed", memberId));
        }
        return new Facts(artifact.id(), artifact.title(), artifact.version(), artifact.platformRange(),
                artifact.checksum(), artifact.sourceLevel(), artifact.acquisition(),
                artifact.inputs() == null ? Map.of() : artifact.inputs(),
                List.copyOf(products), List.of());
    }

    private ValidatedRelease validateRelease(JsonNode release) {
        if (release == null || !release.isObject()) {
            throw packageInvalid("Release metadata must be a JSON object.");
        }
        String name = requiredText(release, "name");
        requirePackageName(name);
        if (ComponentReferences.SDK_PACKAGE.equals(name)) {
            throw packageInvalid("Platform component package cannot use reserved SDK package name: " + name);
        }
        String version = requiredText(release, "version");
        String digest = requiredText(release, "digest");
        if (!isValidDigest(digest)) {
            throw packageInvalid("Release digest must be a 64-character lowercase SHA-256 hex string.");
        }

        JsonNode componentsNode = release.get("components");
        if (componentsNode == null || !componentsNode.isArray() || componentsNode.isEmpty()) {
            throw packageInvalid("Release must declare at least one component.");
        }

        var memberIds = new LinkedHashSet<String>();
        for (JsonNode component : componentsNode) {
            if (!component.isObject()) {
                throw packageInvalid("Each component declaration must be a JSON object.");
            }
            String componentId = requiredText(component, "componentId");
            var parsed = ComponentReferences.parse(componentId);
            if (parsed == null
                    || parsed.source() != ComponentReferences.Source.PLATFORM_PACKAGE
                    || !name.equals(parsed.packageName())) {
                throw packageInvalid("Component ID '" + componentId + "' must be a platform package member of '" + name + "'.");
            }
            if (!memberIds.add(componentId)) {
                throw packageInvalid("Duplicate component ID in release: " + componentId);
            }
        }
        return new ValidatedRelease(name, version, digest, List.copyOf(memberIds));
    }

    private String writeJson(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Failed to serialize platform component package JSON", e);
        }
    }

    private static String requiredText(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || !value.isTextual() || value.asText().isBlank()) {
            throw packageInvalid("Missing required release field: " + field);
        }
        return value.asText();
    }

    private static void requirePackageName(String name) {
        if (!ComponentReferences.isValidPackageName(name)) {
            throw invalidRequest("Invalid component package name: " + name);
        }
    }

    private static boolean isValidDigest(String digest) {
        return digest != null && DIGEST.matcher(digest).matches();
    }

    static Failure invalidRequest(String message) {
        return new Failure(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message, null);
    }

    static Failure packageInvalid(String message) {
        return new Failure(HttpStatus.BAD_REQUEST, "COMPONENT_PACKAGE_INVALID", message, null);
    }

    static Failure packageNotFound(String name) {
        return new Failure(HttpStatus.NOT_FOUND, "COMPONENT_PACKAGE_NOT_FOUND",
                "Component package '" + name + "' is not installed.", null);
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
            return usedBy == null
                    ? Map.of("code", code, "message", getMessage())
                    : Map.of("code", code, "message", getMessage(), "usedBy", usedBy);
        }
    }
}
