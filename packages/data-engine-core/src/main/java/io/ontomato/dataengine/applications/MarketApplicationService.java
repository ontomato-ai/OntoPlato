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
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
class MarketApplicationService {
    record Definition(String sourceId, UpsertInput product) {}
    record AdoptedDefinition(Kind kind, String id, String sourceId) {}
    record PackageFacts(UUID instanceId, String id, String title, String version, String platformRange, String checksum,
                        String sourceLevel, String acquisition, Map<String, JsonNode> inputs) {}
    record Publication(PackageFacts artifact, String previousVersion, ApplicationController.PanelRegistration registration,
                       ApplicationPanelReferences.References references, List<Definition> definitions, Selection publicationAccess) {}
    record Adoption(PackageFacts artifact, List<AdoptedDefinition> definitions) {}
    record Prepared(String previousVersion, ApplicationController.PanelRegistration registration) {}
    record Relocation(String previousVersion, ApplicationController.RelocateSourceRequest source) {}
    record Use(String productId, UsedBy references) {}

    private static final String APPLICATION = AuthorizationTypes.Kind.APPLICATION.name();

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
        catalog.requireDomainMaintainer(app, user);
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
                batch.add(new UpsertInput(domain, input.kind(), input.id(), subject.identity().userId(),
                        input.name(), input.status(), input.expectedRevision(), input.definition(), input.references(), null, true));
            }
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
                removeProducts(domain, prior, owned.stream().map(Product::id).collect(Collectors.toSet()), subject);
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
        catalog.requireDomainMaintainer(catalog.require(appId), user);
        return installation.facts().products().stream().filter(MarketApplicationService::ownedDefinition)
                .map(product -> new Use(product.id(), products.usedBy(new UsedByInput(user.getDomainId(),
                        TargetKind.valueOf(product.kind()), product.id(), false, false), null))).toList();
    }

    void uninstall(String appId, User user) {
        transactions.executeWithoutResult(tx -> {
            catalog.lockCatalog();
            var installation = managedInDomain(user, appId);
            catalog.deleteDomainApplication(appId, user, installation.instanceId());
            removeProducts(user.getDomainId(), installation, Set.of(), subject(user));
            for (var grant : installation.facts().grants()) revokeIfUnused(user.getDomainId(), grant);
            installations.delete(user.getDomainId(), installation.instanceId());
        });
    }

    void transfer(String appId, User user) {
        transactions.executeWithoutResult(tx -> {
            catalog.lockCatalog();
            catalog.requireDomainMaintainer(catalog.require(appId), user);
            var installation = managedInDomain(user, appId);
            installations.delete(user.getDomainId(), installation.instanceId());
        });
    }

    Installation adopt(String appId, Adoption request, User user) {
        if (request == null || request.artifact() == null) {
            throw ApplicationCatalog.bad("Adoption request and artifact facts are required");
        }
        var artifact = request.artifact();
        return transactions.execute(tx -> {
            catalog.lockCatalog();
            var domain = user.getDomainId();
            var app = catalog.require(appId);
            if (!Objects.equals(domain, app.getString("domainId"))) {
                throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN",
                        "Application must belong to your domain");
            }
            catalog.requireDomainMaintainer(app, user);
            if (!installations.findByProduct(domain, APPLICATION, appId).isEmpty()) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_ALREADY_MANAGED",
                        "Application is already managed by the market: " + appId);
            }
            var owned = new ArrayList<Product>();
            owned.add(new Product(APPLICATION, appId, artifact.version(), "installed", null));
            var seen = new java.util.LinkedHashSet<String>();
            for (var def : request.definitions() == null ? List.<AdoptedDefinition>of() : request.definitions()) {
                if (def == null || (def.kind() != Kind.PANEL && def.kind() != Kind.PROJECTION)
                        || def.id() == null || def.id().isBlank() || def.sourceId() == null || def.sourceId().isBlank()) {
                    throw ApplicationCatalog.bad("Adopted application definitions must specify panel or projection IDs and source IDs");
                }
                if (!seen.add(def.kind().name() + ":" + def.id())) {
                    throw ApplicationCatalog.bad("Duplicate adopted application definition: " + def.id());
                }
                var stored = products.get(new GetInput(domain, def.kind(), List.of(def.id()), Map.of(), false)).items();
                if (stored.isEmpty()) {
                    throw new PlatformRefusalException(HttpStatus.NOT_FOUND, "OBJECT_NOT_FOUND",
                            "Application definition not found in domain: " + def.id());
                }
                if (installations.isManagedProduct(domain, def.kind().name(), def.id())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_ALREADY_MANAGED",
                            "Application definition is already managed by another market installation: " + def.id());
                }
                var record = stored.getFirst();
                owned.add(new Product(record.kind().name(), record.id(), Integer.toString(record.revision()),
                        "installed", def.sourceId()));
            }
            var facts = new MarketInstallationStore.Facts(artifact.id(), artifact.title(), artifact.version(),
                    artifact.platformRange(), artifact.checksum(), artifact.sourceLevel(), artifact.acquisition(),
                    artifact.inputs() == null ? Map.of() : artifact.inputs(), List.copyOf(owned), List.of());
            return installations.create(new Installation(artifact.instanceId(), domain, facts));
        });
    }

    private void removeProducts(String domain, Installation installation, Set<String> retained, SubjectContext subject) {
        var removed = installation.facts().products().stream().filter(MarketApplicationService::ownedDefinition)
                .filter(product -> !retained.contains(product.id())).toList();
        var peers = removed.stream().map(product -> new Target(Kind.valueOf(product.kind()), product.id())).toList();
        for (var item : peers) {
            products.delete(new DeleteInput(domain, item.kind(), item.id(), null, false, null, null,
                    peers, true), subject, installation.instanceId());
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
                        .filter(dep -> !dep.missingTarget()).map(dep -> fact(domain, dep)).toList())).toList();
        EntryOpeningResult opening;
        if (access.kind() == AuthorizationPolicies.Audience.domain) {
            opening = policies.grantInitialEntries(subject, targets, candidateEntries);
            if (!opening.notGranted().isEmpty()) {
                throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "MARKET_PUBLICATION_ACCESS_DENIED",
                        "Publication could not grant access to: " + String.join(", ", opening.notGranted()));
            }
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

    private EntryContentFact fact(String domain, GovernedEntryDependencies.Dependency dep) {
        var kind = AuthorizationTypes.Kind.valueOf(dep.objectType());
        var verb = Verb.valueOf(dep.verb());
        String owner = switch (kind) {
            case PANEL, PROJECTION, COMPONENT, AGENT -> products.get(new GetInput(domain, Kind.valueOf(dep.objectType()),
                    List.of(dep.objectKey()), Map.of(), false)).items().stream().findFirst().map(StoredRecord::ownerId).orElse(null);
            default -> null;
        };
        var scope = kind == AuthorizationTypes.Kind.ACTION && verb == Verb.EXECUTE ? GrantScope.ALL : null;
        return new EntryContentFact(kind, dep.objectKey(), verb, scope, owner, dep.objectKey());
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
