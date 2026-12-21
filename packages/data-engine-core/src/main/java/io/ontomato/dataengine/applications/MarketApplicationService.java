package io.ontomato.dataengine.applications;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Grant;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Product;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryContentCandidates;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryContentFact;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryOpeningResult;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Selection;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.transaction.support.TransactionTemplate;

@Service
class MarketApplicationService {
    record Definition(String sourceId, UpsertInput product) {}
    record DependencyReference(String kind, String id) {}
    record ExportDependencies(List<DependencyReference> references, Boolean draft) {}
    record PackageFacts(UUID instanceId, String id, String title, String version, String platformRange, String checksum,
                        String sourceLevel, String acquisition, Map<String, JsonNode> inputs) {}
    record Publication(PackageFacts artifact, String previousVersion, ApplicationController.PanelRegistration registration,
                       ApplicationPanelReferences.References references, List<Definition> definitions, Selection publicationAccess) {}
    record Prepared(String previousVersion, ApplicationController.PanelRegistration registration) {}
    record Relocation(String previousVersion, ApplicationController.RelocateSourceRequest source) {}
    record Use(String productId, UsedBy references) {}

    private static final String APPLICATION = AuthorizationTypes.Kind.APPLICATION.name();
    private static final Set<String> EXPORT_DEPENDENCY_KINDS = Set.of(
            "PANEL", "PROJECTION", "COMPONENT", "COMPONENT_PACKAGE", "SKILL");
    private static final Set<String> COMPONENT_PACKAGE_PRODUCT_KINDS = Set.of(
            "PLATFORM_COMPONENT_PACKAGE", "DOMAIN_COMPONENT_PACKAGE", "COMPONENT_PACKAGE");

    private final TransactionTemplate transactions;
    private final ApplicationCatalog catalog;
    private final MarketInstallationStore installations;
    private final GovernedProductStorageService products;
    private final GovernedEntryDependencies dependencies;
    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final JdbcAuthorizationStore grants;
    private final SaTokenIdentityService identity;

    MarketApplicationService(TransactionTemplate transactions, ApplicationCatalog catalog, MarketInstallationStore installations,
            GovernedProductStorageService products, GovernedEntryDependencies dependencies, AuthorizationService authorization,
            AuthorizationPolicies policies, JdbcAuthorizationStore grants, SaTokenIdentityService identity) {
        this.transactions = transactions;
        this.catalog = catalog;
        this.installations = installations;
        this.products = products;
        this.dependencies = dependencies;
        this.authorization = authorization;
        this.policies = policies;
        this.grants = grants;
        this.identity = identity;
    }

    ApplicationRelocation.Plan relocate(String appId, Relocation request, User user) {
        var source = request.source();
        if (request.previousVersion() == null) return catalog.relocatePanelSource(appId, source, user);
        var prior = managedInDomain(user, appId);
        requireVersion(prior, request.previousVersion());
        var app = catalog.require(appId);
        catalog.requireDomainMaintainer(app, user, prior.instanceId());
        var entries = app.getList("panelUses", ApplicationPanelUse.class);
        var existing = new ApplicationRelocation.Existing(entries, ids(prior, Kind.PANEL), ids(prior, Kind.PROJECTION));
        return ApplicationRelocation.relocate(appId, source.entry().path(), source.panelUses(), source.framePanelId(),
                source.delivery(), source.ownedPanelIds(), source.ownedProjectionIds(), existing);
    }

    JSONObject prepare(String appId, Prepared request, User user) {
        var prior = prior(user, appId, request.previousVersion());
        return catalog.prepareMarketPanelSource(appId, request.registration(), user, prior == null,
                prior == null ? null : prior.instanceId());
    }

    Installation publish(String appId, Publication request, User user) {
        return transactions.execute(tx -> {
            catalog.lockCatalog();
            var prior = prior(user, appId, request.previousVersion());
            var artifact = request.artifact();
            if (prior != null && (!prior.facts().id().equals(artifact.id()) || !prior.instanceId().equals(artifact.instanceId()))) {
                throw mismatch();
            }
            var domain = user.getDomainId();
            var subject = subject(user);
            var writing = prior == null ? null : prior.instanceId();
            var definitions = new LinkedHashMap<String, String>();
            var batch = new ArrayList<UpsertInput>();
            for (var definition : request.definitions()) {
                var input = definition.product();
                var expectedPrefix = switch (input.kind()) {
                    case PANEL -> appId + "-panel-";
                    case PROJECTION -> appId + "-projection-";
                    default -> throw ApplicationCatalog.bad("An application may publish only its panels and projections");
                };
                if (!input.id().startsWith(expectedPrefix) || definitions.put(input.id(), definition.sourceId()) != null
                        || (input.expectedRevision() != 0 && !owned(prior, input.kind().name(), input.id()))) {
                    throw ApplicationCatalog.bad("A supplied definition is outside the application's owned products");
                }
                batch.add(new UpsertInput(domain, input.kind(), input.id(), subject.identity().userId(), appId,
                        input.name(), input.status(), input.expectedRevision(), input.definition(), input.references(), null, true));
            }
            catalog.lockEntryEventStream();
            var actual = products.batchUpsertForMarket(new BatchInput(domain, batch, true), subject, writing);
            var owned = new ArrayList<Product>();
            owned.add(new Product(APPLICATION, appId, artifact.version(), "installed", null));
            actual.records().forEach(record -> owned.add(new Product(record.kind().name(), record.id(),
                    Integer.toString(record.revision()), "installed", definitions.get(record.id()))));

            var createdGrants = new ArrayList<Grant>();
            catalog.publishMarketPanelSource(appId, request.registration(), user, prior == null, writing, request.references(),
                    (author, targets, roots) -> open(author, request.publicationAccess(), targets, roots, createdGrants));
            var keys = ApplicationEntryEvents.roots(catalog.require(appId)).keySet();
            if (!keys.isEmpty()) dependencies.readRegistered(domain, keys);
            if (prior != null) {
                var removed = removalTargets(prior, owned.stream().map(Product::id).collect(Collectors.toSet()));
                removeProducts(domain, prior, removed, subject, true);
                for (var grant : prior.facts().grants()) {
                    if (grants.policyObjectGrants(domain, grant.policyId()).stream().anyMatch(row -> matches(grant, row))) {
                        createdGrants.add(grant);
                    }
                }
            }
            var facts = new MarketInstallationStore.Facts(artifact.id(), artifact.title(), artifact.version(), artifact.platformRange(),
                    artifact.checksum(), artifact.sourceLevel(), artifact.acquisition(), artifact.inputs(),
                    List.copyOf(owned), createdGrants.stream().distinct().toList());
            var record = new Installation(artifact.instanceId(), domain, facts);
            return prior == null ? installations.create(record) : installations.update(record);
        });
    }

    List<Use> uninstallReferences(String appId, User user) {
        var installation = managedInDomain(user, appId);
        catalog.requireDomainMaintainer(catalog.require(appId), user, installation.instanceId());
        return installation.facts().products().stream().filter(MarketApplicationService::ownedDefinition)
                .map(product -> new Use(product.id(), products.usedBy(new UsedByInput(user.getDomainId(),
                        TargetKind.valueOf(product.kind()), product.id(), false, false), null))).toList();
    }

    void uninstall(String appId, User user) {
        transactions.executeWithoutResult(tx -> {
            catalog.lockCatalog();
            var installation = managedInDomain(user, appId);
            var subject = subject(user);
            var removed = removalTargets(installation, Set.of());
            catalog.lockEntryEventStream();
            for (var item : removed) {
                products.requireDeleteAuthorized(user.getDomainId(), item, subject, installation.instanceId());
            }
            catalog.deleteDomainApplication(appId, user, installation.instanceId());
            removeProducts(user.getDomainId(), installation, removed, subject, false);
            for (var grant : installation.facts().grants()) revokeIfUnused(user.getDomainId(), grant);
            installations.delete(user.getDomainId(), installation.instanceId());
        });
    }

    void transfer(String appId, User user) {
        transactions.executeWithoutResult(tx -> {
            catalog.lockCatalog();
            var installation = managedInDomain(user, appId);
            catalog.requireDomainMaintainer(catalog.require(appId), user, installation.instanceId());
            installations.delete(user.getDomainId(), installation.instanceId());
        });
    }

    /**
     * Resolves market dependency facts strictly for products referenced by an application being exported.
     * Authorized solely by application maintenance authority (Requirement 9), never requiring market.read/change,
     * and never exposing unrelated installations, site inputs, or authorization grants.
     */
    List<Installation> exportDependencies(String appId, ExportDependencies request, User user) {
        if (user == null || user.getDomainId() == null || user.getDomainId().isBlank()) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "A domain user credential is required");
        }
        var domain = user.getDomainId();
        var existing = catalog.find(appId);
        if (existing.isPresent()) {
            var app = existing.get();
            if (!Objects.equals(domain, app.getString("domainId"))) {
                throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN",
                        "Application must belong to your domain");
            }
            catalog.requireDomainMaintainer(app, user);
        } else if (request != null && Boolean.TRUE.equals(request.draft())) {
            catalog.requireAppBuilderAccess(user);
        } else {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Application not found");
        }
        if (request == null || request.references() == null || request.references().isEmpty()) {
            return List.of();
        }
        var requestedByKind = new LinkedHashMap<String, Set<String>>();
        for (var ref : request.references()) {
            if (ref == null || ref.kind() == null || ref.id() == null || ref.id().isBlank()) continue;
            var normalizedKind = ref.kind().toUpperCase(Locale.ROOT);
            if (!EXPORT_DEPENDENCY_KINDS.contains(normalizedKind)) continue;
            requestedByKind.computeIfAbsent(normalizedKind, ignored -> new LinkedHashSet<>()).add(ref.id());
        }
        if (requestedByKind.isEmpty()) {
            return List.of();
        }
        var result = new ArrayList<Installation>();
        var candidates = Stream.concat(installations.list(domain).stream(), installations.list(null).stream()).toList();
        for (var installation : candidates) {
            var matched = installation.facts().products().stream()
                    .filter(product -> "installed".equals(product.ownership()) && matchesExportReference(product, requestedByKind))
                    .toList();
            if (matched.isEmpty()) continue;
            var facts = installation.facts();
            var redacted = new MarketInstallationStore.Facts(
                    facts.id(), facts.title(), facts.version(), facts.platformRange(),
                    facts.checksum(), facts.sourceLevel(), facts.acquisition(),
                    Map.of(), matched, List.of());
            result.add(new Installation(installation.instanceId(), installation.domainId(), redacted));
        }
        return List.copyOf(result);
    }

    private static boolean matchesExportReference(Product product, Map<String, Set<String>> requestedByKind) {
        var kind = product.kind().toUpperCase(Locale.ROOT);
        if (COMPONENT_PACKAGE_PRODUCT_KINDS.contains(kind)) {
            var requested = requestedByKind.get("COMPONENT_PACKAGE");
            return requested != null && requested.contains(product.id());
        }
        var requested = requestedByKind.get(kind);
        return requested != null && requested.contains(product.id());
    }

    private static List<Target> removalTargets(Installation installation, Set<String> retained) {
        return installation.facts().products().stream().filter(MarketApplicationService::ownedDefinition)
                .filter(product -> !retained.contains(product.id()))
                .map(product -> new Target(Kind.valueOf(product.kind()), product.id())).toList();
    }

    private void removeProducts(String domain, Installation installation, List<Target> removed,
            SubjectContext subject, boolean enforceUserAuthorization) {
        for (var item : removed) {
            var deleteInput = new DeleteInput(domain, item.kind(), item.id(), null, false, null, null,
                    removed, enforceUserAuthorization);
            if (enforceUserAuthorization) {
                products.delete(deleteInput, subject, installation.instanceId());
            } else {
                products.deletePreauthorized(deleteInput, subject, installation.instanceId());
            }
        }
    }

    private void revokeIfUnused(String domain, Grant record) {
        var all = grants.policyObjectGrants(domain, record.policyId());
        var remainingEntries = all.stream().filter(grant -> grant.target().kind() == AuthorizationTypes.Kind.ENTRY)
                .map(grant -> grant.target().id()).collect(Collectors.toSet());
        if (!remainingEntries.isEmpty() && dependencies.readRegistered(domain, remainingEntries).stream()
                .flatMap(entry -> entry.dependencies().stream())
                .anyMatch(dep -> record.targetId().equals(dep.objectKey()) && record.targetKind().equals(dep.objectType())
                        && record.verb().equals(dep.verb()))) return;
        all.stream().filter(row -> matches(record, row)).forEach(grants::revokeObject);
    }

    private static boolean matches(Grant record, ObjectGrant row) {
        return row.policyId().equals(record.policyId()) && row.target().kind().name().equals(record.targetKind())
                && row.target().id().equals(record.targetId()) && row.verb().name().equals(record.verb())
                && Objects.equals(row.scope(), row.verb() == Verb.EXECUTE
                        && row.target().kind() == AuthorizationTypes.Kind.ACTION ? GrantScope.ALL : null);
    }

    private EntryOpeningResult open(SubjectContext subject, Selection access, Set<String> targets,
            List<ApplicationPanelReferences.InitialEntryRoot> roots, List<Grant> created) {
        if (access == null || access.kind() == AuthorizationPolicies.Audience.self) return EntryOpeningResult.empty();
        var domain = subject.identity().domainId();
        var policy = access.kind() == AuthorizationPolicies.Audience.domain ? grants.domainPolicy(domain).policyId() : access.policyId();
        var before = Set.copyOf(grants.policyObjectGrants(domain, policy));
        var candidateEntries = dependencies.readCandidates(domain, roots).stream().map(entry ->
                new EntryContentCandidates(entry.entryKey(), entry.dependencies().stream()
                        .filter(dep -> !dep.missingTarget()).map(MarketApplicationService::fact).toList())).toList();
        EntryOpeningResult opening;
        if (access.kind() == AuthorizationPolicies.Audience.domain) {
            opening = policies.grantInitialEntries(subject, targets, candidateEntries);
        } else {
            policies.validateFirstPublication(subject, access);
            var entries = targets.stream().map(id -> new ObjectTarget(domain, AuthorizationTypes.Kind.ENTRY, id)).toList();
            var objects = candidateEntries.stream().flatMap(entry -> entry.objects().stream())
                    .map(dep -> new ObjectGrant(policy, new ObjectTarget(domain, dep.kind(), dep.id()), dep.verb(), dep.scope()))
                    .distinct().toList();
            policies.grantEntries(subject, policy, entries, objects, GovernancePanelCopy.of("en"));
            opening = new EntryOpeningResult(objects.stream().map(grant -> grant.target().id()).toList(), List.of());
        }
        grants.policyObjectGrants(domain, policy).stream().filter(grant -> !before.contains(grant)).forEach(grant ->
                created.add(new Grant(policy, grant.target().kind().name(), grant.target().id(), grant.verb().name())));
        return opening;
    }

    private static EntryContentFact fact(GovernedEntryDependencies.Dependency dep) {
        var kind = AuthorizationTypes.Kind.valueOf(dep.objectType());
        var verb = Verb.valueOf(dep.verb());
        var scope = kind == AuthorizationTypes.Kind.ACTION && verb == Verb.EXECUTE ? GrantScope.ALL : null;
        return new EntryContentFact(kind, dep.objectKey(), verb, scope, null, dep.objectKey());
    }

    private SubjectContext subject(User user) {
        return authorization.resolveSubject(new VerifiedIdentity(user.getDomainId(), identity.workbenchSubjectId(user),
                AuthorizationService.CredentialLimit.UNRESTRICTED)).withJavaUserId(user.getId());
    }

    private Installation prior(User user, String appId, String version) {
        if (version == null) return null;
        var installation = managedInDomain(user, appId);
        requireVersion(installation, version);
        return installation;
    }

    private Installation managedInDomain(User user, String appId) {
        return installations.findByProduct(user.getDomainId(), APPLICATION, appId).stream().findFirst()
                .orElseThrow(() -> new PlatformRefusalException(HttpStatus.NOT_FOUND, "MARKET_INSTANCE_NOT_FOUND",
                        "Managed application installation not found"));
    }

    private static void requireVersion(Installation installation, String expected) {
        if (!installation.facts().version().equals(expected)) throw mismatch();
    }

    private static PlatformRefusalException mismatch() {
        return new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH", "Application installation changed");
    }

    private static boolean owned(Installation installation, String kind, String id) {
        return installation != null && installation.facts().products().stream().anyMatch(item ->
                item.kind().equals(kind) && item.id().equals(id) && item.ownership().equals("installed"));
    }

    private static boolean ownedDefinition(Product product) {
        return ("PANEL".equals(product.kind()) || "PROJECTION".equals(product.kind())) && product.ownership().equals("installed");
    }

    private static Map<String, String> ids(Installation installation, Kind kind) {
        return installation.facts().products().stream()
                .filter(item -> item.kind().equals(kind.name()) && item.ownership().equals("installed"))
                .collect(Collectors.toMap(Product::sourceId, Product::id));
    }
}
