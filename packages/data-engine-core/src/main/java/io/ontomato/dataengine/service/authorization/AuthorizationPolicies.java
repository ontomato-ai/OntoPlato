package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.config.PlatformRefusalException;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Consumer;
import java.util.function.Supplier;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Lazy;
import org.springframework.http.HttpStatus;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class AuthorizationPolicies {
    public enum Audience { self, domain, policy }

    public record Selection(Audience kind, String policyId) {
        public static final Selection SELF = new Selection(Audience.self, null);

        public Selection {
            if (kind == null || (kind != Audience.policy ? policyId != null
                    : policyId == null || policyId.isBlank()))
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Select self, domain, or supply the target policy id for policy.");
        }
    }

    public static final String READ = "authorization.policies.read";
    public static final String CHANGE = "authorization.policies.change";
    private static final Set<Kind> FIRST_PUBLICATION_KINDS = Set.of(Kind.PANEL, Kind.PROJECTION, Kind.COMPONENT,
            Kind.METRIC, Kind.READ_FUNCTION, Kind.AGENT);

    public record ObjectPolicyCandidate(String id, String name) {}
    public record FirstPublicationOption(Audience kind, String label, String description, boolean disabled, String disabledReason) {}
    public record FirstPublicationOptions(
            Audience defaultKind,
            String fieldLabel,
            String fieldHelp,
            String policyFieldLabel,
            String noPoliciesHelp,
            boolean canSelectPolicy,
            List<FirstPublicationOption> options,
            List<ObjectPolicyCandidate> policies) {}

    private final JdbcAuthorizationStore store;
    private final ManagementOperations operations;
    private final AuthorizationService authorization;
    private final ActionDao actions;
    private final AdminService admin;
    @Autowired
    @Lazy
    @Qualifier("requestMappingHandlerMapping")
    private RequestMappingHandlerMapping mappings;

    public AuthorizationPolicies(JdbcAuthorizationStore store,
            ManagementOperations operations, AuthorizationService authorization,
            ActionDao actions, AdminService admin) {
        this.store = store;
        this.operations = operations;
        this.authorization = authorization;
        this.actions = actions;
        this.admin = admin;
    }

    @org.springframework.stereotype.Component
    static final class Operations implements ManagementOperations.Contributor {
        @Override
        public List<ManagementOperations.Operation> managementOperations() {
            return List.of(new ManagementOperations.Operation(READ, "Read authorization policies", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation(CHANGE, "Change authorization policies", ManagementOperations.Access.CHANGE));
        }
    }

    public void grantObject(SubjectContext ctx, ObjectGrant grant) {
        requireManagement(ctx, CHANGE);
        if (!ctx.identity().domainId().equals(grant.target().domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        requireObjectGrantShape(grant);
        validateTarget(grant, GovernancePanelCopy.of("en"));
        store.grantObject(grant);
    }

    public void revokeObject(SubjectContext ctx, ObjectGrant grant) {
        requireManagement(ctx, CHANGE);
        if (!ctx.identity().domainId().equals(grant.target().domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        store.revokeObject(grant);
    }

    /** Non-reserved entry-and-object policies in the domain that may receive object grants. */
    public List<ObjectPolicyCandidate> objectPolicyCandidates(String domainId) {
        return store.objectPolicyCandidates(domainId);
    }

    /** Owner-authored first-publication audience options and labels for the six supported object kinds. */
    public FirstPublicationOptions firstPublicationOptions(SubjectContext ctx, GovernancePanelCopy copy) {
        boolean canSelectPolicy = canManagePolicies(ctx);
        List<ObjectPolicyCandidate> candidates = canSelectPolicy
                ? objectPolicyCandidates(ctx.identity().domainId())
                : List.of();
        var options = new ArrayList<FirstPublicationOption>();
        options.add(new FirstPublicationOption(
                Audience.self,
                copy.get("firstPublication.option.self"),
                copy.get("firstPublication.option.self.desc"),
                false,
                null));
        options.add(new FirstPublicationOption(
                Audience.domain,
                copy.get("firstPublication.option.domain"),
                copy.get("firstPublication.option.domain.desc"),
                false,
                null));
        if (canSelectPolicy) {
            boolean noPolicies = candidates.isEmpty();
            options.add(new FirstPublicationOption(
                    Audience.policy,
                    copy.get("firstPublication.option.policy"),
                    copy.get("firstPublication.option.policy.desc"),
                    noPolicies,
                    noPolicies ? copy.get("firstPublication.noPolicies") : null));
        }
        return new FirstPublicationOptions(
                Audience.self,
                copy.get("firstPublication.field.label"),
                copy.get("firstPublication.field.help"),
                copy.get("firstPublication.policy.label"),
                copy.get("firstPublication.noPolicies"),
                canSelectPolicy,
                List.copyOf(options),
                candidates);
    }

    public void grantUse(SubjectContext subject, ObjectTarget target, Selection selection) {
        applyFirstPublication(subject, target, selection == null ? Selection.SELF : selection);
    }

    /** Grant domain-wide USE on a platform-published capability (such as generated workflow queries). */
    public void grantDomainUse(ObjectTarget target) {
        if (!FIRST_PUBLICATION_KINDS.contains(target.kind()))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "This object kind has no initial use grant.");
        store.grantObject(new ObjectGrant(store.domainPolicy(target.domainId()).policyId(), target, Verb.USE, null));
    }

    public void validateFirstPublication(SubjectContext ctx, Selection selection) {
        if (selection == null || selection.kind() != Audience.policy) return;
        requireManagement(ctx, CHANGE);
        String policyId = selection.policyId();
        boolean eligible = objectPolicyCandidates(ctx.identity().domainId()).stream()
                .anyMatch(candidate -> policyId.equals(candidate.id()));
        if (!eligible) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "Selected policy does not exist or cannot receive object grants in this domain.");
        }
    }

    private boolean applyFirstPublication(SubjectContext ctx, ObjectTarget target, Selection selection) {
        if (!FIRST_PUBLICATION_KINDS.contains(target.kind()))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "This object kind has no initial use grant.");
        if (!ctx.identity().domainId().equals(target.domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        Selection effective = selection == null ? Selection.SELF : selection;
        if (effective.kind() == Audience.self) {
            return false;
        }
        if (effective.kind() == Audience.domain) {
            store.grantObject(new ObjectGrant(store.domainPolicy(target.domainId()).policyId(), target, Verb.USE, null));
            return true;
        }
        validateFirstPublication(ctx, effective);
        store.grantObject(new ObjectGrant(effective.policyId(), target, Verb.USE, null));
        return true;
    }

    public boolean canReadPolicies(SubjectContext ctx) {
        return authorization.decide(ctx, new Management(READ)).allowed();
    }

    public boolean canManagePolicies(SubjectContext ctx) {
        return authorization.decide(ctx, new Management(CHANGE)).allowed();
    }

    public record ProductRecordAccess(boolean editable, Boolean shared) {}

    public ProductRecordAccess productRecordAccess(SubjectContext ctx, ObjectTarget target, OwnerFacts facts, boolean details) {
        requireDomainObject(target, facts);
        if (target.kind() != Kind.PANEL && target.kind() != Kind.PROJECTION && target.kind() != Kind.COMPONENT)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a registered product definition.");
        requireObjectDecision(target.kind(), target.id(), Verb.USE);
        requireObjectDecision(target.kind(), target.id(), Verb.EDIT);
        var readVerb = target.kind() == Kind.PANEL ? Verb.VIEW : Verb.USE;
        var read = authorization.decide(ctx, new ObjectAccess(target, readVerb, facts));
        if (!read.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, read.code(), read.reason(), read.params());
        var edit = authorization.decide(ctx, new ObjectAccess(target, Verb.EDIT, facts));
        return new ProductRecordAccess(edit.allowed(), details && (edit.allowed() || canReadPolicies(ctx))
                ? domainUseGranted(target, store.domainPolicy(target.domainId()).policyId()) : null);
    }

    public boolean domainUseGranted(ObjectTarget target, String domainPolicyId) {
        var verb = target.kind() == Kind.ACTION ? Verb.EXECUTE : Verb.USE;
        return !store.objectGrants(target, verb, Set.of(domainPolicyId)).isEmpty();
    }

    public void setObjectLevel(SubjectContext ctx, String policyId, ObjectTarget target, Verb level) {
        requireManagement(ctx, CHANGE);
        if (!ctx.identity().domainId().equals(target.domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        if (!ObjectPermissionVocabulary.isLadderKind(target.kind()))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a ladder object kind.");
        if (level != null) {
            var grant = new ObjectGrant(policyId, target, level, null);
            requireObjectGrantShape(grant);
            validateTarget(grant, GovernancePanelCopy.of("en"));
        }
        store.replaceObjectLevel(policyId, target, level);
    }

    public void setActionEdit(SubjectContext ctx, String policyId, ObjectTarget target, boolean edit) {
        requireManagement(ctx, CHANGE);
        if (!ctx.identity().domainId().equals(target.domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        if (target.kind() != Kind.ACTION)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an action target.");
        if (edit) validateTarget(new ObjectGrant(policyId, target, Verb.EDIT, null), GovernancePanelCopy.of("en"));
        store.replaceActionEdit(policyId, target, edit);
    }

    public void setActionExecute(SubjectContext ctx, String policyId, ObjectTarget target,
            List<GrantScope> scopes, GovernancePanelCopy copy) {
        requireManagement(ctx, CHANGE);
        if (!ctx.identity().domainId().equals(target.domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        if (target.kind() != Kind.ACTION)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an action target.");
        var validated = new ArrayList<GrantScope>();
        if (scopes != null) {
            for (var scope : scopes) {
                var execGrant = new ObjectGrant(policyId, target, Verb.EXECUTE, scope);
                requireObjectGrantShape(execGrant);
                validateTarget(execGrant, copy);
                validated.add(scope);
            }
        }
        store.replaceActionExecute(policyId, target, validated);
    }

    public void removeActionPolicyGrant(SubjectContext ctx, String policyId, ObjectTarget target) {
        requireManagement(ctx, CHANGE);
        if (!ctx.identity().domainId().equals(target.domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        if (target.kind() != Kind.ACTION)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an action target.");
        store.removeActionPolicyGrants(policyId, target);
    }

    public void setDomainWide(SubjectContext ctx, ObjectTarget target, boolean enabled, GrantScope scope, GovernancePanelCopy copy) {
        requireManagement(ctx, CHANGE);
        if (!ctx.identity().domainId().equals(target.domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
        if (!ObjectPermissionVocabulary.supportsDomainWide(target.kind()))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "This object kind cannot be opened to all domain members.");
        var domainPolicyId = store.domainPolicy(target.domainId()).policyId();
        if (target.kind() == Kind.ACTION) {
            if (enabled) {
                if (scope == null)
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "scope is required when enabling domain-wide action execution.");
                setActionExecute(ctx, domainPolicyId, target, List.of(scope), copy);
            } else {
                setActionExecute(ctx, domainPolicyId, target, List.of(), copy);
            }
        } else {
            setObjectLevel(ctx, domainPolicyId, target, enabled ? Verb.USE : null);
        }
    }

    /** The definition owner calls this with the pre-publication facts on the first transition. */
    public boolean firstPublication(SubjectContext ctx, ObjectTarget target, OwnerFacts facts, Selection selection) {
        requireDomainObject(target, facts);
        if (facts.state() != DefinitionState.DRAFT)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "First publication requires a draft object.");
        requireEdit(ctx, target, facts);
        return applyFirstPublication(ctx, target, selection);
    }

    private void requireDomainObject(ObjectTarget target, OwnerFacts provided) {
        var stored = store.storedOwnerFacts(target);
        if ((stored != null && stored.personal()) || (provided != null && provided.personal()))
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Object not found.");
    }

    private void requireEdit(SubjectContext ctx, ObjectTarget target, OwnerFacts facts) {
        requireGrant(target.kind(), target.id(), Verb.EDIT, null, false);
        var decision = authorization.decide(ctx, new ObjectAccess(target, Verb.EDIT, facts));
        if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
    }

    public static void requireObjectDecision(Kind kind, String id, Verb verb) {
        requireObjectReadVerb(kind, verb);
        if (id == null || id.isBlank())
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid object permission");
    }

    public static void requireObjectReadVerb(Kind kind, Verb verb) {
        if (!ObjectPermissionVocabulary.validReadVerb(kind, verb))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid object access verb.");
    }

    public void retireObject(SubjectContext ctx, ObjectTarget target, OwnerFacts facts) {
        requireRetirable(target);
        requireDomainObject(target, facts);
        requireEdit(ctx, target, facts);
        store.retireObject(target);
    }

    /** Called by a definition owner after admitting the deletion. */
    public void retireObject(ObjectTarget target) {
        requireRetirable(target);
        requireDomainObject(target, null);
        store.retireObject(target);
    }

    /** Called by a platform-scoped definition owner after admitting deployment-wide removal. */
    public int retireObjectAllDomains(Kind kind, String objectId) {
        if (kind == Kind.ENTRY || kind == Kind.APPLICATION) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "The definition owner must retire an object.");
        }
        return store.retireObjectAllDomains(kind, objectId);
    }

    private static void requireRetirable(ObjectTarget target) {
        if (target.kind() == Kind.ENTRY || target.kind() == Kind.APPLICATION)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "The definition owner must retire an object.");
    }

    public record ManagementOperationItem(String id, String label, ManagementOperations.Access access,
                                          String accessLabel, List<String> endpoints) {}
    public record ManagementGroupItem(String id, String label,
                                      @JsonInclude(JsonInclude.Include.NON_NULL) String description,
                                      List<ManagementOperationItem> operations) {}
    public record ManagementOperationCatalog(List<ManagementGroupItem> groups) {}

    public record SubjectPolicyGrants(List<String> managementOperations, List<ObjectGrant> objectGrants,
                                      boolean allManagementOperations) {}

    public SubjectPolicyGrants subjectPolicyGrants(String domainId, String userId) {
        var context = authorization.resolveSubject(new AuthorizationService.VerifiedIdentity(
                domainId, userId, AuthorizationService.CredentialLimit.UNRESTRICTED));
        var selected = store.managementOperations(domainId, context.managementPolicyIds());
        var granted = operations.list().stream().map(ManagementOperations.Operation::id)
                .filter(id -> context.roles().administrator() || selected.contains(AuthorizationWildcards.ALL) || selected.contains(id))
                .toList();
        var objects = context.objectPolicyIds().stream().sorted()
                .flatMap(policy -> store.effectivePolicyObjectGrants(domainId, policy).stream()).toList();
        return new SubjectPolicyGrants(granted, objects, selected.contains(AuthorizationWildcards.ALL));
    }

    public SubjectAttribution subjectAttribution(String domainId, String userId) {
        var context = authorization.resolveSubject(new AuthorizationService.VerifiedIdentity(
                domainId, userId, AuthorizationService.CredentialLimit.UNRESTRICTED));
        var roleIdsByPolicy = new LinkedHashMap<String, List<String>>();
        context.policyRefsByRole().forEach((roleId, refs) -> refs.forEach(ref ->
                roleIdsByPolicy.computeIfAbsent(ref.policyId(), key -> new ArrayList<>()).add(roleId)));
        var policies = new ArrayList<PolicyAttribution>();
        for (var policyId : context.managementPolicyIds().stream().sorted().toList()) {
            policies.add(new PolicyAttribution(policyId, List.copyOf(roleIdsByPolicy.get(policyId)),
                    store.managementOperations(domainId, Set.of(policyId)), List.of()));
        }
        for (var policyId : context.objectPolicyIds().stream().sorted().toList()) {
            policies.add(new PolicyAttribution(policyId, List.copyOf(roleIdsByPolicy.get(policyId)), Set.of(),
                    store.effectivePolicyObjectGrants(domainId, policyId)));
        }
        return new SubjectAttribution(context.roles().administrator(), policies);
    }

    private static final List<String> GROUP_DISPLAY_ORDER = List.of(
            "members", "member-api-keys", "roles", "authorization", "organization",
            "ontology-model", "business-knowledge", "workflow", "trigger", "programs", "skills",
            "applications", "product-assets", "capability-assets", "object-details",
            "episteme", "knowledge-governance",
            "mcp", "published-mcp",
            "feedback", "diagnostics", "ops", "live-logs", "audit-logs", "system-monitoring",
            "settings", "platform", "test-environment", "production-environment");

    private static final Comparator<String> GROUP_ORDER = Comparator
            .comparingInt((String id) -> {
                int idx = GROUP_DISPLAY_ORDER.indexOf(id);
                return idx >= 0 ? idx : Integer.MAX_VALUE;
            })
            .thenComparing(Comparator.naturalOrder());

    public ManagementOperationCatalog managementOperationCatalog(GovernancePanelCopy copy) {
        var endpoints = new LinkedHashMap<String, Set<String>>();
        mappings.getHandlerMethods().forEach((mapping, method) -> {
            var endpoint = method.getMethodAnnotation(ManagementEndpoint.class);
            if (endpoint == null) return;
            for (String operation : endpoint.value()) {
                operations.require(operation);
                var paths = endpoints.computeIfAbsent(operation, ignored -> new LinkedHashSet<>());
                mapping.getMethodsCondition().getMethods().forEach(verb ->
                        mapping.getPatternValues().forEach(path -> paths.add(verb.name() + " " + path)));
            }
        });
        for (var declaration : io.ontomato.dataengine.paneloperations.PanelOperationCatalog.declarations()) {
            String path = "read".equals(declaration.operation().get("effect"))
                    ? "POST /api/panel-operations/read"
                    : "POST /api/panel-operations/intents/:intentId/dispatch";
            for (var operation : declaration.requiredManagement()) {
                endpoints.computeIfAbsent(operation, ignored -> new LinkedHashSet<>())
                        .add(path + " (" + declaration.operation().get("id") + ")");
            }
        }
        var grouped = new java.util.TreeMap<String, List<ManagementOperations.Operation>>(GROUP_ORDER);
        for (var operation : operations.list()) {
            grouped.computeIfAbsent(operation.group(), ignored -> new ArrayList<>()).add(operation);
        }
        return new ManagementOperationCatalog(grouped.entrySet().stream().map(group -> {
            String id = group.getKey();
            String description = copy.getOrDefault("policy.opGroupDesc." + id, "");
            return new ManagementGroupItem(id,
                    copy.getOrDefault("policy.opGroup." + id, id), description.isBlank() ? null : description,
                    group.getValue().stream().map(operation -> {
                        var paths = new LinkedHashSet<>(operation.endpoints());
                        paths.addAll(endpoints.getOrDefault(operation.id(), Set.of()));
                        return new ManagementOperationItem(operation.id(),
                                managementOperationLabel(operation, copy), operation.access(),
                                copy.get(operation.access() == ManagementOperations.Access.READ
                                        ? "policy.access.read" : "policy.access.change"), paths.stream().sorted().toList());
                    }).toList());
        }).toList());
    }

    static String managementOperationLabel(ManagementOperations.Operation operation, GovernancePanelCopy copy) {
        return copy.getOrDefault("policy.op." + operation.id(), operation.name());
    }

    public int managementOperationCount() {
        return operations.list().size();
    }

    public Set<String> listManagementOperations(SubjectContext ctx, String policyId) {
        requireManagement(ctx, READ);
        return store.managementOperations(ctx.identity().domainId(), Set.of(policyId));
    }

    public void validateManagementOperation(String operationId) {
        if (AuthorizationWildcards.isGlobalWildcard(operationId)) return;
        try {
            operations.require(operationId);
        } catch (IllegalArgumentException invalid) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, invalid.getMessage(), invalid);
        }
    }

    @Transactional
    public void replaceManagementOperations(SubjectContext ctx, String policyId, List<String> operationIds) {
        requireManagement(ctx, CHANGE);
        restoreManagementOperations(ctx.identity().domainId(), policyId, operationIds);
    }

    /** Restores the full operation selection in the caller's transaction. */
    public void restoreManagementOperations(String domainId, String policyId, List<String> operationIds) {
        store.requireManagementPolicy(domainId, policyId);
        var desired = new LinkedHashSet<>(operationIds);
        desired.forEach(this::validateManagementOperation);
        var current = store.managementOperations(domainId, Set.of(policyId));
        for (var operation : current) {
            if (!desired.contains(operation)) store.revokeManagementOperation(domainId, policyId, operation);
        }
        for (var operation : desired) {
            if (!current.contains(operation)) store.grantManagementOperation(domainId, policyId, operation);
        }
    }

    public void validateRestoredManagementOperation(String operationId, Integer policyType) {
        if (!Objects.equals(policyType, PolicyTypes.MANAGEMENT))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Management operations require a management policy.");
        validateManagementOperation(operationId);
    }

    public List<ObjectGrant> listObjectGrants(SubjectContext ctx, String policyId) {
        requireManagement(ctx, READ);
        return store.policyObjectGrants(ctx.identity().domainId(), policyId);
    }

    public Map<Verb, String> objectGrantRestrictions(SubjectContext ctx, String policyId) {
        requireManagement(ctx, READ);
        return store.objectGrantRestrictions(ctx.identity().domainId(), policyId);
    }

    @Transactional
    public void applyObjectGrantChanges(SubjectContext ctx, String policyId, Set<ObjectGrant> toRemove, List<ObjectGrant> toAdd) {
        requireManagement(ctx, CHANGE);
        var domainId = ctx.identity().domainId();
        var validatedAdds = new ArrayList<ObjectGrant>();
        for (var grant : toAdd) {
            if (!domainId.equals(grant.target().domainId()) || !policyId.equals(grant.policyId()))
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
            requireObjectGrantShape(grant);
            validateTarget(grant, GovernancePanelCopy.of("en"));
            validatedAdds.add(grant);
        }
        var addedLadderTargets = new LinkedHashSet<ObjectTarget>();
        for (var grant : normalizeLadderGrants(validatedAdds)) {
            if (ObjectPermissionVocabulary.isLadderKind(grant.target().kind())) {
                addedLadderTargets.add(grant.target());
                store.replaceObjectLevel(policyId, grant.target(), grant.verb());
            } else {
                store.grantObject(grant);
            }
        }
        for (var grant : toRemove) {
            if (!domainId.equals(grant.target().domainId()) || !policyId.equals(grant.policyId()))
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
            if (ObjectPermissionVocabulary.isLadderKind(grant.target().kind())) {
                if (!addedLadderTargets.contains(grant.target())) {
                    store.replaceObjectLevel(policyId, grant.target(), null);
                }
            } else {
                store.revokeObject(grant);
            }
        }
    }

    @Transactional
    public void replaceObjectGrants(SubjectContext ctx, String policyId, List<ObjectGrant> desiredGrants) {
        requireManagement(ctx, CHANGE);
        var domainId = ctx.identity().domainId();
        var current = new LinkedHashSet<>(store.policyObjectGrants(domainId, policyId));
        var validated = new ArrayList<ObjectGrant>();
        for (var grant : desiredGrants) {
            if (!domainId.equals(grant.target().domainId()) || !policyId.equals(grant.policyId()))
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
            if (!current.contains(grant)) {
                requireObjectGrantShape(grant);
                validateTarget(grant, GovernancePanelCopy.of("en"));
            }
            validated.add(grant);
        }
        applyObjectGrants(domainId, policyId, normalizeLadderGrants(validated), store::revokeObject);
    }

    /** Validate the package policy and grant shape before looking up the target. */
    public void validateRestoredObjectGrant(ObjectGrant grant, Integer policyType) {
        requireObjectGrantShape(grant);
        if (!Objects.equals(policyType, PolicyTypes.OBJECT))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Policy " + grant.policyId()
                    + " requires policy type " + PolicyTypes.OBJECT);
    }

    public void validateRestoredObjectPolicy(ObjectGrant grant) {
        store.validateObjectPolicyGrant(grant);
    }

    public void validateRestoredObjectTarget(ObjectGrant grant) {
        validateTarget(grant, GovernancePanelCopy.of("en"));
    }

    public static final class ValidatedRestoreGrant {
        private final ObjectGrant grant;

        private ValidatedRestoreGrant(ObjectGrant grant) {
            this.grant = grant;
        }
    }

    /** Validates after the package definitions are staged, with the incoming row still available to report refusals. */
    public ValidatedRestoreGrant prepareObjectGrantRestore(ObjectGrant grant, boolean retained) {
        requireObjectGrantShape(grant);
        var target = grant.target();
        // Same-domain backups can preserve an existing read grant on a retained product function.
        if (!(retained && target.kind() == Kind.READ_FUNCTION && grant.verb() == Verb.USE
                && store.registeredProductFunction(target))) {
            validateRestoredObjectTarget(grant);
        }
        return new ValidatedRestoreGrant(grant);
    }

    public void restoreObjectGrants(String domainId, String policyId, List<ValidatedRestoreGrant> grants) {
        store.requireObjectPolicy(domainId, policyId);
        var desired = new LinkedHashSet<ObjectGrant>();
        for (var validated : grants) {
            var grant = validated.grant;
            if (!domainId.equals(grant.target().domainId()) || !policyId.equals(grant.policyId()))
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid domain_id or policy_id in " + grant);
            if (!desired.add(grant))
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Duplicate object grant: " + grant);
        }
        applyObjectGrants(domainId, policyId, normalizeLadderGrants(List.copyOf(desired)), store::removeObjectGrantForRestore);
    }

    private static Set<ObjectGrant> normalizeLadderGrants(List<ObjectGrant> grants) {
        var highestByTarget = new LinkedHashMap<ObjectTarget, Verb>();
        var result = new LinkedHashSet<ObjectGrant>();
        for (var grant : grants) {
            if (ObjectPermissionVocabulary.isLadderKind(grant.target().kind())) {
                highestByTarget.merge(grant.target(), grant.verb(),
                        (a, b) -> ObjectPermissionVocabulary.isHigherOrEqual(grant.target().kind(), a, b) ? a : b);
            } else {
                result.add(grant);
            }
        }
        for (var grant : grants) {
            if (ObjectPermissionVocabulary.isLadderKind(grant.target().kind())) {
                var highest = highestByTarget.get(grant.target());
                if (highest == grant.verb()) result.add(grant);
            }
        }
        return result;
    }

    private void applyObjectGrants(String domainId, String policyId, Set<ObjectGrant> desired, Consumer<ObjectGrant> remove) {
        var current = new LinkedHashSet<>(store.policyObjectGrants(domainId, policyId));
        for (var existing : current) {
            if (!desired.contains(existing)) remove.accept(existing);
        }
        for (var grant : desired) {
            if (!current.contains(grant)) store.grantObject(grant);
        }
    }

    @Transactional
    public void grantEntries(SubjectContext ctx, String policyId, List<ObjectTarget> entries,
            List<ObjectGrant> acceptedObjects, String requireGrantedEntryId, GovernancePanelCopy copy) {
        requireManagement(ctx, CHANGE);
        var domainId = ctx.identity().domainId();
        if (requireGrantedEntryId != null && !requireGrantedEntryId.isBlank()) {
            var expectedEntry = new ObjectTarget(domainId, Kind.ENTRY, requireGrantedEntryId);
            if (!store.registeredTarget(expectedEntry)) {
                throw new InvalidGrantTarget(expectedEntry, copy.format("policy.error.targetMissing",
                        Map.of("kind", Kind.ENTRY.name(), "id", requireGrantedEntryId)));
            }
            boolean granted = store.policyObjectGrants(domainId, policyId).stream()
                    .anyMatch(g -> AuthorizationWildcards.matches(expectedEntry, g) && g.verb() == Verb.ENTER);
            if (!granted) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Entry '" + requireGrantedEntryId + "' is not granted on this policy.");
            }
        }
        var restrictions = store.objectGrantRestrictions(domainId, policyId);
        for (var objectGrant : acceptedObjects) {
            if (restrictions.containsKey(objectGrant.verb())) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, restrictions.get(objectGrant.verb()));
            }
        }
        for (var entry : entries) validateTarget(new ObjectGrant(policyId, entry, Verb.ENTER, null), copy);
        for (var grant : acceptedObjects) validateTarget(grant, copy);
        grantEntries(domainId, policyId, entries, acceptedObjects, copy);
    }

    @Transactional
    public void grantEntries(SubjectContext ctx, String policyId, List<ObjectTarget> entries,
            List<ObjectGrant> acceptedObjects, GovernancePanelCopy copy) {
        grantEntries(ctx, policyId, entries, acceptedObjects, null, copy);
    }

    private void grantEntries(String domainId, String policyId, List<ObjectTarget> entries,
            List<ObjectGrant> acceptedObjects, GovernancePanelCopy copy) {
        var toGrant = new LinkedHashSet<ObjectGrant>();
        for (var entry : entries) {
            if (!domainId.equals(entry.domainId()) || entry.kind() != Kind.ENTRY)
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        copy.get("panels.governance.policy.error.grantedEntryOutsideDomain"));
            var grant = new ObjectGrant(policyId, entry, Verb.ENTER, null);
            requireGrant(Kind.ENTRY, entry.id(), Verb.ENTER, null, false);
            toGrant.add(grant);
        }
        for (var objectGrant : acceptedObjects) {
            if (!domainId.equals(objectGrant.target().domainId()) || !policyId.equals(objectGrant.policyId()))
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The policy and object must be in your domain.");
            requireGrant(objectGrant.target().kind(), objectGrant.target().id(), objectGrant.verb(), objectGrant.scope(), false);
            requireActionScope(objectGrant, copy);
            toGrant.add(objectGrant);
        }
        for (var grant : toGrant) {
            store.grantObject(grant);
        }
    }

    public record EntryContentFact(Kind kind, String id, Verb verb, GrantScope scope, String ownerId, String label) {}
    public record EntryContentCandidates(String entryId, List<EntryContentFact> objects) {}
    public record EntryOpeningResult(List<String> granted, List<String> notGranted) {
        public static EntryOpeningResult empty() {
            return new EntryOpeningResult(List.of(), List.of());
        }
    }

    @Transactional
    public EntryOpeningResult grantInitialEntries(SubjectContext publisher, Set<String> entryIds,
            List<EntryContentCandidates> candidates) {
        if (entryIds.isEmpty()) return EntryOpeningResult.empty();
        requireManagement(publisher, CHANGE);
        String domain = publisher.identity().domainId();
        String policyId = store.domainPolicy(domain).policyId();
        var restrictions = store.objectGrantRestrictions(domain, policyId);
        var existing = new LinkedHashSet<>(store.policyObjectGrants(domain, policyId));
        var entries = entryIds.stream().map(id -> new ObjectTarget(domain, Kind.ENTRY, id)).toList();
        var granted = new LinkedHashMap<ObjectGrant, String>();
        for (var candidate : candidates) {
            if (!entryIds.contains(candidate.entryId()))
                throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Opening candidates must belong to the requested entries.");
            for (var object : candidate.objects()) {
                if (restrictions.containsKey(object.verb())) continue;
                var target = new ObjectTarget(domain, object.kind(), object.id());
                var grant = new ObjectGrant(policyId, target, object.verb(), object.scope());
                if (existing.stream().anyMatch(prior -> AuthorizationWildcards.matches(target, prior) && prior.verb() == object.verb())) continue;
                granted.put(grant, object.label());
            }
        }
        grantEntries(domain, policyId, entries, List.copyOf(granted.keySet()), GovernancePanelCopy.of("en"));
        return new EntryOpeningResult(List.copyOf(granted.values()), List.of());
    }

    public Set<String> policyRoleIds(SubjectContext ctx, String policyId) {
        requireManagement(ctx, READ);
        return store.policyRoleIds(ctx.identity().domainId(), policyId);
    }

    private void requireManagement(SubjectContext ctx, String operation) {
        var decision = authorization.decide(ctx, new Management(operation));
        if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
    }

    private static void requireObjectGrantShape(ObjectGrant grant) {
        requireGrant(grant.target().kind(), grant.target().id(), grant.verb(), grant.scope(), false);
    }

    public static final class InvalidGrantTarget extends ResponseStatusException {
        private final ObjectTarget target;

        InvalidGrantTarget(ObjectTarget target, String reason) {
            super(HttpStatus.BAD_REQUEST, reason);
            this.target = target;
        }

        public ObjectTarget target() {
            return target;
        }
    }

    public boolean registeredObjectTarget(ObjectTarget target) {
        if (AuthorizationWildcards.isGlobalWildcard(target.id())) return true;
        var registration = AuthorizationWildcards.isAppEntryWildcard(target.kind(), target.id())
                ? new ObjectTarget(target.domainId(), Kind.APPLICATION, AuthorizationWildcards.appIdOfEntryWildcard(target.id()))
                : target;
        return store.registeredTarget(registration);
    }

    public static String functionOperation(Kind kind) {
        return switch (kind) {
            case READ_FUNCTION -> io.ontomato.dataengine.bean.function.Function.OPERATION_READ;
            case WRITE_FUNCTION -> io.ontomato.dataengine.bean.function.Function.OPERATION_WRITE;
            default -> throw new IllegalArgumentException("Not a function grant kind: " + kind);
        };
    }

    private void validateTarget(ObjectGrant grant, GovernancePanelCopy copy) {
        var target = grant.target();
        if (AuthorizationWildcards.isGlobalWildcard(target.id())) return;
        if (grant.verb() == Verb.EXECUTE) {
            requireActionScope(grant, copy);
            return;
        }
        if (!registeredObjectTarget(target))
            throw new InvalidGrantTarget(target,
                    copy.format("policy.error.targetMissing", Map.of("kind", target.kind().name(), "id", target.id())));
    }

    private void requireActionScope(ObjectGrant grant, GovernancePanelCopy copy) {
        if (grant.verb() != Verb.EXECUTE) return;
        var target = grant.target();
        if (AuthorizationWildcards.isGlobalWildcard(target.id())) return;
        var row = actions.queryById(target.id());
        if (row == null || !target.domainId().equals(((Action) row[0]).getDomainId()))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    copy.get("panels.governance.policy.error.actionOutsideDomain"));
        Action action = (Action) row[0];
        requirePublishedActionScope(action.getStatus(), action.getTarget(),
                () -> admin.getJSONRule(target.domainId()), grant.scope(), copy);
    }

    private static void requirePublishedActionScope(String status, ActionTarget target,
            Supplier<Map<String, Object>> rules, GrantScope scope, GovernancePanelCopy copy) {
        if (!Action.STATUS_PUBLISHED.equals(status))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    copy.get("panels.governance.policy.error.actionUnpublished"));
        var rule = rules.get();
        if (target != null) target.definition(rule);
        scope.requireTarget(target, rule);
    }

    private static boolean validVerb(Kind kind, Verb verb) {
        return ObjectPermissionVocabulary.validGrantVerb(kind, verb);
    }

    public static boolean builtinProduct(Kind kind, String id) {
        return switch (kind) {
            case PANEL, PROJECTION -> io.ontomato.dataengine.service.BuiltinProductIds.isReserved(id);
            case COMPONENT -> io.ontomato.dataengine.service.ComponentReferences.isPlatformComponent(id);
            default -> false;
        };
    }

    static void requireGrant(Kind kind, String id, Verb verb, GrantScope scope, boolean candidate) {
        if (kind == null || verb == null || !validVerb(kind, verb)
                || id == null || id.isBlank()
                || (id.indexOf('*') >= 0 && !AuthorizationWildcards.isWildcardKey(kind, id))
                || !AuthorizationWildcards.validScope(new ObjectTarget(null, kind, id), verb, scope)
                || (verb == Verb.EXECUTE ? scope == null && !candidate : scope != null))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "Invalid target_kind, target_key, verb or scope: " + kind + "/" + id + "/" + verb + "/" + scope);
        if (verb == Verb.EDIT && builtinProduct(kind, id))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Built-in product definitions can only be granted use.");
    }
}
