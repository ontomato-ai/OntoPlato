package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Match;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.ArrayList;
import java.util.Collection;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

@Service
public final class AuthorizationService {
    public sealed interface Request permits Entry, ObjectAccess, PublishedObjectRead, Management, Action, Data {}
    public record Entry(ObjectTarget target, OwnerFacts ownerFacts) implements Request {}
    public record ObjectAccess(ObjectTarget target, Verb verb, OwnerFacts ownerFacts) implements Request {}
    /** A credential must allow the whole kind/verb; a point-limited credential does not authorize enumeration. */
    public record PublishedObjectRead(Kind kind, Verb verb) implements Request {}
    public record ObjectVisibilityRange(String authorId, Set<String> objectIds, boolean all) {
        private static final ObjectVisibilityRange EMPTY = new ObjectVisibilityRange(null, Set.of(), false);

        public ObjectVisibilityRange {
            all = false;
        }

        /** Single owner rule for whether an object or built-in product falls inside this visibility range. */
        public boolean admits(String objectId, String ownerId) {
            return admits(objectId, ownerId, null);
        }

        public boolean admits(String objectId, String ownerId, Collection<String> coauthorIds) {
            return (objectId != null && objectIds != null && objectIds.contains(objectId))
                    || (authorId != null && (authorId.equals(ownerId)
                            || (coauthorIds != null && coauthorIds.contains(authorId))));
        }
    }
    public record Management(String operationId) implements Request {}
    public record Data(List<String> classes) implements Request {}

    public sealed interface ActionPath permits Standalone, WorkflowStep {}
    public record Standalone() implements ActionPath {}
    /** Constructed by the workflow owner after resolving the actual run and its current step. */
    public record WorkflowStep(String workflowId, int version, int stepNo, String runId, String targetClass, String targetKey) implements ActionPath {}
    public record Action(ObjectTarget target, ActionPath path, ExecutionTarget execution, OwnerFacts ownerFacts)
            implements Request {}

    @FunctionalInterface
    public interface CredentialLimit {
        CredentialLimit UNRESTRICTED = request -> true;
        boolean permits(Request request);
    }

    /** Constructed from the verified identity at the appropriate server boundary. */
    public record VerifiedIdentity(String domainId, String userId, CredentialLimit limit, boolean interactiveLogin) {
        public VerifiedIdentity(String domainId, String userId, CredentialLimit limit) {
            this(domainId, userId, limit, false);
        }
    }

    /** The resolved identity remains the placement principal. Application catalogue reads use the original Java user ID. */
    public record SubjectContext(VerifiedIdentity identity, RoleResolution roles, Map<String, List<PolicyRef>> policyRefsByRole,
                                 Set<String> objectPolicyIds, Set<String> managementPolicyIds,
                                 UserDataPermission liveDataPermission, String javaUserId,
                                 AdapterQueryContext liveQueryContext) {
        public SubjectContext(VerifiedIdentity identity, RoleResolution roles, Map<String, List<PolicyRef>> policyRefsByRole,
                              Set<String> objectPolicyIds, Set<String> managementPolicyIds) {
            this(identity, roles, policyRefsByRole, objectPolicyIds, managementPolicyIds, null, identity.userId(), null);
        }

        public SubjectContext(VerifiedIdentity identity, RoleResolution roles, Map<String, List<PolicyRef>> policyRefsByRole,
                              Set<String> objectPolicyIds, Set<String> managementPolicyIds,
                              UserDataPermission liveDataPermission, String javaUserId) {
            this(identity, roles, policyRefsByRole, objectPolicyIds, managementPolicyIds, liveDataPermission, javaUserId, null);
        }

        public SubjectContext withLiveDataPermission(UserDataPermission permission) {
            return new SubjectContext(identity, roles, policyRefsByRole, objectPolicyIds, managementPolicyIds, permission, javaUserId, liveQueryContext);
        }

        public SubjectContext withLiveQueryContext(AdapterQueryContext queryContext) {
            return new SubjectContext(identity, roles, policyRefsByRole, objectPolicyIds, managementPolicyIds, liveDataPermission, javaUserId, queryContext);
        }

        public SubjectContext withJavaUserId(String userId) {
            return javaUserId.equals(userId) ? this
                    : new SubjectContext(identity, roles, policyRefsByRole, objectPolicyIds, managementPolicyIds, liveDataPermission, userId, liveQueryContext);
        }

        /**
         * The same person identified by the Java user ID, for owners whose records name Java users as authors. A
         * Workbench placement's identity is its own principal, so in OSS the two differ ({@code system}, {@code admin}).
         */
        public SubjectContext asJavaUser() {
            return identity.userId().equals(javaUserId) ? this
                    : new SubjectContext(new VerifiedIdentity(identity.domainId(), javaUserId, identity.limit(), identity.interactiveLogin()), roles,
                            policyRefsByRole, objectPolicyIds, managementPolicyIds, liveDataPermission, javaUserId, liveQueryContext);
        }
    }

    public record Decision(boolean allowed, String code, String reason, Map<String, Object> params) {
        public Decision(boolean allowed, String code, String reason) {
            this(allowed, code, reason, Map.of());
        }
        static final Decision ALLOWED = new Decision(true, null, null);
        static Decision denied(String code, String reason) { return new Decision(false, code, reason); }
    }
    public record ActionDecision(Decision decision, Admission admission) {}

    static boolean isDerivedReadVerb(Kind kind, Verb verb) {
        return ObjectPermissionVocabulary.isDerivedReadVerb(kind, verb);
    }

    private final AuthorizationSubjects subjects;
    private final JdbcAuthorizationStore policies;
    private final ManagementOperations operations;
    private final MemberCapabilityGrantLookup workflow;
    private final UserPermissionSvc data;

    public AuthorizationService(AuthorizationSubjects subjects, JdbcAuthorizationStore policies,
            ManagementOperations operations, MemberCapabilityGrantLookup workflow, UserPermissionSvc data) {
        this.subjects = subjects;
        this.policies = policies;
        this.operations = operations;
        this.workflow = workflow;
        this.data = data;
    }

    public SubjectContext resolveSubject(VerifiedIdentity actor) {
        var roles = subjects.resolveRoles(actor.domainId(), actor.userId());
        var byRole = new LinkedHashMap<String, List<PolicyRef>>();
        var objects = new LinkedHashSet<String>();
        var management = new LinkedHashSet<String>();
        for (var ref : policies.policies(actor.domainId(), roles.effectiveRoleIds())) {
            byRole.computeIfAbsent(ref.roleId(), key -> new ArrayList<>()).add(ref);
            if (ref.kind() == PolicyKind.OBJECT) objects.add(ref.policyId());
            else if (ref.kind() == PolicyKind.MANAGEMENT) management.add(ref.policyId());
        }
        byRole.replaceAll((role, refs) -> List.copyOf(refs));
        return new SubjectContext(actor, roles, Map.copyOf(byRole), Set.copyOf(objects), Set.copyOf(management));
    }

    public Decision decide(SubjectContext ctx, Request request) {
        if (request instanceof Action action) return decideAction(ctx, action).decision();
        if (request instanceof Management management) return decideManagement(ctx, management.operationId());
        if (request instanceof ObjectAccess access) return inspectObjectAccess(ctx, access).decision();
        if (!ctx.identity().limit().permits(request)) return limited();
        return switch (request) {
            case Entry entry -> decideEntry(ctx, entry, false);
            case ObjectAccess ignored -> throw new AssertionError();
            case PublishedObjectRead ignored -> Decision.ALLOWED;
            case Management ignored -> throw new AssertionError();
            case Data ignored -> Decision.ALLOWED;
            case Action ignored -> throw new AssertionError();
        };
    }

    public List<Decision> decideBatch(SubjectContext ctx, List<? extends Request> requests) {
        return requests.stream().map(request -> decide(ctx, request)).toList();
    }

    public Map<Verb, ObjectVisibilityRange> readObjectRanges(SubjectContext ctx, Kind kind, Set<Verb> verbs) {
        var ranges = new EnumMap<Verb, ObjectVisibilityRange>(Verb.class);
        var verbsByRequest = new EnumMap<Verb, Set<Verb>>(Verb.class);
        var queryVerbs = new LinkedHashSet<Verb>();
        for (var verb : verbs) {
            if (!decide(ctx, new PublishedObjectRead(kind, verb)).allowed()) {
                ranges.put(verb, ObjectVisibilityRange.EMPTY);
                continue;
            }
            var storedVerbs = ObjectPermissionVocabulary.satisfyingStoredVerbs(kind, verb);
            verbsByRequest.put(verb, storedVerbs);
            queryVerbs.addAll(storedVerbs);
        }
        if (verbsByRequest.isEmpty()) return ranges;
        var domain = ctx.identity().domainId();
        var keys = policies.objectKeysByVerb(domain, kind, queryVerbs, ctx.objectPolicyIds());
        var targets = policies.publishedObjectFacts(domain, kind);
        for (var request : verbsByRequest.entrySet()) {
            var verb = request.getKey();
            var granted = new LinkedHashSet<String>();
            for (var stored : request.getValue()) granted.addAll(keys.getOrDefault(stored, Set.of()));
            var ids = new LinkedHashSet<String>();
            targets.forEach((id, facts) -> {
                var target = new ObjectTarget(domain, kind, id);
                if (ctx.identity().limit().permits(new ObjectAccess(target, verb, facts))
                        && !deniesObjectVerb(target, verb)) {
                    var ownership = ownership(ctx, target, verb, facts);
                    if (ownership == OwnershipAdmission.Result.ALLOWED
                            || ownership == OwnershipAdmission.Result.PASS_TO_POLICY
                                && AuthorizationWildcards.matchingKeys(target).stream().anyMatch(granted::contains)) ids.add(id);
                }
            });
            ranges.put(verb, new ObjectVisibilityRange(null, Set.copyOf(ids), false));
        }
        return ranges;
    }

    /** Called by the application catalogue with an entry from the current registered app and its owner facts. */
    public Decision decideRegisteredApplicationEntry(SubjectContext ctx, Entry entry) {
        return ctx.identity().limit().permits(entry) ? decideEntry(ctx, entry, true) : limited();
    }

    private Decision decideEntry(SubjectContext ctx, Entry entry, boolean registered) {
        var target = entry.target();
        if (!sameDomain(ctx, target)) return differentDomain();
        if (AuthorizationWildcards.isWildcardKey(target.kind(), target.id()))
            return objectForbidden("ENTRY_FORBIDDEN", "A real application entry is required.", Kind.ENTRY, Verb.ENTER);
        var facts = registered ? entry.ownerFacts() : ownerFacts(target, entry.ownerFacts());
        if (facts != null) {
            var ownership = OwnershipAdmission.decide(ctx.identity().userId(), Kind.ENTRY, Verb.ENTER, facts, false);
            if (ownership == OwnershipAdmission.Result.PRIVATE_DRAFT) return privateDraft(Kind.ENTRY, Verb.ENTER);
            if (ownership == OwnershipAdmission.Result.ALLOWED) return Decision.ALLOWED;
        }
        boolean granted = policies.objectGrants(target, Verb.ENTER, ctx.objectPolicyIds()).stream()
                .anyMatch(grant -> AuthorizationWildcards.matches(target, grant)
                        && (registered || policies.registeredTarget(target)));
        return granted ? Decision.ALLOWED
                : objectForbidden("ENTRY_FORBIDDEN", "You are not allowed to enter this application entry.", Kind.ENTRY, Verb.ENTER);
    }

    record ObjectDecision(Decision decision, OwnerFacts ownerFacts) {}

    ObjectDecision inspectObjectAccess(SubjectContext ctx, ObjectAccess access) {
        return inspectObjectAccess(ctx, access, target -> policies.deniesRequestedVerb(target, Verb.EDIT));
    }

    /** Edit request from a Java owner that resolved its installation from the scoped market records. */
    public Decision decideEdit(SubjectContext ctx, ObjectTarget target, OwnerFacts facts, java.util.UUID installationId) {
        var access = new ObjectAccess(target, Verb.EDIT, facts);
        return installationId == null ? decide(ctx, access)
                : inspectObjectAccess(ctx, access, object -> policies.deniesInstallationEdit(object, installationId)).decision();
    }

    /** For a component package owner that has read the member from its package in the current domain. */
    public Decision decidePackageMemberEdit(SubjectContext ctx, ObjectTarget target, OwnerFacts facts, java.util.UUID installationId) {
        return inspectObjectAccess(ctx, new ObjectAccess(target, Verb.EDIT, facts),
                object -> policies.deniesPackageMemberEdit(object, installationId)).decision();
    }

    private ObjectDecision inspectObjectAccess(SubjectContext ctx, ObjectAccess access,
            java.util.function.Predicate<ObjectTarget> editDenied) {
        var target = access.target();
        if (!sameDomain(ctx, target)) return new ObjectDecision(differentDomain(), null);
        if (invalidObjectTarget(target)) return new ObjectDecision(unsupportedObjectPermission(target.kind(), access.verb()), null);
        var facts = ownerFacts(target, access.ownerFacts());
        var current = new ObjectAccess(target, access.verb(), facts);
        var decision = decideObject(ctx, current, editDenied, false, verbs -> objectGrants(ctx, target, verbs));
        return new ObjectDecision(decision, facts);
    }

    /** Reads a capability definition already selected by its Java persistence owner. */
    Decision decideStoredDefinitionRead(SubjectContext ctx, ObjectAccess definition) {
        var target = definition.target();
        if (!sameDomain(ctx, target)) return differentDomain();
        return decideObject(ctx, new ObjectAccess(target, Verb.VIEW, definition.ownerFacts()), object -> false, true,
                verbs -> objectGrants(ctx, target, verbs));
    }

    private List<ObjectGrant> objectGrants(SubjectContext ctx, ObjectTarget target, Set<Verb> verbs) {
        return verbs.size() == 1 ? policies.objectGrants(target, verbs.iterator().next(), ctx.objectPolicyIds())
                : policies.objectGrantsForVerbs(target, verbs, ctx.objectPolicyIds());
    }

    public OwnerFacts storedOwnerFacts(ObjectTarget target) {
        return ownerFacts(target, null);
    }

    OwnerFacts ownerFacts(ObjectTarget target, OwnerFacts beforeCreation) {
        var stored = policies.storedOwnerFacts(target);
        if (stored != null) return stored;
        return beforeCreation != null && !beforeCreation.personal() ? beforeCreation : null;
    }

    /** Evaluates a directory item with the same rules as point admission, using preloaded grants. */
    Decision decideObjectWithGrants(SubjectContext ctx, ObjectAccess access, List<ObjectGrant> preloadedGrants) {
        var target = access.target();
        if (!sameDomain(ctx, target)) return differentDomain();
        if (invalidObjectTarget(target)) return unsupportedObjectPermission(target.kind(), access.verb());
        var current = new ObjectAccess(target, access.verb(), ownerFacts(target, access.ownerFacts()));
        return decideObject(ctx, current, object -> policies.deniesRequestedVerb(object, Verb.EDIT), false, ignored -> preloadedGrants);
    }

    private Decision decideObject(SubjectContext ctx, ObjectAccess access,
            java.util.function.Predicate<ObjectTarget> editDenied, boolean registered, java.util.function.Function<Set<Verb>, List<ObjectGrant>> loadGrants) {
        var target = access.target();
        if (!ctx.identity().limit().permits(access)) return limited();
        if (access.ownerFacts() != null && access.ownerFacts().personal()) {
            return ctx.identity().interactiveLogin() && ctx.identity().limit() == CredentialLimit.UNRESTRICTED
                    && ctx.identity().userId().equals(access.ownerFacts().ownerId())
                    && OwnershipAdmission.authorAllowed(target.kind(), access.verb(), false)
                    ? Decision.ALLOWED : objectForbidden(target.kind(), access.verb());
        }
        if (access.verb() == Verb.EDIT && editDenied.test(target)) return unsupportedObjectPermission(target.kind(), access.verb());
        var ownership = ownership(ctx, target, access.verb(), access.ownerFacts());
        if (ownership == OwnershipAdmission.Result.PRIVATE_DRAFT) return privateDraft(target.kind(), access.verb());
        if (ownership == OwnershipAdmission.Result.ALLOWED) return Decision.ALLOWED;

        if (target.kind() == Kind.ACTION && access.verb() == Verb.VIEW) {
            if (hasApplicableGrant(ctx, target, Set.of(Verb.EDIT), loadGrants.apply(Set.of(Verb.EDIT)), registered)
                    || policies.isPublishedAction(target)
                        && standaloneAdmissionFromGrants(ctx, target, loadGrants.apply(Set.of(Verb.EXECUTE))).admitted()) {
                return Decision.ALLOWED;
            }
        } else {
            var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(target.kind(), access.verb());
            if (!satisfying.isEmpty() && hasApplicableGrant(ctx, target, satisfying, loadGrants.apply(satisfying), registered)) {
                return Decision.ALLOWED;
            }
        }
        return objectForbidden(target.kind(), access.verb());
    }

    private static Decision objectForbidden(Kind kind, Verb verb) {
        if (kind == Kind.PANEL && isDerivedReadVerb(kind, verb))
            return objectForbidden("PRODUCT_FORBIDDEN", "Product use Grant required", kind, verb);
        return objectForbidden("OBJECT_FORBIDDEN", "You do not have the required permission for this object.", kind, verb);
    }

    private boolean hasApplicableGrant(SubjectContext ctx, ObjectTarget target, Set<Verb> verbs, List<ObjectGrant> grants,
            boolean registered) {
        return grants.stream().anyMatch(grant -> verbs.contains(grant.verb())
                && ctx.objectPolicyIds().contains(grant.policyId())
                && AuthorizationWildcards.matches(target, grant) && (registered || policies.registeredTarget(target)));
    }

    /**
     * Resolves the actually applicable standalone execution scopes for an action from pre-fetched grants
     * using the same ownership, credential limit, and relative-scope root resolution as {@link #decideAction}.
     */
    List<GrantScope> applicableActionScopes(SubjectContext ctx, ObjectTarget target, List<ObjectGrant> preloadedGrants,
            OwnerFacts ownerFacts) {
        var actionReq = new Action(target, new Standalone(), ExecutionTarget.LIVE, ownerFacts);
        if (!ctx.identity().limit().permits(actionReq) || !sameDomain(ctx, target)
                || !policies.isPublishedAction(target)) return List.of();
        ownerFacts = ownerFacts(target, ownerFacts);
        var owner = ownerFacts == null ? OwnershipAdmission.Result.PASS_TO_POLICY
                : OwnershipAdmission.decide(ctx.identity().userId(), Kind.ACTION, Verb.EXECUTE, ownerFacts, false);
        if (owner == OwnershipAdmission.Result.PRIVATE_DRAFT) return List.of();
        if (owner == OwnershipAdmission.Result.ALLOWED) return List.of(GrantScope.ALL);
        var myPolicyIds = ctx.objectPolicyIds();
        var scopes = new LinkedHashSet<GrantScope>();
        for (var grant : preloadedGrants) {
            if (grant.verb() != Verb.EXECUTE || grant.scope() == null || !myPolicyIds.contains(grant.policyId())
                    || !matchesRegistered(target, grant)) continue;
            var scope = grant.scope();
            if (scope.kind() == GrantScope.Kind.all) {
                return List.of(GrantScope.ALL);
            }
            if (isScopeApplicable(ctx, target, grant.policyId(), scope)) {
                scopes.add(scope);
            }
        }
        return List.copyOf(scopes);
    }

    boolean isScopeApplicable(SubjectContext ctx, ObjectTarget target, String policyId, GrantScope scope) {
        if (scope == null) return false;
        if (scope.kind() == GrantScope.Kind.all) return true;
        for (var edge : ctx.policyRefsByRole().entrySet()) {
            if (edge.getValue().stream().noneMatch(ref -> ref.kind() == PolicyKind.OBJECT
                    && ref.policyId().equals(policyId))) continue;
            if (!standaloneScopeValues(ctx, target, scope, edge.getKey()).isEmpty()) return true;
        }
        return false;
    }

    private Decision decideManagement(SubjectContext ctx, String operationId) {
        return decideManagement(ctx, List.of(operationId)).get(operationId);
    }

    public Map<String, Decision> decideManagement(SubjectContext ctx, List<String> operationIds) {
        var required = operationIds.stream().distinct().map(operations::require).toList();
        var permitted = new LinkedHashSet<String>();
        for (var operation : required) {
            if (ctx.identity().limit().permits(new Management(operation.id()))) permitted.add(operation.id());
        }
        String domain = ctx.identity().domainId();
        boolean inDomain = domain != null && !domain.isBlank();
        boolean administrator = inDomain && ctx.roles().administrator();
        var granted = administrator || !inDomain || permitted.isEmpty() ? Set.<String>of()
                : policies.managementOperations(domain, ctx.managementPolicyIds());
        var decisions = new LinkedHashMap<String, Decision>();
        for (var operation : required) {
            var decision = !permitted.contains(operation.id()) ? limited()
                    : administrator || AuthorizationWildcards.includesManagement(granted, operation.id())
                            ? Decision.ALLOWED : managementForbidden(operation);
            decisions.put(operation.id(), decision);
        }
        return decisions;
    }

    private static Decision managementForbidden(ManagementOperations.Operation operation) {
        var copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
        return new Decision(false, "MANAGEMENT_FORBIDDEN", copy.get("authorization.managementForbidden"),
                Map.of("operation", operation.id(),
                        "operationLabel", AuthorizationPolicies.managementOperationLabel(operation, copy)));
    }

    public ActionDecision decideAction(SubjectContext ctx, Action action) {
        if (!ctx.identity().limit().permits(action)) return new ActionDecision(limited(), Admission.DENIED);
        if (!sameDomain(ctx, action.target())) return new ActionDecision(differentDomain(), Admission.DENIED);
        var identity = ctx.identity();
        var facts = ownerFacts(action.target(), action.ownerFacts());
        var owner = OwnershipAdmission.decide(identity.userId(), Kind.ACTION, Verb.EXECUTE, facts,
                action.execution().testing());
        if (owner == OwnershipAdmission.Result.PRIVATE_DRAFT)
            return new ActionDecision(privateDraft(Kind.ACTION, Verb.EXECUTE), Admission.DENIED);
        if (!action.execution().testing() && !policies.isPublishedAction(action.target()))
            return new ActionDecision(Decision.denied("ACTION_NOT_EXECUTABLE", "Publish this action before running it on live data."),
                    Admission.DENIED);

        Admission admission = switch (action.path()) {
            case WorkflowStep step -> workflow.stepAdmissions(identity.userId(), identity.domainId(),
                    step.workflowId(), step.version()).getOrDefault(step.stepNo(), Admission.DENIED);
            case Standalone ignored -> owner == OwnershipAdmission.Result.ALLOWED
                    ? Admission.ALL : standaloneAdmission(ctx, action.target());
        };
        return new ActionDecision(admission.admitted() ? Decision.ALLOWED
                : objectForbidden("ACTION_NOT_GRANTED", "You are not allowed to execute this action.", Kind.ACTION, Verb.EXECUTE), admission);
    }

    private Admission standaloneAdmission(SubjectContext ctx, ObjectTarget target) {
        return standaloneAdmissionFromGrants(ctx, target, policies.objectGrants(target, Verb.EXECUTE, ctx.objectPolicyIds()));
    }

    private Admission standaloneAdmissionFromGrants(SubjectContext ctx, ObjectTarget target, List<ObjectGrant> grants) {
        var myPolicyIds = ctx.objectPolicyIds();
        var matches = new ArrayList<Match>();
        for (var grant : grants) {
            if (grant.verb() != Verb.EXECUTE || grant.scope() == null || !myPolicyIds.contains(grant.policyId())
                    || !matchesRegistered(target, grant)) continue;
            var scope = grant.scope();
            if (scope.kind() == GrantScope.Kind.all) return Admission.ALL;
            for (var edge : ctx.policyRefsByRole().entrySet()) {
                if (edge.getValue().stream().noneMatch(ref -> ref.kind() == PolicyKind.OBJECT
                        && ref.policyId().equals(grant.policyId()))) continue;
                var values = standaloneScopeValues(ctx, target, scope, edge.getKey());
                if (!values.isEmpty()) matches.add(new Match(scope.className(), scope.field(), values));
            }
        }
        return new Admission(false, List.copyOf(matches));
    }

    List<String> standaloneScopeValues(SubjectContext ctx, ObjectTarget target, GrantScope scope, String roleId) {
        return switch (scope.kind()) {
            case initiated_by_self, assigned_to_self -> List.of(ctx.identity().userId());
            case self_organization, self_subtree, self_descendants -> {
                var roots = ctx.roles().rootsForRole(roleId);
                yield roots.isEmpty() ? List.of() : subjects.organizationCodes(target.domainId(), roots, scope.kind());
            }
            case all -> throw new AssertionError();
        };
    }

    public UserDataPermission resolveData(SubjectContext ctx, Data request) {
        var decision = decide(ctx, request);
        if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
        return data.getDataPermission(ctx.identity().userId(), ctx.identity().domainId());
    }

    private boolean matchesRegistered(ObjectTarget target, ObjectGrant grant) {
        return AuthorizationWildcards.matches(target, grant) && policies.registeredTarget(target);
    }

    List<ObjectGrant> effectivePolicySources(SubjectContext ctx, ObjectTarget target, Verb requested) {
        if (!sameDomain(ctx, target) || deniesObjectVerb(target, requested) || !policies.registeredTarget(target)) {
            return List.of();
        }
        var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(target.kind(), requested);
        var grants = satisfying.size() == 1
                ? policies.objectGrants(target, satisfying.iterator().next(), ctx.objectPolicyIds())
                : policies.objectGrantsForVerbs(target, satisfying, ctx.objectPolicyIds());
        boolean published = target.kind() != Kind.ACTION || policies.isPublishedAction(target);
        return grants.stream().filter(grant -> satisfying.contains(grant.verb())
                && (grant.verb() != Verb.EXECUTE || published)
                && AuthorizationWildcards.matches(target, grant)).toList();
    }

    private boolean deniesObjectVerb(ObjectTarget target, Verb requested) {
        return invalidObjectTarget(target) || policies.deniesRequestedVerb(target, requested);
    }

    private static boolean invalidObjectTarget(ObjectTarget target) {
        return target.kind() == Kind.SKILL || AuthorizationWildcards.isWildcardKey(target.kind(), target.id());
    }

    private static Decision unsupportedObjectPermission(Kind kind, Verb verb) {
        return objectForbidden("OBJECT_FORBIDDEN", "This object does not support the requested permission.", kind, verb);
    }

    private static Decision objectForbidden(String code, String reason, Kind kind, Verb verb) {
        return new Decision(false, code, reason,
                ObjectPermissionVocabulary.permissionParams(kind, verb, LocaleContextHolder.getLocale()));
    }

    private static OwnershipAdmission.Result ownership(SubjectContext ctx, ObjectTarget target, Verb verb, OwnerFacts facts) {
        return facts == null ? OwnershipAdmission.Result.PASS_TO_POLICY
                : OwnershipAdmission.decide(ctx.identity().userId(), target.kind(), verb, facts, false);
    }

    private static Decision privateDraft(Kind kind, Verb verb) {
        return objectForbidden("PRIVATE_DRAFT", "Only the authors may access this draft.", kind, verb);
    }

    private static boolean sameDomain(SubjectContext ctx, ObjectTarget target) {
        return ctx.identity().domainId().equals(target.domainId());
    }

    private static Decision limited() {
        return Decision.denied("CREDENTIAL_SCOPE", "This operation is outside the scope of this credential.");
    }

    private static Decision differentDomain() {
        return Decision.denied("DOMAIN_MISMATCH", "This resource belongs to a different domain.");
    }
}
