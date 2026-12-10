package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.panelreads.OntologyNeighborScope;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationAccessInspector;
import io.ontomato.dataengine.service.authorization.AuthorizationAccessInspector.InspectRequest;
import io.ontomato.dataengine.service.authorization.AuthorizationAccessInspector.InspectResult;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.PolicyEntryRoots;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.stream.Collectors;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.Map;
import org.springframework.context.annotation.Bean;
import org.springframework.http.HttpStatus;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
@RequestMapping("/authorization/policies")
public class AuthorizationPolicyGovernanceController {
    public record EntryRootsRequest(String policyId, Set<String> entryIds) {}
    public record GrantItem(Kind kind, String id, Verb verb, GrantScope scope) {}
    public record GrantEntriesRequest(String policyId, List<String> entryIds, List<GrantItem> acceptedObjects) {}
    public record GrantEntriesResult(String policyId, int grantedEntryCount, int grantedObjectCount) {}
    public record RevokeEntriesResult(String policyId, int revokedEntryCount, int revokedObjectCount) {}
    public record PolicyRequest(String policyId) {}
    public record PendingItem(long id, String source, String changeKey, String actorId, String entryId,
                              Kind kind, String targetId, Verb verb, GrantScope scope) {}
    public record PendingResult(String policyId, boolean canManage, Set<String> targetPolicyRoleIds,
                                List<PendingItem> items) {}
    public record Resolution(Long id, Boolean confirm, GrantScope scope) {}
    public record ResolvePendingRequest(String policyId, List<Resolution> resolutions) {}
    public record ResolvePendingResult(String policyId, int resolvedCount) {}
    public record PolicyGrantFact(String policyId, Kind targetKind, String targetKey, Verb verb, GrantScope scope,
                                  String levelLabel, String scopeLabel) {}
    public record GraphFacts(List<PolicyRef> rolePolicies, String domainPolicyId,
                             Map<String, String> policyNames, Map<String, String> roleNames,
                             Map<String, String> kindLabels, Map<String, String> verbLabels,
                             Map<String, String> scopeLabels, String domainWideLabel,
                             List<ApplicationCatalog.VisibleEntry> entries,
                             List<PolicyGrantFact> policyGrants) {}
    public record ProductGraphGrant(String policyId, Kind targetKind, String targetKey, Verb verb,
                                    String levelLabel) {}
    public record ProductGraphAuthorization(List<PolicyRef> rolePolicies,
                                            String domainPolicyId,
                                            Map<String, String> policyNames,
                                            Map<String, String> roleNames,
                                            Map<String, Set<String>> domainSharedByKind,
                                            String domainWideLabel,
                                            List<ApplicationCatalog.VisibleEntry> entries,
                                            List<ProductGraphGrant> policyGrants) {}

    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final AuthorizationAccessInspector inspector;
    private final ApplicationCatalog catalog;
    private final JdbcAuthorizationStore store;
    private final PolicyEntryRoots entryRoots;
    private final WorkflowDao workflows;
    private final TaskStore triggers;

    public AuthorizationPolicyGovernanceController(WorkbenchServiceAuthentication workbench, SaTokenIdentityService identity,
            AuthorizationService authorization, AuthorizationPolicies policies, AuthorizationAccessInspector inspector,
            ApplicationCatalog catalog, JdbcAuthorizationStore store, PolicyEntryRoots entryRoots,
            WorkflowDao workflows, TaskStore triggers) {
        this.workbench = workbench;
        this.identity = identity;
        this.authorization = authorization;
        this.policies = policies;
        this.inspector = inspector;
        this.catalog = catalog;
        this.store = store;
        this.entryRoots = entryRoots;
        this.workflows = workflows;
        this.triggers = triggers;
    }

    @PostMapping("/entry-roots")
    public PolicyEntryRoots.EntryRootsResult entryRoots(HttpServletRequest request, @RequestBody EntryRootsRequest input, Locale locale) {
        var ctx = authorization.resolveSubject(actor(request));
        return entryRoots.read(ctx, input.policyId(),
                input.entryIds() == null ? Set.of() : input.entryIds(), locale);
    }

    @PostMapping("/entries:grant")
    public GrantEntriesResult grantEntries(HttpServletRequest request, @RequestBody GrantEntriesRequest input) {
        var ctx = authorization.resolveSubject(actor(request));
        var copy = copy(request);
        var policyId = requirePolicyId(input.policyId(), copy);
        if (input.entryIds() == null || input.acceptedObjects() == null)
            throw badRequest(copy.get("panels.governance.policy.error.grantInputsRequired"));

        var domainId = ctx.identity().domainId();
        var entries = input.entryIds().stream().map(id -> {
            if (blank(id)) throw badRequest(copy.get("panels.governance.policy.error.entryIdRequired"));
            return new ObjectTarget(domainId, Kind.ENTRY, id);
        }).distinct().toList();
        var grants = input.acceptedObjects().stream().map(item -> {
            if (item == null || item.kind() == null || item.kind() == Kind.ENTRY || item.verb() == null || item.id() == null)
                throw badRequest(copy.get("panels.governance.policy.error.acceptedObjectRequired"));
            return new ObjectGrant(policyId, new ObjectTarget(domainId, item.kind(), item.id()), item.verb(), item.scope());
        }).distinct().toList();
        policies.grantEntries(ctx, policyId, entries, grants, copy);
        return new GrantEntriesResult(policyId, entries.size(), grants.size());
    }

    @Transactional
    @PostMapping("/entries:revoke")
    public RevokeEntriesResult revokeEntries(HttpServletRequest request, @RequestBody GrantEntriesRequest input) {
        var ctx = authorization.resolveSubject(actor(request));
        var copy = copy(request);
        var policyId = requirePolicyId(input.policyId(), copy);
        if (input.entryIds() == null || input.acceptedObjects() == null)
            throw badRequest(copy.get("panels.governance.policy.error.revokeInputsRequired"));

        var domainId = ctx.identity().domainId();
        var entries = input.entryIds().stream().map(id -> {
            if (blank(id)) throw badRequest(copy.get("panels.governance.policy.error.entryIdRequired"));
            return new ObjectTarget(domainId, Kind.ENTRY, id);
        }).distinct().toList();
        var grants = input.acceptedObjects().stream().map(item -> {
            if (item == null || item.kind() == null || item.kind() == Kind.ENTRY || item.verb() == null || item.id() == null)
                throw badRequest(copy.get("panels.governance.policy.error.removedObjectRequired"));
            return new ObjectGrant(policyId, new ObjectTarget(domainId, item.kind(), item.id()), item.verb(), item.scope());
        }).distinct().toList();
        policies.revokeEntries(ctx, policyId, entries, grants, copy);
        return new RevokeEntriesResult(policyId, entries.size(), grants.size());
    }

    @PostMapping("/pending:list")
    public PendingResult listPending(HttpServletRequest request, @RequestBody PolicyRequest input) {
        var ctx = authorization.resolveSubject(actor(request));
        var copy = copy(request);
        var policyId = requirePolicyId(input.policyId(), copy);
        var items = policies.listPending(ctx, policyId).stream().map(item -> {
            var grant = item.grant();
            return new PendingItem(item.id(), item.source(), item.changeKey(), item.actorId(),
                    item.entry() == null ? null : item.entry().id(), grant.target().kind(), grant.target().id(),
                    grant.verb(), grant.scope());
        }).toList();
        var roles = policies.policyRoleIds(ctx, policyId);
        var canManage = authorization.decide(ctx, new Management(AuthorizationPolicies.CHANGE)).allowed();
        return new PendingResult(policyId, canManage, roles, items);
    }

    @Transactional
    @PostMapping("/pending:resolve")
    public ResolvePendingResult resolvePending(HttpServletRequest request, @RequestBody ResolvePendingRequest input) {
        var ctx = authorization.resolveSubject(actor(request));
        var copy = copy(request);
        var policyId = requirePolicyId(input.policyId(), copy);
        if (input.resolutions() == null || input.resolutions().isEmpty())
            throw badRequest(copy.get("panels.governance.policy.error.pendingResolutionRequired"));
        for (var resolution : input.resolutions()) {
            if (resolution == null || resolution.id() == null || resolution.id() <= 0 || resolution.confirm() == null)
                throw badRequest(copy.get("panels.governance.policy.error.pendingResolutionInvalid"));
        }
        for (var resolution : input.resolutions()) {
            policies.resolvePending(ctx, policyId, resolution.id(), resolution.confirm(), resolution.scope(), copy);
        }
        return new ResolvePendingResult(policyId, input.resolutions().size());
    }

    @PostMapping("/access:inspect")
    public InspectResult inspectAccess(HttpServletRequest request, @RequestBody InspectRequest input) {
        return inspector.inspectAccess(authorization.resolveSubject(actor(request)), input, copy(request));
    }

    public record RegistrationTarget(Kind kind, String key) {}
    public record RegistrationRequest(List<RegistrationTarget> targets) {}

    @ManagementEndpoint(AuthorizationPolicies.READ)
    @PostMapping("/registered-targets/check")
    public R<Set<RegistrationTarget>> registeredTargets(@RequestBody RegistrationRequest input) {
        if (input.targets() == null || input.targets().stream()
                .anyMatch(target -> target == null || target.kind() == null || blank(target.key())))
            throw badRequest("Each target requires a kind and a stable key");
        var keysByKind = input.targets().stream().collect(Collectors.groupingBy(RegistrationTarget::kind,
                Collectors.mapping(RegistrationTarget::key, Collectors.toSet())));
        var domainId = identity.getCurrentUser().getDomainId();
        var matches = new java.util.LinkedHashSet<RegistrationTarget>();
        for (Map.Entry<Kind, Set<String>> group : keysByKind.entrySet()) {
            var keys = group.getValue();
            var registered = switch (group.getKey()) {
                case ENTRY -> catalog.registeredEntryIds(domainId, keys);
                case APPLICATION -> catalog.registeredApplicationIds(domainId, keys);
                case WORKFLOW -> workflows.queryList(null, domainId).stream().map(Workflow::getId)
                        .filter(keys::contains).collect(Collectors.toSet());
                case TRIGGER -> triggers.registeredIds(domainId, keys);
                case AGENT -> keys.contains(OntologyAgentStore.RETRIEVER) ? Set.of(OntologyAgentStore.RETRIEVER) : Set.<String>of();
                default -> throw badRequest("This runtime does not own registrations for " + group.getKey());
            };
            registered.forEach(key -> matches.add(new RegistrationTarget(group.getKey(), key)));
        }
        return R.ok(matches);
    }

    @PostMapping("/graph-facts")
    public GraphFacts graphFacts(HttpServletRequest request) {
        var domainId = actor(request).domainId();
        var copy = copy(request);
        var vocab = ObjectPermissionVocabulary.describe(copy);
        var policyGrants = unifiedPolicyGrantFacts(store.domainObjectGrants(domainId), copy);
        return new GraphFacts(store.domainRolePolicies(domainId), store.domainPolicy(domainId).policyId(),
                store.domainObjectPolicyNames(domainId), store.domainRoleNames(domainId),
                vocab.kindLabels(), vocab.verbLabels(), vocab.scopeLabels(),
                copy.get("objectPerm.domainWide"),
                catalog.visibleEntries(identity.getCurrentUser()), policyGrants);
    }

    /**
     * Projects raw stored grant rows onto unified owner graph facts: highest recognized tier per
     * ladder object, action execute scopes and edit, ignoring unrecognized legacy rows.
     */
    static List<PolicyGrantFact> unifiedPolicyGrantFacts(List<ObjectGrant> rawGrants, GovernancePanelCopy copy) {
        record Key(String policyId, Kind kind, String targetId) {}
        var grouped = new java.util.LinkedHashMap<Key, java.util.List<ObjectGrant>>();
        for (var grant : rawGrants) {
            var kind = grant.target().kind();
            if (!ObjectPermissionVocabulary.validGrantVerb(kind, grant.verb())) continue;
            grouped.computeIfAbsent(new Key(grant.policyId(), kind, grant.target().id()), ignored -> new java.util.ArrayList<>())
                    .add(grant);
        }
        var facts = new java.util.ArrayList<PolicyGrantFact>(grouped.size());
        for (var entry : grouped.entrySet()) {
            var key = entry.getKey();
            var grants = entry.getValue();
            if (key.kind() == Kind.ENTRY) {
                if (grants.stream().anyMatch(g -> g.verb() == Verb.ENTER)) {
                    facts.add(policyGrantFact(new ObjectGrant(key.policyId(), new ObjectTarget("", Kind.ENTRY, key.targetId()), Verb.ENTER, null), copy));
                }
                continue;
            }
            if (key.kind() == Kind.ACTION) {
                if (grants.stream().anyMatch(g -> g.verb() == Verb.EDIT)) {
                    facts.add(policyGrantFact(new ObjectGrant(key.policyId(), new ObjectTarget("", Kind.ACTION, key.targetId()), Verb.EDIT, null), copy));
                }
                for (var g : grants) {
                    if (g.verb() == Verb.EXECUTE && g.scope() != null) {
                        facts.add(policyGrantFact(g, copy));
                    }
                }
                if (grants.stream().anyMatch(g -> g.verb() == Verb.CREATE)) {
                    facts.add(policyGrantFact(new ObjectGrant(key.policyId(), new ObjectTarget("", Kind.ACTION, key.targetId()), Verb.CREATE, null), copy));
                }
                continue;
            }
            var verbs = grants.stream().map(ObjectGrant::verb).collect(Collectors.toSet());
            var highest = ObjectPermissionVocabulary.highestLevel(key.kind(), verbs);
            if (highest != null) {
                facts.add(policyGrantFact(new ObjectGrant(key.policyId(), new ObjectTarget("", key.kind(), key.targetId()), highest, null), copy));
            }
            if (verbs.contains(Verb.CREATE)) {
                facts.add(policyGrantFact(new ObjectGrant(key.policyId(), new ObjectTarget("", key.kind(), key.targetId()), Verb.CREATE, null), copy));
            }
        }
        return facts;
    }

    static PolicyGrantFact policyGrantFact(ObjectGrant grant, GovernancePanelCopy copy) {
        String levelLabel = ObjectPermissionVocabulary.grantLevelLabel(
                grant.target().kind(), Set.of(grant.verb()),
                grant.scope() == null ? List.of() : List.of(grant.scope()), copy);
        String scopeLabel = grant.scope() == null ? null : ObjectPermissionVocabulary.scopeLabel(grant.scope(), copy);
        return new PolicyGrantFact(grant.policyId(), grant.target().kind(), grant.target().id(),
                grant.verb(), grant.scope(), levelLabel, scopeLabel);
    }

    @Bean
    WorkbenchPanelRead ontologyPolicyEntryGrants() {
        // The batch verifies the service and ordinary domain member, as graphFacts does.
        return new WorkbenchPanelRead("platform:OntologyType", "permission-policy.can-enter-application", (subject, parameters) -> {
            var scope = OntologyNeighborScope.parse(parameters, "platform:PermissionPolicy", "platform:Application");
            var domain = subject.identity().domainId();
            var copy = GovernancePanelCopy.of(org.springframework.context.i18n.LocaleContextHolder.getLocale().toLanguageTag());
            var grants = scope.outgoing() ? store.policyEntryGrants(domain, scope.centerId())
                    : store.applicationEntryGrants(domain, scope.centerId());
            return unifiedPolicyGrantFacts(grants, copy);
        });
    }

    @Bean
    WorkbenchPanelRead ontologyPolicyActionGrants() {
        // The batch verifies the service and ordinary domain member, as graphFacts does.
        return new WorkbenchPanelRead("platform:OntologyType", "permission-policy.can-execute-action", (subject, parameters) -> {
            var scope = OntologyNeighborScope.parse(parameters, "platform:PermissionPolicy", "platform:Action");
            var domain = subject.identity().domainId();
            var copy = GovernancePanelCopy.of(org.springframework.context.i18n.LocaleContextHolder.getLocale().toLanguageTag());
            var grants = scope.outgoing() ? store.policyActionGrants(domain, scope.centerId())
                    : store.actionPolicyGrants(domain, scope.centerId());
            return unifiedPolicyGrantFacts(grants, copy);
        });
    }

    record EntryGrantApplicationNames(List<JSONObject> applications, Set<String> shared) {}

    @Bean
    WorkbenchPanelRead ontologyEntryGrantApplicationNames() {
        return new WorkbenchPanelRead("platform:OntologyType", "entryGrantApplicationNames", (subject, parameters) -> {
            var scope = OntologyNeighborScope.parse(parameters, "platform:PermissionPolicy", "platform:Application");
            if (!scope.outgoing()) throw badRequest("Expected a permission policy center");
            var ids = store.policyEntryGrants(subject.identity().domainId(), scope.centerId()).stream()
                .map(grant -> grant.target().id().split("/", 2)[0]).filter(id -> !id.isEmpty()).collect(Collectors.toSet());
            var applications = catalog.ontologyApplicationNames(subject, ids);
            var visibleIds = applications.stream().map(app -> app.getString("id")).collect(Collectors.toSet());
            var shared = visibleIds.isEmpty() ? Set.<String>of()
                    : domainSharedApplications(subject.identity().domainId(), catalog.visibleEntries(subject, visibleIds));
            return new EntryGrantApplicationNames(applications, shared);
        });
    }

    public record PolicyCreateKind(String policyId, Kind targetKind) {}

    @Bean
    WorkbenchPanelRead policyInstanceCreateKinds() {
        // The batch verifies the service and ordinary domain member, as the graph endpoint does.
        return new WorkbenchPanelRead("platform:PermissionPolicy", "instanceCreateKinds", (subject, parameters) -> {
            if (!(parameters.get("targetKinds") instanceof List<?> requested) || requested.isEmpty())
                throw badRequest("Expected CREATE target kinds");
            var kinds = Arrays.stream(Kind.values()).filter(kind -> requested.contains(kind.name())).collect(Collectors.toSet());
            if (kinds.size() != requested.size()) throw badRequest("Invalid CREATE target kinds");
            kinds.forEach(AuthorizationPolicies::requireCreateDecision);
            return store.domainObjectGrants(subject.identity().domainId()).stream()
                .filter(grant -> grant.verb() == Verb.CREATE && kinds.contains(grant.target().kind()))
                .map(grant -> new PolicyCreateKind(grant.policyId(), grant.target().kind())).distinct().toList();
        });
    }

    public ProductGraphAuthorization productGraphAuthorization(SubjectContext subject,
            List<ApplicationCatalog.ProductGraphCandidate> directoryCandidates) {
        // The registered read boundary verifies the service, ordinary viewer and placement.
        var domain = subject.identity().domainId();
        var copy = GovernancePanelCopy.of(org.springframework.context.i18n.LocaleContextHolder.getLocale().toLanguageTag());
        String domainPolicyId = store.domainPolicy(domain).policyId();
        var domainGrants = store.domainObjectGrants(domain);
        var domainSharedByKind = new java.util.LinkedHashMap<String, Set<String>>();
        for (var grant : domainGrants) {
            var kind = grant.target().kind();
            if (!domainPolicyId.equals(grant.policyId()) || grant.verb() == Verb.CREATE) continue;
            if (!ObjectPermissionVocabulary.supportsDomainWide(kind)) continue;
            boolean validDomainGrant = kind == Kind.ACTION
                    ? grant.verb() == Verb.EXECUTE && grant.scope() != null
                    : ObjectPermissionVocabulary.highestLevel(kind, List.of(grant.verb())) != null;
            if (!validDomainGrant) continue;
            domainSharedByKind.computeIfAbsent(kind.name(), ignored -> new LinkedHashSet<>())
                    .add(grant.target().id());
        }
        var candidates = directoryCandidates.stream().filter(ApplicationCatalog.ProductGraphCandidate::canMaintain).toList();
        if (candidates.isEmpty()) {
            return new ProductGraphAuthorization(List.of(), domainPolicyId, Map.of(), Map.of(),
                    domainSharedByKind, copy.get("objectPerm.domainWide"), List.of(), List.of());
        }
        var appIds = candidates.stream().map(ApplicationCatalog.ProductGraphCandidate::id).collect(Collectors.toSet());
        var entries = candidates.stream().flatMap(candidate -> candidate.maintainableEntries().stream()).toList();
        var entryIds = entries.stream().map(ApplicationCatalog.VisibleEntry::id).collect(Collectors.toSet());
        var relevantRaw = domainGrants.stream().filter(grant -> {
            var target = grant.target();
            return (target.kind() == Kind.APPLICATION && grant.verb() == Verb.EDIT && appIds.contains(target.id()))
                || (target.kind() == Kind.ENTRY && grant.verb() == Verb.ENTER && entryIds.contains(target.id()));
        }).toList();
        var grants = unifiedPolicyGrantFacts(relevantRaw, copy).stream()
                .map(fact -> new ProductGraphGrant(fact.policyId(), fact.targetKind(), fact.targetKey(), fact.verb(), fact.levelLabel()))
                .toList();
        var policyIds = grants.stream().map(ProductGraphGrant::policyId).collect(Collectors.toSet());
        var roles = store.domainRolePolicies(domain).stream()
            .filter(role -> role.kind() == PolicyKind.OBJECT && policyIds.contains(role.policyId())).toList();
        var grantedEntries = grants.stream().filter(grant -> grant.targetKind() == Kind.ENTRY)
            .map(ProductGraphGrant::targetKey).collect(Collectors.toSet());
        return new ProductGraphAuthorization(roles, domainPolicyId,
                store.domainObjectPolicyNames(domain), store.domainRoleNames(domain),
                domainSharedByKind, copy.get("objectPerm.domainWide"),
                entries.stream().filter(entry -> grantedEntries.contains(entry.id())).toList(), grants);
    }

    @Bean
    WorkbenchPanelRead ontologyDomainSharedApplications() {
        return new WorkbenchPanelRead("platform:Application", "ontologyDomainShared", (subject, parameters) -> {
            var domain = subject.identity().domainId();
            var entries = parameters.containsKey("ids")
                    ? catalog.visibleEntries(subject, ontologyEndpointIds(parameters.get("ids")))
                    : catalog.visibleEntries(subject);
            return domainSharedApplications(domain, entries);
        });
    }

    private Set<String> domainSharedApplications(String domain, List<ApplicationCatalog.VisibleEntry> entries) {
        var domainPolicy = Set.of(store.domainPolicy(domain).policyId());
        var shared = new LinkedHashSet<String>();
        for (var entry : entries) {
            if (!shared.contains(entry.applicationId()) && !store.objectGrants(
                new ObjectTarget(domain, Kind.ENTRY, entry.id()), Verb.ENTER, domainPolicy).isEmpty()) {
                shared.add(entry.applicationId());
            }
        }
        return shared;
    }

    @Bean
    WorkbenchPanelRead ontologyDomainSharedProducts() {
        return new WorkbenchPanelRead("platform:OntologyType", "domainSharedUse", (subject, parameters) -> {
            if (!(parameters.get("kind") instanceof String rawKind) || rawKind.isBlank())
                throw badRequest("Expected a valid object kind");
            Kind kind;
            try {
                kind = Kind.valueOf(rawKind);
            } catch (IllegalArgumentException ex) {
                throw badRequest("Unknown object kind: " + rawKind);
            }
            if (!ObjectPermissionVocabulary.supportsDomainWide(kind)) {
                return Set.of();
            }
            var domain = subject.identity().domainId();
            var policy = store.domainPolicy(domain).policyId();
            var verb = kind == Kind.ACTION ? Verb.EXECUTE : Verb.USE;
            if (parameters.containsKey("ids")) {
                var requestedIds = ontologyEndpointIds(parameters.get("ids"));
                return store.objectGrantsForTargets(domain, kind, requestedIds, Set.of(policy)).stream()
                        .filter(grant -> grant.verb() == verb)
                        .map(grant -> grant.target().id())
                        .collect(Collectors.toSet());
            }
            return store.objectKeysByVerb(domain, kind, Set.of(verb), Set.of(policy))
                    .getOrDefault(verb, Set.of());
        });
    }

    private static Set<String> ontologyEndpointIds(Object raw) {
        if (!(raw instanceof List<?> ids) || ids.isEmpty()
                || ids.stream().anyMatch(id -> !(id instanceof String key) || key.isBlank()))
            throw badRequest("Expected nonempty ontology endpoint IDs");
        return ids.stream().map(String.class::cast).collect(Collectors.toSet());
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    public void malformedBody() {}

    private VerifiedIdentity actor(HttpServletRequest request) {
        workbench.authenticate(request);
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null)
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Normal user authentication is required.");
        var user = identity.getCurrentUser();
        if (user == null || !user.isEnable() || blank(user.getId()) || blank(user.getDomainId()))
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "An active user in a domain is required.");
        return new VerifiedIdentity(user.getDomainId(), identity.workbenchSubjectId(user), CredentialLimit.UNRESTRICTED);
    }

    private static GovernancePanelCopy copy(HttpServletRequest request) {
        return GovernancePanelCopy.of(request.getHeader(ControllerConst.LANG_HEADER_KEY));
    }

    private static String requirePolicyId(String policyId, GovernancePanelCopy copy) {
        if (blank(policyId)) throw badRequest(copy.get("panels.governance.policy.error.policyIdRequired"));
        return policyId;
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }

    private static ResponseStatusException badRequest(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }
}
