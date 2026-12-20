package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.service.authorization.ObjectSave;
import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Facts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.PackageFacts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Product;
import io.ontomato.dataengine.service.ComponentReferences;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectVisibilityRange;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

@Service
public class GovernedProductStorageService {
    private static final String BUILTIN_PREFIX = "builtin-product-";
    private static final String OBJECT_DETAILS_CHANGE = "object-details.mapping.change";

    public record MarketSkillSaveInput(String domainId, String id, String ownerId, String name,
                                       Integer expectedRevision, JsonNode definition, PackageFacts artifact) {}
    public record MarketSkillSaveResult(StoredRecord record, boolean created, Installation installation) {}
    public record MarketSkillDeleteInput(String domainId, UUID instanceId, String id, Integer expectedRevision) {}

    private final GovernedProductStore store;
    private final TransactionTemplate transactions;
    private final BuiltinProductCatalog builtins;
    private final PlatformComponentPackageStore platformPackages;
    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final ApplicationCatalog applications;
    private final AuditLogDao audit;
    private final MarketInstallationStore marketInstallations;

    private static final Comparator<PolicyCatalogItem> POLICY_CATALOG_ORDER = Comparator
            .comparing(PolicyCatalogItem::label, String.CASE_INSENSITIVE_ORDER)
            .thenComparing(PolicyCatalogItem::label)
            .thenComparing(PolicyCatalogItem::id);

    @Autowired
    GovernedProductStorageService(GovernedProductStore store, TransactionTemplate transactions,
            @Lazy BuiltinProductCatalog builtins, PlatformComponentPackageStore platformPackages,
            AuthorizationService authorization, AuthorizationPolicies policies,
            ApplicationCatalog applications, AuditLogDao audit, MarketInstallationStore marketInstallations) {
        this.store = store;
        this.transactions = transactions;
        this.builtins = builtins;
        this.platformPackages = platformPackages;
        this.authorization = authorization;
        this.policies = policies;
        this.applications = applications;
        this.audit = audit;
        this.marketInstallations = marketInstallations;
    }

    public Map<String, AuthorizationTypes.OwnerFacts> publishedAuthorizationFacts(String domain, Kind kind) {
        var published = AuthorizationTypes.DefinitionState.PUBLISHED;
        var result = new LinkedHashMap<String, AuthorizationTypes.OwnerFacts>();
        for (var row : store.list(new ListInput(domain, false, kind, null, null, null, false, false, null)).items()) {
            result.put(row.id(), authorizationFacts(row));
        }
        for (var item : builtins.list(kind)) {
            result.put(item.id(), new AuthorizationTypes.OwnerFacts(null, published));
        }
        if (kind == Kind.COMPONENT) {
            for (String id : platformPackages.listComponentIds()) {
                result.putIfAbsent(id, new AuthorizationTypes.OwnerFacts(null, published));
            }
        }
        return result;
    }

    public AuthorizationTypes.OwnerFacts storedAuthorizationFacts(String domain, Kind kind, String id) {
        var found = store.findAnyScope(new Key(domain, kind, id));
        if (found != null) {
            return authorizationFacts(found);
        }
        return registeredDistributionProduct(kind, id)
                ? new AuthorizationTypes.OwnerFacts(null, AuthorizationTypes.DefinitionState.PUBLISHED) : null;
    }

    public boolean authorizationReadOnly(String domain, Kind kind, String id, UUID installationId) {
        return marketInstallations.blocksProductWrite(domain, kind.name(), id, installationId)
                || kind == Kind.COMPONENT && componentPackageManaged(new Key(domain, kind, id));
    }

    private boolean registeredDistributionProduct(Kind kind, String id) {
        return builtins.exists(kind, id) || kind == Kind.COMPONENT && platformPackages.existsComponent(id);
    }

    public boolean registered(String domain, Kind kind, String id) {
        return registeredDistributionProduct(kind, id) || store.existsDomain(new Key(domain, kind, id));
    }

    /**
     * Authoritative policy catalog for panels, projections, and components from Java's single product
     * storage, built-in catalog, and platform component package registry.
     */
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public PolicyCatalogResult policyCatalog(PolicyCatalogInput input) {
        String domainId = input.domainId();
        String locale = nonBlank(input.locale());
        boolean includeDistribution = input.includeDistribution();
        return new PolicyCatalogResult(
                productPolicyCatalog(domainId, Kind.PANEL, locale, includeDistribution),
                productPolicyCatalog(domainId, Kind.PROJECTION, locale, includeDistribution),
                componentPolicyCatalog(domainId, locale, includeDistribution));
    }

    private List<PolicyCatalogItem> productPolicyCatalog(
            String domainId, Kind kind, String locale, boolean includeDistribution) {
        var byId = new LinkedHashMap<String, PolicyCatalogItem>();
        for (var row : store.list(new ListInput(domainId, false, kind, null, null, null, true, false, null)).items()) {
            byId.put(row.id(), new PolicyCatalogItem(
                    row.id(),
                    localizedDefinitionName(row.definition(), null, row.id(), locale),
                    definitionDescription(row.definition()),
                    nonBlank(row.ownerId())));
        }
        if (includeDistribution) {
            for (var item : builtins.list(kind)) {
                byId.putIfAbsent(item.id(), new PolicyCatalogItem(
                        item.id(),
                        localizedDefinitionName(item.definition(), item.name(), item.id(), locale),
                        definitionDescription(item.definition()),
                        null));
            }
        }
        return byId.values().stream().sorted(POLICY_CATALOG_ORDER).toList();
    }

    private List<PolicyCatalogItem> componentPolicyCatalog(
            String domainId, String locale, boolean includeDistribution) {
        var byId = new LinkedHashMap<String, PolicyCatalogItem>();
        for (var row : store.list(new ListInput(domainId, false, Kind.COMPONENT, null, null, null, true, false, null)).items()) {
            byId.put(row.id(), new PolicyCatalogItem(
                    row.id(),
                    localizedDefinitionName(row.definition(), null, row.id(), locale),
                    definitionDescription(row.definition()),
                    nonBlank(row.ownerId())));
        }
        if (includeDistribution) {
            for (var item : builtins.list(Kind.COMPONENT)) {
                String label = nonBlank(item.name());
                byId.putIfAbsent(item.id(), new PolicyCatalogItem(
                        item.id(),
                        label != null ? label : item.id(),
                        null,
                        null));
            }
            for (String componentId : platformPackages.listComponentIds()) {
                byId.putIfAbsent(componentId, new PolicyCatalogItem(componentId, componentId, null, null));
            }
        }
        return byId.values().stream().sorted(POLICY_CATALOG_ORDER).toList();
    }

    private static String localizedDefinitionName(JsonNode definition, String fallbackName, String id, String locale) {
        if (definition != null && definition.isObject()) {
            JsonNode names = definition.get("names");
            if (names != null && names.isObject()) {
                String preferred = locale != null ? textValue(names.get(locale)) : null;
                if (preferred != null) return preferred;
                String english = textValue(names.get("en"));
                if (english != null) return english;
                for (var entry : names.properties()) {
                    String value = textValue(entry.getValue());
                    if (value != null) return value;
                }
            }
            String direct = textValue(definition.get("name"));
            if (direct != null) return direct;
            JsonNode messages = definition.path("content").path("messages");
            if (messages.isObject()) {
                JsonNode pack = locale != null ? messages.get(locale) : null;
                if (pack == null || !pack.isObject()) pack = messages.get("en");
                if ((pack == null || !pack.isObject()) && !messages.isEmpty()) {
                    pack = messages.elements().next();
                }
                if (pack != null && pack.isObject()) {
                    String panelName = textValue(pack.get("panel.name"));
                    if (panelName != null) return panelName;
                }
            }
        }
        String fallback = nonBlank(fallbackName);
        return fallback != null ? fallback : id;
    }

    private static String definitionDescription(JsonNode definition) {
        return definition != null && definition.isObject() ? textValue(definition.get("description")) : null;
    }

    private static String textValue(JsonNode node) {
        return node != null && node.isTextual() ? nonBlank(node.asText()) : null;
    }

    private static String nonBlank(String value) {
        if (value == null) return null;
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public GetResult get(GetInput input) {
        var known = input.knownRevisions();
        if (known == null || known.isEmpty())
            return new GetResult(store.byIds(input.domainId(), input.kind(), input.ids(), true, input.includeReferences()), List.of());
        var changed = new ArrayList<String>();
        var unchanged = new ArrayList<String>();
        for (var row : store.byIds(input.domainId(), input.kind(), input.ids(), false, false)) {
            var version = known.get(row.id());
            (version != null && version.matches(row) ? unchanged : changed).add(row.id());
        }
        return new GetResult(store.byIds(input.domainId(), input.kind(), changed, true, input.includeReferences()), unchanged);
    }

    public Items revisions(RevisionsInput input) {
        return new Items(store.revisions(input.domainId(), input.targets()));
    }

    public Items revisionsWithPersonal(RevisionsInput input, String ownerId) {
        return new Items(store.revisionsWithPersonal(input.domainId(), ownerId, input.targets()));
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public ListResult list(ListInput input) {
        return store.list(input);
    }

    public UpsertResult upsert(UpsertInput input, SubjectContext subject) {
        return transactions.execute(tx -> {
            store.lockDomain(input.domainId());
            return write(input.domainId(), input, input.enforceUserAuthorization(), subject, null, false);
        });
    }

    public BatchResult batchUpsert(BatchInput input, SubjectContext subject) {
        return batchUpsert(input, subject, null, false);
    }

    /** The Java installer resolves the prior installation itself. A new installation has no prior write authority. */
    public BatchResult batchUpsertForMarket(BatchInput input, SubjectContext subject, UUID priorInstallationId) {
        return batchUpsert(input, subject, priorInstallationId, true);
    }

    private BatchResult batchUpsert(BatchInput input, SubjectContext subject, UUID writingInstallationId,
            boolean writingMarketPackage) {
        return transactions.execute(tx -> {
            store.lockDomain(input.domainId());
            return new BatchResult(input.items().stream().map(item -> write(input.domainId(), item,
                    input.enforceUserAuthorization() || item.enforceUserAuthorization(), subject, writingInstallationId, writingMarketPackage).record()).toList());
        });
    }

    public void publishApplicationProducts(String domain, String appId, List<UpsertInput> products,
            List<Target> declaredOwnedTargets, SubjectContext subject) {
        store.lockDomain(domain);
        var written = new LinkedHashSet<Target>();
        for (var item : products) {
            write(domain, item, true, subject, null, false);
            written.add(new Target(item.kind(), item.id()));
        }
        for (var target : declaredOwnedTargets) {
            if (written.contains(target)) continue;
            var key = new Key(domain, target.kind(), target.id());
            var row = store.find(key, false, false);
            if (row == null) throw productNotFound(key);
            requireMatchingOwnerApp(row, appId);
        }
    }

    public MarketSkillSaveResult marketSaveSkill(MarketSkillSaveInput input, SubjectContext subject) {
        if (input == null || input.artifact() == null) {
            throw badRequest("Market skill save request and artifact facts are required.");
        }
        SkillPackageValidator.validate(input.definition());
        var artifact = input.artifact();
        return transactions.execute(tx -> {
            String domainId = input.domainId();
            store.lockDomain(domainId);

            var slotOwners = marketInstallations.findByProduct(domainId, Kind.SKILL.name(), input.id());
            Installation prior = null;
            if (!slotOwners.isEmpty()) {
                var owner = slotOwners.getFirst();
                if (!owner.facts().id().equals(artifact.id())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT",
                            "Domain skill '" + input.id() + "' is already managed by " + owner.facts().id());
                }
                if (!owner.instanceId().equals(artifact.instanceId())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                            "Domain skill installation changed");
                }
                prior = owner;
            }
            for (var existingById : marketInstallations.findByMarketId(domainId, artifact.id())) {
                if (prior == null || !existingById.instanceId().equals(prior.instanceId())) {
                    throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT",
                            "Market package " + artifact.id() + " is already installed in this domain.");
                }
            }

            var upsert = new UpsertInput(domainId, Kind.SKILL, input.id(), input.ownerId(), input.name(), "ACTIVE",
                    input.expectedRevision(), input.definition(), List.of(), null, false);
            var written = write(domainId, upsert, false, subject, artifact.instanceId(), true);
            var products = List.of(new Product(Kind.SKILL.name(), written.record().id(),
                    Integer.toString(written.record().revision()), "installed", written.record().id()));
            var facts = new Facts(artifact.id(), artifact.title(), artifact.version(), artifact.platformRange(),
                    artifact.checksum(), artifact.sourceLevel(), artifact.acquisition(),
                    artifact.inputs() == null ? Map.of() : artifact.inputs(), products, List.of());
            var record = new Installation(artifact.instanceId(), domainId, facts);
            var saved = prior == null ? marketInstallations.create(record) : marketInstallations.update(record);
            return new MarketSkillSaveResult(written.record(), written.created(), saved);
        });
    }

    public DeleteResult marketDeleteSkill(MarketSkillDeleteInput input, SubjectContext subject) {
        if (input == null || input.instanceId() == null) {
            throw badRequest("Market skill delete request and instanceId are required.");
        }
        return transactions.execute(tx -> {
            String domainId = input.domainId();
            store.lockDomain(domainId);

            var prior = marketInstallations.get(domainId, input.instanceId());
            boolean ownsSkill = prior.facts().products().stream().anyMatch(product ->
                    Kind.SKILL.name().equals(product.kind()) && input.id().equals(product.id())
                            && "installed".equals(product.ownership()));
            if (!ownsSkill) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                        "Installation does not own domain skill: " + input.id());
            }
            var deletion = new DeleteInput(domainId, Kind.SKILL, input.id(), input.expectedRevision(),
                    false, null, null, List.of(), false);
            var result = delete(deletion, subject, input.instanceId());
            marketInstallations.delete(domainId, input.instanceId());
            return result;
        });
    }

    public MigrateOwnerAppsResult migrateOwnerApps(MigrateOwnerAppsInput input) {
        return transactions.execute(tx -> {
            String domainId = input.domainId();
            store.lockDomain(domainId);
            var outcomes = new ArrayList<OwnerAppMigrationOutcome>(input.items().size());
            var appExistsCache = new LinkedHashMap<String, Boolean>();
            for (var item : input.items()) {
                var key = new Key(domainId, item.kind(), item.id());
                boolean appExists = appExistsCache.computeIfAbsent(item.appId(),
                        appId -> store.domainApplicationExists(domainId, appId));
                var existing = store.find(key, false, false);
                if (!appExists || existing == null) {
                    outcomes.add(new OwnerAppMigrationOutcome(item.kind(), item.id(), item.appId(),
                            OwnerAppMigrationStatus.ORPHANED, null));
                    continue;
                }
                if (existing.ownerAppId() == null) {
                    store.setOwnerAppIfNull(key, item.appId());
                    outcomes.add(new OwnerAppMigrationOutcome(item.kind(), item.id(), item.appId(),
                            OwnerAppMigrationStatus.MIGRATED, item.appId()));
                } else if (existing.ownerAppId().equals(item.appId())) {
                    outcomes.add(new OwnerAppMigrationOutcome(item.kind(), item.id(), item.appId(),
                            OwnerAppMigrationStatus.ALREADY_MATCHED, existing.ownerAppId()));
                } else {
                    outcomes.add(new OwnerAppMigrationOutcome(item.kind(), item.id(), item.appId(),
                            OwnerAppMigrationStatus.CONFLICT, existing.ownerAppId()));
                }
            }
            return new MigrateOwnerAppsResult(List.copyOf(outcomes));
        });
    }

    private UpsertResult write(String domain, UpsertInput input, boolean enforce, SubjectContext subject,
            UUID writingInstallationId, boolean writingMarketPackage) {
        var key = new Key(domain, input.kind(), input.id());
        requireCustomId(key);
        String requestedOwnerAppId = input.ownerAppId();
        if (requestedOwnerAppId != null && key.kind() != Kind.PANEL && key.kind() != Kind.PROJECTION) {
            throw badRequest("ownerAppId is only supported for PANEL and PROJECTION products.");
        }
        if (key.kind() != Kind.SKILL) {
            marketInstallations.requireProductWrite(domain, key.kind().name(), key.id(), writingInstallationId);
        }
        requireStandaloneComponentWrite(key, input.definition());
        boolean restricted = key.kind() == Kind.PROJECTION && MarketInstallationStore.declaresUnmappedInputs(input.definition());
        var existing = store.find(key, restricted && !writingMarketPackage, false);
        if (restricted) marketInstallations.requireInputDeclarationWrite(input.definition(),
                existing == null ? null : existing.definition(), writingMarketPackage);
        var revision = input.expectedRevision();
        if (revision != null && revision > 0 && (existing == null || existing.revision() != revision))
            throw revisionConflict(key);
        if (revision != null && revision == 0 && existing != null)
            throw idConflict(key);
        boolean created = existing == null;
        if (created && key.kind().sharedIdSpace() && store.sharedIdTaken(key))
            throw idConflict(key);

        for (var edge : input.references()) {
            if (edge.targetKind() == TargetKind.PANEL || edge.targetKind() == TargetKind.PROJECTION
                    || edge.targetKind() == TargetKind.METRIC || edge.targetKind() == TargetKind.READ_FUNCTION) {
                var target = new AuthorizationTypes.ObjectTarget(domain,
                        AuthorizationTypes.Kind.valueOf(edge.targetKind().name()), edge.targetId());
                var facts = authorization.storedOwnerFacts(target);
                if (facts != null && facts.personal())
                    throw badRequest("A domain product cannot reference a personal asset.");
            }
        }

        if (enforce) {
            if (key.kind() == Kind.OBJECT_DETAIL) {
                requireAllowed(authorization.decide(subject, new AuthorizationService.Management(OBJECT_DETAILS_CHANGE)));
            } else {
                requireAllowed(authorization.decide(subject, ObjectSave.request(authorizationKind(key.kind()))));
                if (!created) requireAllowed(edit(subject, existing, writingInstallationId));
            }
        }
        String ownerAppId = created ? requestedOwnerAppId : existing.ownerAppId();
        if (requestedOwnerAppId != null) {
            if (!created) {
                if (ownerAppId == null && writingMarketPackage && writingInstallationId != null) {
                    ownerAppId = requestedOwnerAppId;
                } else {
                    requireMatchingOwnerApp(existing, requestedOwnerAppId);
                }
            }
            if (!writingMarketPackage) requireOwnerAppAuthority(domain, requestedOwnerAppId, subject);
        }
        String owner = created || key.kind() == Kind.OBJECT_DETAIL ? input.ownerId() : existing.ownerId();
        if (enforce && (created || key.kind() == Kind.OBJECT_DETAIL) && !subject.identity().userId().equals(owner))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The product owner must be the acting user.");

        String name = input.name() == null ? "" : input.name();
        String status = input.status() == null ? "ACTIVE" : input.status();
        if (created) {
            store.insert(key, owner, ownerAppId, name, status, 1, input.definition().toString(), null, null, false);
            if (sharedPublication(input.firstPublication())) {
                policies.firstPublication(subject, authorizationTarget(key),
                        new AuthorizationTypes.OwnerFacts(owner, AuthorizationTypes.DefinitionState.DRAFT),
                        new AuthorizationPolicies.Selection(
                                AuthorizationPolicies.Audience.valueOf(input.firstPublication().access()),
                                input.firstPublication().policyId()));
            }
        } else {
            store.update(key, owner, ownerAppId, name, status, input.definition().toString());
        }
        store.replaceReferences(key, input.references());
        if (key.kind() == Kind.SKILL && writingInstallationId == null) {
            marketInstallations.deleteByProduct(domain, Kind.SKILL.name(), key.id());
        }
        audit(key, subject, created ? AuditLog.OPERATION_ADD : AuditLog.OPERATION_UPD);
        return new UpsertResult(store.find(key, true, true), created);
    }

    private void requireOwnerAppAuthority(String domain, String ownerAppId, SubjectContext subject) {
        ApplicationCatalog.validateId(ownerAppId);
        if (!ownerAppId.startsWith("app-")) {
            throw badRequest("An owning application requires an app- ID.");
        }
        if (!applications.canEditDomainApp(domain, ownerAppId, subject)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                    "You do not have permission to assign products to this application.");
        }
    }

    private static void requireMatchingOwnerApp(StoredRecord row, String appId) {
        if (row.ownerAppId() == null) {
            throw new Conflict(HttpStatus.CONFLICT, "RESOURCE_NOT_OWNED_BY_APP",
                    "Product is not owned by an application: " + row.id(), null);
        }
        if (!row.ownerAppId().equals(appId)) {
            throw new Conflict(HttpStatus.CONFLICT, "RESOURCE_OWNED_BY_ANOTHER_APP",
                    "Product is owned by another application: " + row.ownerAppId(), null);
        }
    }

    public void requireDeleteAuthorized(String domain, Target target, SubjectContext subject, UUID installationId) {
        store.lockDomain(domain);
        var key = new Key(domain, target.kind(), target.id());
        requireDeleteWrite(key, installationId);
        var row = store.find(key, false, false);
        if (row == null) throw productNotFound(key);
        requireDeleteEdit(key, row, subject, installationId);
    }

    private void requireDeleteWrite(Key key, UUID writingInstallationId) {
        requireCustomId(key);
        if (key.kind() != Kind.SKILL) {
            marketInstallations.requireProductWrite(key.domainId(), key.kind().name(), key.id(), writingInstallationId);
        }
        requireStandaloneComponentWrite(key, null);
    }

    private void requireDeleteEdit(Key key, StoredRecord row, SubjectContext editor, UUID installationId) {
        var decision = key.kind() == Kind.OBJECT_DETAIL
                ? authorization.decide(editor, new AuthorizationService.Management(OBJECT_DETAILS_CHANGE))
                : edit(editor, row, installationId);
        requireAllowed(decision);
    }

    private static Conflict productNotFound(Key key) {
        return new Conflict(HttpStatus.NOT_FOUND, "OBJECT_NOT_FOUND", "Product does not exist: " + key.id(), null);
    }

    public DeleteResult delete(DeleteInput input, SubjectContext subject) {
        return delete(input, subject, null);
    }

    /** Only Java owners pass an installation ID here, resolved from their own scoped installation. */
    public DeleteResult delete(DeleteInput input, SubjectContext subject, UUID writingInstallationId) {
        return deleteInternal(input, subject, writingInstallationId, false);
    }

    /**
     * Deletes a product whose edit authority was already verified inside the same transaction
     * (e.g. market uninstall before the owning application row is deleted), while preserving the
     * acting user's identity for reference visibility and audit logging.
     */
    public DeleteResult deletePreauthorized(DeleteInput input, SubjectContext subject, UUID writingInstallationId) {
        return deleteInternal(input, subject, writingInstallationId, true);
    }

    private DeleteResult deleteInternal(DeleteInput input, SubjectContext subject, UUID writingInstallationId, boolean preauthorized) {
        return transactions.execute(tx -> {
            var key = new Key(input.domainId(), input.kind(), input.id());
            store.lockDomain(key.domainId());
            requireDeleteWrite(key, writingInstallationId);
            var row = store.find(key, false, input.cascadeExclusiveProjections() && key.kind() == Kind.PANEL);
            if (row == null) throw productNotFound(key);
            if (input.expectedRevision() != null && row.revision() != input.expectedRevision())
                throw revisionConflict(key);

            var editor = preauthorized || input.enforceUserAuthorization() ? subject : null;
            if (!preauthorized && editor != null) requireDeleteEdit(key, row, editor, writingInstallationId);

            if (key.kind() != Kind.OBJECT_DETAIL) {
                var target = new UsedByInput(key.domainId(), TargetKind.valueOf(key.kind().name()), key.id(), false);
                var ignored = input.ignoreReferrers() == null ? List.<Target>of() : input.ignoreReferrers();
                var inbound = store.referring(target).stream().filter(source -> !source.key().equals(key)
                        && !ignored.contains(new Target(source.kind(), source.id()))).toList();
                var fixed = builtins.findReferencing(target.targetKind(), target.targetId());
                var uses = usedBy(target, inbound, fixed, editor);
                if (!inbound.isEmpty() || !fixed.isEmpty() || !uses.applications().isEmpty() || !uses.frames().isEmpty())
                    throw new Conflict(HttpStatus.CONFLICT, "OBJECT_IN_USE", "Product is in use: " + key.id(), uses);
            }

            var deleted = new ArrayList<Deleted>();
            var retainedWithoutEdit = new ArrayList<String>();
            if (key.kind() == Kind.PANEL && input.cascadeExclusiveProjections()) {
                var allowed = input.cascadeAllowedProjectionIds() == null ? null : Set.copyOf(input.cascadeAllowedProjectionIds());
                var excluded = input.cascadeExcludedProjectionIds() == null ? Set.<String>of() : Set.copyOf(input.cascadeExcludedProjectionIds());
                row.references().stream().filter(edge -> edge.targetKind() == TargetKind.PROJECTION)
                        .map(Reference::targetId).distinct().sorted()
                        .filter(id -> !id.startsWith(BUILTIN_PREFIX)
                                && (allowed == null || allowed.contains(id))
                                && !excluded.contains(id))
                        .forEach(id -> cascadeProjection(row.key(), id, editor, deleted, retainedWithoutEdit, writingInstallationId));
            }
            remove(row, editor, deleted);
            if (key.kind() == Kind.SKILL && writingInstallationId == null) {
                marketInstallations.deleteByProduct(key.domainId(), Kind.SKILL.name(), key.id());
            }
            return new DeleteResult(deleted, retainedWithoutEdit);
        });
    }

    private void cascadeProjection(Key panel, String id, SubjectContext subject,
            List<Deleted> deleted, List<String> retainedWithoutEdit, UUID writingInstallationId) {
        var projection = store.find(new Key(panel.domainId(), Kind.PROJECTION, id), false, false);
        if (projection == null) return;

        var target = new UsedByInput(panel.domainId(), TargetKind.PROJECTION, id, false);
        boolean exclusive = store.referring(target).stream().allMatch(source -> source.key().equals(panel));
        if (!exclusive || !builtins.findReferencing(TargetKind.PROJECTION, id).isEmpty()) return;
        if (subject != null && !edit(subject, projection, writingInstallationId).allowed()) {
            retainedWithoutEdit.add(id);
            return;
        }
        marketInstallations.requireProductWrite(panel.domainId(), Kind.PROJECTION.name(), id, writingInstallationId);
        remove(projection, subject, deleted);
    }

    private void remove(StoredRecord row, SubjectContext subject, List<Deleted> deleted) {
        if (row.kind() != Kind.OBJECT_DETAIL) policies.retireObject(authorizationTarget(row.key()));
        store.delete(row.key());
        audit(row.key(), subject, AuditLog.OPERATION_DEL);
        deleted.add(new Deleted(row.kind(), row.id(), row.revision()));
    }

    public UsedBy usedBy(UsedByInput input) {
        return usedBy(input, null);
    }

    public UsedBy usedBy(UsedByInput input, SubjectContext subject) {
        var lookup = input.filterByViewer()
                ? new UsedByInput(input.domainId(), input.targetKind(), input.targetId(), input.allDomains())
                : input;
        var inbound = store.referring(lookup).stream()
                .filter(source -> !isSelfReference(lookup, source))
                .toList();
        return usedBy(lookup, inbound, builtins.findReferencing(lookup.targetKind(), lookup.targetId()), subject);
    }

    /** Returns viewer-filtered references to any of the given domain component IDs, or {@code null} when unused. */
    UsedBy componentReferences(String domainId, List<String> componentIds, SubjectContext subject) {
        if (componentIds.isEmpty()) return null;
        var inbound = store.referringAny(domainId, TargetKind.COMPONENT, componentIds);
        var fixed = componentIds.stream()
                .flatMap(id -> builtins.findReferencing(TargetKind.COMPONENT, id).stream())
                .distinct()
                .toList();
        if (inbound.isEmpty() && fixed.isEmpty()) return null;
        return usedBy(new UsedByInput(domainId, TargetKind.COMPONENT, componentIds.getFirst(), false),
                inbound, fixed, subject);
    }

    /** Returns deployment-wide references to any of the given platform component IDs, or {@code null} when unused. */
    UsedBy platformComponentReferences(List<String> componentIds) {
        if (componentIds.isEmpty()) return null;
        var inbound = store.referringAnyAllDomains(TargetKind.COMPONENT, componentIds);
        var fixed = componentIds.stream()
                .flatMap(id -> builtins.findReferencing(TargetKind.COMPONENT, id).stream())
                .distinct()
                .toList();
        if (inbound.isEmpty() && fixed.isEmpty()) return null;
        return usedBy(new UsedByInput(null, TargetKind.COMPONENT, componentIds.getFirst(), true),
                inbound, fixed, null);
    }

    static ObjectVisibilityRange useRange(AuthorizationService authorization, SubjectContext subject,
            AuthorizationTypes.Kind kind) {
        return authorization.readObjectRanges(subject, kind, Set.of(AuthorizationTypes.Verb.USE))
                .get(AuthorizationTypes.Verb.USE);
    }

    private record VisibilityKey(String domainId, String id, boolean builtin) {}
    private record VisibilityOwnership(String ownerId, List<String> coauthorIds) {
        static final VisibilityOwnership NONE = new VisibilityOwnership("", List.of());

        static VisibilityOwnership of(StoredRecord row) {
            return new VisibilityOwnership(row.ownerId() == null ? "" : row.ownerId(), row.effectiveCoauthorIds());
        }
    }

    private UsedBy usedBy(UsedByInput input, List<StoredRecord> rows, List<BuiltinProductCatalog.Item> fixed,
            SubjectContext subject) {
        var apps = new ArrayList<ApplicationUse>();
        var frames = new ArrayList<FrameUse>();
        if (input.targetKind() == TargetKind.PANEL) {
            var uses = input.allDomains()
                    ? applications.panelUsesByPanel(null, input.targetId(), true)
                    : applications.panelUsesByPanel(input.domainId(), input.targetId());
            uses.entries().forEach(entry -> apps.add(new ApplicationUse(
                    entry.applicationId(), entry.names(), entry.useId(), entry.path())));
            uses.frames().forEach(frame -> frames.add(new FrameUse(frame.applicationId(), frame.names())));
        }

        var panelEntries = new LinkedHashMap<VisibilityKey, Map.Entry<ProductUse, VisibilityOwnership>>();
        var projectionEntries = new LinkedHashMap<VisibilityKey, Map.Entry<ProductUse, VisibilityOwnership>>();
        var details = new ArrayList<ObjectDetailUse>();
        var componentEntries = new LinkedHashMap<VisibilityKey, Map.Entry<ComponentUse, VisibilityOwnership>>();
        var agentEntries = new LinkedHashMap<VisibilityKey, Map.Entry<AgentUse, VisibilityOwnership>>();

        for (var row : rows) {
            switch (row.kind()) {
                case PANEL -> panelEntries.putIfAbsent(new VisibilityKey(row.domainId(), row.id(), false),
                        Map.entry(new ProductUse(row.domainId(), row.id(), row.name(), false), VisibilityOwnership.of(row)));
                case PROJECTION -> projectionEntries.putIfAbsent(new VisibilityKey(row.domainId(), row.id(), false),
                        Map.entry(new ProductUse(row.domainId(), row.id(), row.name(), false), VisibilityOwnership.of(row)));
                case OBJECT_DETAIL -> details.add(new ObjectDetailUse(row.domainId(), row.id()));
                case COMPONENT -> componentEntries.putIfAbsent(new VisibilityKey(row.domainId(), row.id(), false),
                        Map.entry(new ComponentUse(row.domainId(), row.id(), row.name()), VisibilityOwnership.of(row)));
                case AGENT -> agentEntries.putIfAbsent(new VisibilityKey(row.domainId(), row.id(), false),
                        Map.entry(new AgentUse(row.domainId(), row.id(), row.name()), VisibilityOwnership.of(row)));
                case SKILL -> { }
            }
        }
        for (var item : fixed) {
            if (item.kind() == Kind.PANEL) {
                panelEntries.putIfAbsent(new VisibilityKey(null, item.id(), true),
                        Map.entry(new ProductUse(null, item.id(), item.name(), true), VisibilityOwnership.NONE));
            } else if (item.kind() == Kind.PROJECTION) {
                projectionEntries.putIfAbsent(new VisibilityKey(null, item.id(), true),
                        Map.entry(new ProductUse(null, item.id(), item.name(), true), VisibilityOwnership.NONE));
            }
        }
        if (input.targetKind() == TargetKind.COMPONENT) {
            for (var entry : projectionEntries.values()) {
                var projectionId = entry.getKey().id();
                var projectionDomain = entry.getKey().domainId() != null ? entry.getKey().domainId() : input.domainId();
                if (projectionDomain != null || input.allDomains()) {
                    for (var panelRow : store.referring(new UsedByInput(projectionDomain, TargetKind.PROJECTION,
                            projectionId, input.allDomains()))) {
                        if (panelRow.kind() == Kind.PANEL) {
                            panelEntries.putIfAbsent(new VisibilityKey(panelRow.domainId(), panelRow.id(), false),
                                    Map.entry(new ProductUse(panelRow.domainId(), panelRow.id(), panelRow.name(), false),
                                            VisibilityOwnership.of(panelRow)));
                        }
                    }
                }
                for (var item : builtins.findReferencing(TargetKind.PROJECTION, projectionId)) {
                    if (item.kind() == Kind.PANEL) {
                        panelEntries.putIfAbsent(new VisibilityKey(null, item.id(), true),
                                Map.entry(new ProductUse(null, item.id(), item.name(), true), VisibilityOwnership.NONE));
                    }
                }
            }
        }

        var ranges = new EnumMap<AuthorizationTypes.Kind, ObjectVisibilityRange>(AuthorizationTypes.Kind.class);
        var panels = new ArrayList<ProductUse>();
        int hiddenPanels = 0;
        for (var entry : panelEntries.values()) {
            var item = entry.getKey();
            if (visibleTo(subject, ranges, AuthorizationTypes.Kind.PANEL, item.id(), entry.getValue())) {
                panels.add(item);
            } else {
                hiddenPanels++;
            }
        }
        var projections = new ArrayList<ProductUse>();
        int hiddenProjections = 0;
        for (var entry : projectionEntries.values()) {
            var item = entry.getKey();
            if (visibleTo(subject, ranges, AuthorizationTypes.Kind.PROJECTION, item.id(), entry.getValue())) {
                projections.add(item);
            } else {
                hiddenProjections++;
            }
        }
        var components = new ArrayList<ComponentUse>();
        int hiddenComponents = 0;
        for (var entry : componentEntries.values()) {
            var item = entry.getKey();
            if (visibleTo(subject, ranges, AuthorizationTypes.Kind.COMPONENT, item.id(), entry.getValue())) {
                components.add(item);
            } else {
                hiddenComponents++;
            }
        }
        var agents = new ArrayList<AgentUse>();
        int hiddenAgents = 0;
        for (var entry : agentEntries.values()) {
            var item = entry.getKey();
            if (visibleTo(subject, ranges, AuthorizationTypes.Kind.AGENT, item.id(), entry.getValue())) {
                agents.add(item);
            } else {
                hiddenAgents++;
            }
        }
        return new UsedBy(apps, frames, panels, projections, details, components, agents,
                new HiddenCounts(hiddenPanels, hiddenProjections, hiddenComponents, hiddenAgents));
    }

    private boolean visibleTo(SubjectContext subject, Map<AuthorizationTypes.Kind, ObjectVisibilityRange> ranges,
            AuthorizationTypes.Kind kind, String id, VisibilityOwnership ownership) {
        if (subject == null) return true;
        var range = ranges.computeIfAbsent(kind, k -> useRange(authorization, subject, k));
        return range != null && range.admits(id, ownership.ownerId().isEmpty() ? null : ownership.ownerId(), ownership.coauthorIds());
    }

    private static boolean isSelfReference(UsedByInput input, StoredRecord source) {
        return source.kind().name().equals(input.targetKind().name())
                && source.id().equals(input.targetId())
                && (!input.allDomains() || Objects.equals(source.domainId(), input.domainId()));
    }

    static boolean sharedPublication(FirstPublication publication) {
        return publication != null && !"private".equals(publication.access());
    }

    private static void requireCustomId(Key key) {
        if (key.kind().sharedIdSpace() && key.id().startsWith(BUILTIN_PREFIX)) throw idConflict(key);
        if (key.kind().sharedIdSpace() && key.kind() != Kind.COMPONENT
                && ComponentReferences.isDomainPackageComponentId(key.id())) {
            throw idConflict(key);
        }
        if (key.kind() == Kind.COMPONENT && ComponentReferences.isPlatformComponent(key.id())) {
            throw idConflict(key);
        }
    }

    private void requireStandaloneComponentWrite(Key key, com.fasterxml.jackson.databind.JsonNode definition) {
        if (key.kind() != Kind.COMPONENT) return;
        boolean packageDefinition = definition != null && "domain-package".equals(definition.path("delivery").asText());
        if (packageDefinition || componentPackageManaged(key)) {
            throw new Conflict(HttpStatus.CONFLICT, "COMPONENT_PACKAGE_MANAGED",
                    "Domain package component must be updated or deleted as a whole package: " + key.id(), null);
        }
    }

    private boolean componentPackageManaged(Key key) {
        return ComponentReferences.isDomainPackageComponentId(key.id())
                || store.isDomainComponentPackageMember(key.domainId(), key.id());
    }

    static AuthorizationTypes.OwnerFacts authorizationFacts(StoredRecord row) {
        var state = "DRAFT".equalsIgnoreCase(row.status())
                ? AuthorizationTypes.DefinitionState.DRAFT : AuthorizationTypes.DefinitionState.PUBLISHED;
        return new AuthorizationTypes.OwnerFacts(row.ownerId(), state, row.effectiveCoauthorIds(), "personal".equals(row.scope()));
    }

    private static Conflict idConflict(Key key) {
        return new Conflict(HttpStatus.CONFLICT, "ID_CONFLICT", "Product ID is reserved or already in use: " + key.id(), null);
    }

    private static Conflict revisionConflict(Key key) {
        return new Conflict(HttpStatus.CONFLICT, "REVISION_CONFLICT", "Product revision has changed: " + key.id(), null);
    }

    private AuthorizationService.Decision edit(SubjectContext subject, StoredRecord row, UUID installationId) {
        return authorization.decideEdit(subject, authorizationTarget(row.key()), authorizationFacts(row), installationId);
    }

    private static AuthorizationTypes.Kind authorizationKind(Kind kind) {
        return AuthorizationTypes.Kind.valueOf(kind.name());
    }

    private static AuthorizationTypes.ObjectTarget authorizationTarget(Key key) {
        return new AuthorizationTypes.ObjectTarget(key.domainId(), authorizationKind(key.kind()), key.id());
    }

    private static void requireAllowed(AuthorizationService.Decision decision) {
        if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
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

    public static final class Conflict extends RuntimeException {
        final HttpStatus status;
        final String code;
        final UsedBy usedBy;

        Conflict(HttpStatus status, String code, String message, UsedBy usedBy) {
            super(message);
            this.status = status;
            this.code = code;
            this.usedBy = usedBy;
        }

        public HttpStatus status() { return status; }

        public Map<String, Object> body() {
            return usedBy == null ? Map.of("code", code, "message", getMessage())
                    : Map.of("code", code, "message", getMessage(), "usedBy", usedBy);
        }
    }
}
