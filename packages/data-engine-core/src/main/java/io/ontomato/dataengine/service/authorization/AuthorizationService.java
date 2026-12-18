package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.bean.workflow.GrantScope;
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

        /** Single owner rule for whether an object or built-in product falls inside this visibility range. */
        public boolean admits(String objectId, String ownerId) {
            return admits(objectId, ownerId, null);
        }

        public boolean admits(String objectId, String ownerId, Collection<String> coauthorIds) {
            return all
                    || (objectId != null && objectIds != null && objectIds.contains(objectId))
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
    public record VerifiedIdentity(String domainId, String userId, CredentialLimit limit) {}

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
                    : new SubjectContext(new VerifiedIdentity(identity.domainId(), javaUserId, identity.limit()), roles,
                            policyRefsByRole, objectPolicyIds, managementPolicyIds, liveDataPermission, javaUserId, liveQueryContext);
        }
    }

    public record Decision(boolean allowed, String code, String reason) {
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
        if (!ctx.identity().limit().permits(request)) return limited();
        return switch (request) {
            case Entry entry -> decideEntry(ctx, entry);
            case ObjectAccess access -> decideObject(ctx, access);
            case PublishedObjectRead ignored -> Decision.ALLOWED;
            case Management(var operationId) -> decideManagement(ctx, operationId);
            case Data ignored -> Decision.ALLOWED;
            case Action ignored -> throw new AssertionError();
        };
    }

    public List<Decision> decideBatch(SubjectContext ctx, List<? extends Request> requests) {
        return requests.stream().map(request -> decide(ctx, request)).toList();
    }

    public Map<Verb, ObjectVisibilityRange> readObjectRanges(SubjectContext ctx, Kind kind, Set<Verb> verbs) {
        var ranges = new EnumMap<Verb, ObjectVisibilityRange>(Verb.class);
        var queryVerbs = new LinkedHashSet<Verb>();
        var allowedVerbs = new LinkedHashSet<Verb>();
        for (var verb : verbs) {
            if (!decide(ctx, new PublishedObjectRead(kind, verb)).allowed()) {
                ranges.put(verb, ObjectVisibilityRange.EMPTY);
                continue;
            }
            var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(kind, verb);
            var author = OwnershipAdmission.authorAllowed(kind, verb, false) ? ctx.identity().userId() : null;
            ranges.put(verb, new ObjectVisibilityRange(author, Set.of(), false));
            allowedVerbs.add(verb);
            queryVerbs.addAll(satisfying);
        }
        if (!queryVerbs.isEmpty()) {
            var keysByVerb = policies.objectKeysByVerb(ctx.identity().domainId(), kind, queryVerbs, ctx.objectPolicyIds());
            for (var verb : allowedVerbs) {
                var ids = new LinkedHashSet<String>();
                for (var stored : ObjectPermissionVocabulary.satisfyingStoredVerbs(kind, verb)) {
                    ids.addAll(keysByVerb.getOrDefault(stored, Set.of()));
                }
                var range = ranges.get(verb);
                ranges.put(verb, new ObjectVisibilityRange(range.authorId(), Set.copyOf(ids), range.all()));
            }
        }
        return ranges;
    }

    private Decision decideEntry(SubjectContext ctx, Entry entry) {
        var target = entry.target();
        if (!sameDomain(ctx, target)) return differentDomain();
        if (entry.ownerFacts() != null
                && OwnershipAdmission.decide(ctx.identity().userId(), Kind.ENTRY, Verb.ENTER, entry.ownerFacts(), false)
                        == OwnershipAdmission.Result.ALLOWED) {
            return Decision.ALLOWED;
        }
        return has(ctx, target, Verb.ENTER) ? Decision.ALLOWED
                : Decision.denied("ENTRY_FORBIDDEN", "You are not allowed to enter this application entry.");
    }

    private Decision decideObject(SubjectContext ctx, ObjectAccess access) {
        var target = access.target();
        if (!sameDomain(ctx, target)) return differentDomain();
        if (target.kind() == Kind.SKILL)
            return Decision.denied("OBJECT_FORBIDDEN", "Skill packages are managed through the skill library.");
        var ownership = access.ownerFacts() == null ? OwnershipAdmission.Result.PASS_TO_POLICY
                : OwnershipAdmission.decide(ctx.identity().userId(), target.kind(), access.verb(),
                        access.ownerFacts(), false);
        if (ownership == OwnershipAdmission.Result.PRIVATE_DRAFT)
            return Decision.denied("PRIVATE_DRAFT", "Only the authors may access this draft.");
        if (ownership == OwnershipAdmission.Result.ALLOWED) return Decision.ALLOWED;
        if (target.kind() == Kind.ACTION && access.verb() == Verb.VIEW) {
            if (has(ctx, target, Verb.EDIT) || standaloneAdmission(ctx, target).admitted()) return Decision.ALLOWED;
            return Decision.denied("OBJECT_FORBIDDEN", "You do not have the required permission for this object.");
        }
        if (hasSatisfying(ctx, target, access.verb())) return Decision.ALLOWED;
        if (target.kind() == Kind.PANEL && isDerivedReadVerb(target.kind(), access.verb()))
            return Decision.denied("PRODUCT_FORBIDDEN", "Product use Grant required");
        return Decision.denied("OBJECT_FORBIDDEN", "You do not have the required permission for this object.");
    }

    /**
     * Evaluates an object access decision against pre-fetched grants for the same target so batch
     * directory summaries run the exact same formal decision rules without per-object queries.
     */
    Decision decideObjectWithGrants(SubjectContext ctx, ObjectAccess access, List<ObjectGrant> preloadedGrants) {
        if (!ctx.identity().limit().permits(access)) return limited();
        var target = access.target();
        if (!sameDomain(ctx, target)) return differentDomain();
        if (target.kind() == Kind.SKILL)
            return Decision.denied("OBJECT_FORBIDDEN", "Skill packages are managed through the skill library.");
        var ownership = access.ownerFacts() == null ? OwnershipAdmission.Result.PASS_TO_POLICY
                : OwnershipAdmission.decide(ctx.identity().userId(), target.kind(), access.verb(),
                        access.ownerFacts(), false);
        if (ownership == OwnershipAdmission.Result.PRIVATE_DRAFT)
            return Decision.denied("PRIVATE_DRAFT", "Only the authors may access this draft.");
        if (ownership == OwnershipAdmission.Result.ALLOWED) return Decision.ALLOWED;
        var myPolicyIds = ctx.objectPolicyIds();
        if (target.kind() == Kind.ACTION && access.verb() == Verb.VIEW) {
            boolean hasEdit = preloadedGrants.stream()
                    .anyMatch(g -> g.verb() == Verb.EDIT && myPolicyIds.contains(g.policyId()));
            if (hasEdit || standaloneAdmissionFromGrants(ctx, target, preloadedGrants).admitted()) return Decision.ALLOWED;
            return Decision.denied("OBJECT_FORBIDDEN", "You do not have the required permission for this object.");
        }
        var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(target.kind(), access.verb());
        boolean allowed = !satisfying.isEmpty() && preloadedGrants.stream()
                .anyMatch(g -> satisfying.contains(g.verb()) && myPolicyIds.contains(g.policyId()));
        if (allowed) return Decision.ALLOWED;
        if (target.kind() == Kind.PANEL && isDerivedReadVerb(target.kind(), access.verb()))
            return Decision.denied("PRODUCT_FORBIDDEN", "Product use Grant required");
        return Decision.denied("OBJECT_FORBIDDEN", "You do not have the required permission for this object.");
    }

    /**
     * Resolves the actually applicable standalone execution scopes for an action from pre-fetched grants
     * using the same ownership, credential limit, and relative-scope root resolution as {@link #decideAction}.
     */
    List<GrantScope> applicableActionScopes(SubjectContext ctx, ObjectTarget target, List<ObjectGrant> preloadedGrants,
            OwnerFacts ownerFacts) {
        var actionReq = new Action(target, new Standalone(), ExecutionTarget.LIVE, ownerFacts);
        if (!ctx.identity().limit().permits(actionReq) || !sameDomain(ctx, target)) return List.of();
        var owner = ownerFacts == null ? OwnershipAdmission.Result.PASS_TO_POLICY
                : OwnershipAdmission.decide(ctx.identity().userId(), Kind.ACTION, Verb.EXECUTE, ownerFacts, false);
        if (owner == OwnershipAdmission.Result.PRIVATE_DRAFT) return List.of();
        if (owner == OwnershipAdmission.Result.ALLOWED) return List.of(GrantScope.ALL);
        var myPolicyIds = ctx.objectPolicyIds();
        var scopes = new LinkedHashSet<GrantScope>();
        for (var grant : preloadedGrants) {
            if (grant.verb() != Verb.EXECUTE || grant.scope() == null || !myPolicyIds.contains(grant.policyId())) continue;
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
        boolean administrator = ctx.roles().administrator();
        var granted = administrator || required.isEmpty() ? Set.<String>of()
                : policies.managementOperations(ctx.identity().domainId(), ctx.managementPolicyIds());
        var decisions = new LinkedHashMap<String, Decision>();
        for (var operation : required) {
            var decision = !ctx.identity().limit().permits(new Management(operation.id())) ? limited()
                    : administrator || granted.contains(operation.id())
                            ? Decision.ALLOWED : managementForbidden();
            decisions.put(operation.id(), decision);
        }
        return decisions;
    }

    private static Decision managementForbidden() {
        var copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
        return Decision.denied("MANAGEMENT_FORBIDDEN", copy.get("authorization.managementForbidden"));
    }

    public ActionDecision decideAction(SubjectContext ctx, Action action) {
        if (!ctx.identity().limit().permits(action)) return new ActionDecision(limited(), Admission.DENIED);
        if (!sameDomain(ctx, action.target())) return new ActionDecision(differentDomain(), Admission.DENIED);
        var identity = ctx.identity();
        var owner = OwnershipAdmission.decide(identity.userId(), Kind.ACTION, Verb.EXECUTE, action.ownerFacts(),
                action.execution().testing());
        if (owner == OwnershipAdmission.Result.PRIVATE_DRAFT)
            return new ActionDecision(Decision.denied("PRIVATE_DRAFT", "Only the authors may access this draft."), Admission.DENIED);

        Admission admission = switch (action.path()) {
            case WorkflowStep step -> workflow.stepAdmissions(identity.userId(), identity.domainId(),
                    step.workflowId(), step.version()).getOrDefault(step.stepNo(), Admission.DENIED);
            case Standalone ignored -> owner == OwnershipAdmission.Result.ALLOWED
                    ? Admission.ALL : standaloneAdmission(ctx, action.target());
        };
        return new ActionDecision(admission.admitted() ? Decision.ALLOWED
                : Decision.denied("ACTION_NOT_GRANTED", "You are not allowed to execute this action."), admission);
    }

    private Admission standaloneAdmission(SubjectContext ctx, ObjectTarget target) {
        return standaloneAdmissionFromGrants(ctx, target, policies.objectGrants(target, Verb.EXECUTE, ctx.objectPolicyIds()));
    }

    private Admission standaloneAdmissionFromGrants(SubjectContext ctx, ObjectTarget target, List<ObjectGrant> grants) {
        var myPolicyIds = ctx.objectPolicyIds();
        var matches = new ArrayList<Match>();
        for (var grant : grants) {
            if (grant.verb() != Verb.EXECUTE || grant.scope() == null || !myPolicyIds.contains(grant.policyId())) continue;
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
        if (!decision.allowed()) throw new org.springframework.web.server.ResponseStatusException(
                org.springframework.http.HttpStatus.FORBIDDEN, decision.reason());
        return data.getDataPermission(ctx.identity().userId(), ctx.identity().domainId());
    }

    private boolean has(SubjectContext ctx, ObjectTarget target, Verb verb) {
        return !policies.objectGrants(target, verb, ctx.objectPolicyIds()).isEmpty();
    }

    private boolean hasSatisfying(SubjectContext ctx, ObjectTarget target, Verb verb) {
        var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(target.kind(), verb);
        if (satisfying.isEmpty()) return false;
        if (satisfying.size() == 1) return has(ctx, target, satisfying.iterator().next());
        return !policies.objectGrantsForVerbs(target, satisfying, ctx.objectPolicyIds()).isEmpty();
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
