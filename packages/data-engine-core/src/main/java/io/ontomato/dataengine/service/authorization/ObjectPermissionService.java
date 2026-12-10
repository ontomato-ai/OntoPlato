package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/**
 * Unified owner read/write service for object permission vocabulary, summaries, details, and changes.
 */
@Service
public class ObjectPermissionService {
    public record SummaryTargetInput(Kind kind, String id, String name, OwnerFacts ownerFacts, boolean fixedDistribution) {}
    public record DetailTargetInput(Kind kind, String id, String name, OwnerFacts ownerFacts, boolean fixedDistribution,
                                    Map<String, List<EntryRef>> entriesByPolicy) {}
    public record ChangeInput(Kind kind, String id, String action, String policyId,
                              Verb level, Boolean enabled, Boolean execute, GrantScope scope, List<GrantScope> scopes,
                              Boolean edit, OwnerFacts ownerFacts, Boolean fixedDistribution) {
        public ChangeInput(Kind kind, String id, String action, String policyId,
                           Verb level, Boolean enabled, Boolean execute, GrantScope scope, Boolean edit) {
            this(kind, id, action, policyId, level, enabled, execute, scope, null, edit, null, null);
        }
    }

    public record EntryRef(String id, String label) {}
    public record RoleRef(String id, String name) {}
    public record AuthorRef(String id, String name) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record DomainWideSummary(boolean supported, boolean enabled, boolean fixedDistribution,
                                    String level, String levelLabel, GrantScope scope, String scopeLabel,
                                    String statusLabel) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record MyPermissionSummary(boolean hasAccess, String level, String levelLabel,
                                      List<GrantScope> executeScopes, Boolean edit) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record ObjectPermissionSummary(String kind, String kindLabel, String id, String name,
                                          boolean fixedDistribution, DomainWideSummary domainWide,
                                          MyPermissionSummary myPermission) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record DomainWideRow(boolean supported, boolean enabled, String level, String levelLabel,
                                GrantScope scope, List<GrantScope> scopes, String scopeLabel, int affectedUserCount, String hint) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record AuthorRow(List<AuthorRef> authors, String levelLabel, int userCount) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PlatformBuiltinRow(String label, String levelLabel) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PolicyGrantRow(String policyId, String policyName,
                                 String level, String levelLabel,
                                 Boolean execute, GrantScope scope, List<GrantScope> scopes, String scopeLabel, Boolean edit,
                                 List<RoleRef> roles, int affectedUserCount, List<EntryRef> entries) {}

    public record CandidatePolicy(String id, String name, List<RoleRef> roles, int affectedUserCount) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record ActionTargetMeta(String className, String keyField) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record ObjectPermissionDetail(
            String kind,
            String kindLabel,
            String id,
            String name,
            boolean canManage,
            boolean fixedDistribution,
            ObjectPermissionVocabulary.KindDescriptor kindDescriptor,
            List<ObjectPermissionVocabulary.ScopeOption> scopes,
            Map<String, String> labels,
            DomainWideRow domainWide,
            AuthorRow authorRow,
            PlatformBuiltinRow platformBuiltinRow,
            List<PolicyGrantRow> policies,
            List<CandidatePolicy> candidatePolicies,
            ActionTargetMeta actionTarget) {}

    public record ChangeResult(String kind, String id, String policyId, String action, boolean changed) {}

    private record ResolvedObject(ObjectTarget target, String name, OwnerFacts ownerFacts,
                                  boolean fixedDistribution, ActionTargetMeta actionTarget) {}

    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final JdbcAuthorizationStore store;
    private final AuthorizationSubjects subjects;
    private final MemberPrincipalDirectory principals;
    private final ApplicationCatalog applications;
    private final ActionDao actions;
    private final MetricViewDao metrics;
    private final FunctionDao functions;
    private final WorkflowDao workflows;
    private final TaskStore triggers;

    public ObjectPermissionService(
            AuthorizationService authorization,
            AuthorizationPolicies policies,
            JdbcAuthorizationStore store,
            AuthorizationSubjects subjects,
            MemberPrincipalDirectory principals,
            ApplicationCatalog applications,
            ActionDao actions,
            MetricViewDao metrics,
            FunctionDao functions,
            WorkflowDao workflows,
            TaskStore triggers) {
        this.authorization = authorization;
        this.policies = policies;
        this.store = store;
        this.subjects = subjects;
        this.principals = principals;
        this.applications = applications;
        this.actions = actions;
        this.metrics = metrics;
        this.functions = functions;
        this.workflows = workflows;
        this.triggers = triggers;
    }

    public ObjectPermissionVocabulary.VocabularyView vocabulary(GovernancePanelCopy copy) {
        return ObjectPermissionVocabulary.describe(copy);
    }

    public List<ObjectPermissionSummary> summaries(SubjectContext ctx, List<SummaryTargetInput> inputs, GovernancePanelCopy copy) {
        if (inputs == null || inputs.isEmpty()) return List.of();
        String domainId = ctx.identity().domainId();
        String domainPolicyId = store.domainPolicy(domainId).policyId();

        var resolved = new ArrayList<ResolvedObject>(inputs.size());
        var idsByKind = new LinkedHashMap<Kind, Set<String>>();
        for (var input : inputs) {
            var item = resolveObject(domainId, input.kind(), input.id(), input.name(), input.ownerFacts(),
                    input.fixedDistribution(), copy, false);
            resolved.add(item);
            idsByKind.computeIfAbsent(item.target().kind(), ignored -> new LinkedHashSet<>()).add(item.target().id());
        }

        var queryPolicies = new LinkedHashSet<String>(ctx.objectPolicyIds());
        queryPolicies.add(domainPolicyId);
        var grantsByKey = new LinkedHashMap<ObjectTarget, List<ObjectGrant>>();
        for (var entry : idsByKind.entrySet()) {
            for (var grant : store.objectGrantsForTargets(domainId, entry.getKey(), entry.getValue(), queryPolicies)) {
                grantsByKey.computeIfAbsent(grant.target(), ignored -> new ArrayList<>()).add(grant);
            }
        }

        var result = new ArrayList<ObjectPermissionSummary>(resolved.size());
        for (var item : resolved) {
            var target = item.target();
            var kind = target.kind();
            var grants = grantsByKey.getOrDefault(target, List.of());
            var domainGrants = grants.stream().filter(g -> domainPolicyId.equals(g.policyId())).toList();
            var domainSummary = buildDomainWideSummary(kind, item.fixedDistribution(), domainGrants, copy);
            var mySummary = buildMyPermissionSummary(ctx, item, grants, copy);
            result.add(new ObjectPermissionSummary(
                    kind.name(),
                    ObjectPermissionVocabulary.kindLabel(kind, copy),
                    target.id(),
                    item.name(),
                    item.fixedDistribution(),
                    domainSummary,
                    mySummary));
        }
        return result;
    }

    public ObjectPermissionDetail detail(SubjectContext ctx, DetailTargetInput input, GovernancePanelCopy copy) {
        String domainId = ctx.identity().domainId();
        var item = resolveObject(domainId, input.kind(), input.id(), input.name(), input.ownerFacts(),
                input.fixedDistribution(), copy, true);
        var target = item.target();
        var kind = target.kind();
        var subjectForCheck = usesJavaUserId(kind) ? ctx.asJavaUser() : ctx;

        boolean canReadPolicies = policies.canReadPolicies(ctx);
        boolean canEdit = authorization.decide(subjectForCheck, new ObjectAccess(target, Verb.EDIT, item.ownerFacts())).allowed();
        if (item.ownerFacts().state() == DefinitionState.DRAFT
                && OwnershipAdmission.decide(subjectForCheck.identity().userId(), kind, Verb.EDIT, item.ownerFacts(), false)
                        == OwnershipAdmission.Result.PRIVATE_DRAFT) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Only the authors may access this draft.");
        }
        if (!canEdit && !canReadPolicies) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "You do not have permission to view this object's permissions.");
        }

        boolean canManage = policies.canManagePolicies(ctx);
        String domainPolicyId = store.domainPolicy(domainId).policyId();
        var allGrants = store.namedObjectGrants(target);

        var domainGrants = new ArrayList<NamedObjectGrant>();
        var ordinaryByPolicy = new LinkedHashMap<String, List<NamedObjectGrant>>();
        for (var grant : allGrants) {
            if (domainPolicyId.equals(grant.policyId())) {
                domainGrants.add(grant);
            } else {
                ordinaryByPolicy.computeIfAbsent(grant.policyId(), ignored -> new ArrayList<>()).add(grant);
            }
        }

        var candidates = canManage ? store.objectPolicyCandidates(domainId) : List.<AuthorizationPolicies.ObjectPolicyCandidate>of();
        var candidateList = candidates.stream().filter(c -> !ordinaryByPolicy.containsKey(c.id())).toList();

        var allPolicyIds = new LinkedHashSet<String>(ordinaryByPolicy.keySet());
        candidateList.forEach(c -> allPolicyIds.add(c.id()));

        var rolesByPolicy = store.policyRoles(domainId, allPolicyIds);
        var allRoleIds = rolesByPolicy.values().stream()
                .flatMap(Collection::stream).map(JdbcAuthorizationStore.RoleName::id)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        var usersByRole = effectiveUsersByRole(domainId, allRoleIds);

        var domainRow = item.fixedDistribution()
                ? new DomainWideRow(false, false, null, copy.get("objectPerm.notOpen"), null, null, null, 0, null)
                : buildDomainWideRow(kind, domainGrants, store.activeDomainMemberCount(domainId), copy);
        var authorRow = buildAuthorRow(domainId, kind, item.ownerFacts(), copy);
        var builtinRow = item.fixedDistribution()
                ? new PlatformBuiltinRow(copy.get("objectPerm.platformBuiltin"), copy.get("objectPerm.platformBuiltinLevel"))
                : null;

        var entriesMap = input.entriesByPolicy() == null ? Map.<String, List<EntryRef>>of() : input.entriesByPolicy();
        var policyRows = new ArrayList<PolicyGrantRow>(ordinaryByPolicy.size());
        for (var entry : ordinaryByPolicy.entrySet()) {
            String policyId = entry.getKey();
            var grants = entry.getValue();
            String policyName = grants.getFirst().policyName();
            if (policyName == null || policyName.isBlank()) policyName = policyId;
            var roles = rolesByPolicy.getOrDefault(policyId, List.of()).stream()
                    .map(r -> new RoleRef(r.id(), r.name())).toList();
            int affectedUsers = countDistinctUsers(roles, usersByRole);
            var usedEntries = entriesMap.getOrDefault(policyId, List.of());

            if (kind == Kind.ACTION) {
                var execScopes = grants.stream()
                        .filter(g -> g.verb() == Verb.EXECUTE && g.scope() != null)
                        .map(NamedObjectGrant::scope)
                        .distinct()
                        .toList();
                boolean hasExecute = !execScopes.isEmpty();
                boolean hasEdit = grants.stream().anyMatch(g -> g.verb() == Verb.EDIT);
                if (!hasExecute && !hasEdit) continue;
                var verbs = new LinkedHashSet<Verb>();
                if (hasExecute) verbs.add(Verb.EXECUTE);
                if (hasEdit) verbs.add(Verb.EDIT);
                var firstScope = execScopes.isEmpty() ? null : execScopes.getFirst();
                var scopeLabel = execScopes.isEmpty() ? null : execScopes.stream()
                        .map(s -> ObjectPermissionVocabulary.scopeLabel(s, copy))
                        .collect(Collectors.joining(copy.get("objectPerm.listSeparator")));
                policyRows.add(new PolicyGrantRow(
                        policyId, policyName,
                        null, ObjectPermissionVocabulary.grantLevelLabel(kind, verbs, execScopes, copy),
                        hasExecute, firstScope, hasExecute ? execScopes : null,
                        scopeLabel,
                        hasEdit, roles, affectedUsers, usedEntries));
            } else {
                var verbs = grants.stream().map(NamedObjectGrant::verb).collect(Collectors.toSet());
                var highest = ObjectPermissionVocabulary.highestLevel(kind, verbs);
                if (highest == null) continue;
                policyRows.add(new PolicyGrantRow(
                        policyId, policyName,
                        highest.name(), ObjectPermissionVocabulary.verbLabel(highest, copy),
                        null, null, null, null, null,
                        roles, affectedUsers, usedEntries));
            }
        }

        var candidatePolicies = candidateList.stream().map(c -> {
            var roles = rolesByPolicy.getOrDefault(c.id(), List.of()).stream()
                    .map(r -> new RoleRef(r.id(), r.name())).toList();
            return new CandidatePolicy(c.id(), c.name(), roles, countDistinctUsers(roles, usersByRole));
        }).toList();

        var vocab = ObjectPermissionVocabulary.describe(copy);
        var kindDescriptor = vocab.kinds().stream()
                .filter(d -> d.kind().equals(kind.name())).findFirst().orElseThrow();

        return new ObjectPermissionDetail(
                kind.name(),
                ObjectPermissionVocabulary.kindLabel(kind, copy),
                target.id(),
                item.name(),
                canManage,
                item.fixedDistribution(),
                kindDescriptor,
                vocab.scopes(),
                vocab.labels(),
                domainRow,
                authorRow,
                builtinRow,
                policyRows,
                candidatePolicies,
                item.actionTarget());
    }

    public ChangeResult change(SubjectContext ctx, ChangeInput input, GovernancePanelCopy copy) {
        if (input == null || input.kind() == null || input.id() == null || input.id().isBlank()
                || input.action() == null || input.action().isBlank()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Object kind, id and action are required.");
        }
        var manage = authorization.decide(ctx, new Management(AuthorizationPolicies.CHANGE));
        if (!manage.allowed()) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, manage.reason());
        }
        String domainId = ctx.identity().domainId();
        var target = new ObjectTarget(domainId, input.kind(), input.id().trim());

        // Enforce existence, domain ownership, fixed-distribution refusal, and private-draft isolation.
        if (isJavaOwned(input.kind())) {
            var item = resolveJavaObject(domainId, input.kind(), target.id(), copy, true);
            target = item.target();
            if (item.fixedDistribution()) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Platform built-in definitions have fixed distribution and cannot be changed.");
            }
            var subjectForCheck = usesJavaUserId(target.kind()) ? ctx.asJavaUser() : ctx;
            if (item.ownerFacts().state() == DefinitionState.DRAFT
                    && OwnershipAdmission.decide(subjectForCheck.identity().userId(), target.kind(), Verb.EDIT,
                            item.ownerFacts(), false) == OwnershipAdmission.Result.PRIVATE_DRAFT) {
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Only the authors may access this draft.");
            }
        } else {
            if (input.ownerFacts() == null) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Target owner facts are required to change permissions for " + input.kind() + ".");
            }
            if (Boolean.TRUE.equals(input.fixedDistribution())) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Platform built-in definitions have fixed distribution and cannot be changed.");
            }
            if (input.ownerFacts().state() == DefinitionState.DRAFT
                    && OwnershipAdmission.decide(ctx.identity().userId(), target.kind(), Verb.EDIT,
                            input.ownerFacts(), false) == OwnershipAdmission.Result.PRIVATE_DRAFT) {
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Only the authors may access this draft.");
            }
        }

        Kind targetKind = target.kind();
        String domainPolicyId = store.domainPolicy(domainId).policyId();
        return switch (input.action()) {
            case "setDomainWide" -> {
                if (input.enabled() == null)
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "enabled is required for setDomainWide.");
                if (targetKind == Kind.ACTION && Boolean.TRUE.equals(input.enabled())) {
                    List<GrantScope> scopesToWrite = resolveExplicitActionScopes(input);
                    if (scopesToWrite.isEmpty())
                        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "scope is required when enabling domain-wide action execution.");
                    policies.setActionExecute(ctx, domainPolicyId, target, scopesToWrite, copy);
                } else {
                    policies.setDomainWide(ctx, target, input.enabled(), input.scope(), copy);
                }
                yield new ChangeResult(targetKind.name(), target.id(), domainPolicyId, input.action(), true);
            }
            case "setPolicyGrant" -> {
                String policyId = requireOrdinaryPolicy(input.policyId(), domainPolicyId);
                if (targetKind == Kind.ACTION) {
                    if (input.execute() == null && input.edit() == null) {
                        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "execute or edit is required for action setPolicyGrant.");
                    }
                    if (input.execute() != null) {
                        if (Boolean.TRUE.equals(input.execute())) {
                            List<GrantScope> scopesToWrite = resolveExplicitActionScopes(input);
                            if (scopesToWrite.isEmpty()) {
                                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                                        "An explicit scope is required when granting action execution.");
                            }
                            policies.setActionExecute(ctx, policyId, target, scopesToWrite, copy);
                        } else {
                            policies.setActionExecute(ctx, policyId, target, List.of(), copy);
                        }
                    }
                    if (input.edit() != null) {
                        policies.setActionEdit(ctx, policyId, target, input.edit());
                    }
                } else {
                    if (input.level() == null)
                        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "level is required for setPolicyGrant.");
                    policies.setObjectLevel(ctx, policyId, target, input.level());
                }
                yield new ChangeResult(targetKind.name(), target.id(), policyId, input.action(), true);
            }
            case "removePolicyGrant" -> {
                String policyId = requireOrdinaryPolicy(input.policyId(), domainPolicyId);
                if (targetKind == Kind.ACTION) {
                    policies.removeActionPolicyGrant(ctx, policyId, target);
                } else {
                    policies.setObjectLevel(ctx, policyId, target, null);
                }
                yield new ChangeResult(targetKind.name(), target.id(), policyId, input.action(), true);
            }
            default -> throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Unknown object permission action: " + input.action());
        };
    }

    private static List<GrantScope> resolveExplicitActionScopes(ChangeInput input) {
        if (input.scopes() != null && !input.scopes().isEmpty()) {
            var list = new ArrayList<GrantScope>();
            for (var s : input.scopes()) {
                if (s == null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Action scope cannot be null.");
                list.add(s);
            }
            return list;
        }
        return input.scope() != null ? List.of(input.scope()) : List.of();
    }

    public SubjectContext resolveMemberSubject(String domainId, String userId) {
        return authorization.resolveSubject(new VerifiedIdentity(domainId, userId, CredentialLimit.UNRESTRICTED));
    }

    public boolean isActionScopeApplicable(SubjectContext memberSubject, ObjectTarget target, String policyId, GrantScope scope) {
        return authorization.isScopeApplicable(memberSubject, target, policyId, scope);
    }

    public record AuthoredObject(Kind kind, String id, String name) {}

    /** Lists Java-owned objects in the domain authored or co-authored by the given Java user ID. */
    public List<AuthoredObject> authoredJavaObjects(String domainId, String userId, GovernancePanelCopy copy) {
        if (userId == null || userId.isBlank()) return List.of();
        var items = new ArrayList<AuthoredObject>();
        if (actions != null) {
            var rows = actions.queryList(null, null, null, domainId);
            if (rows != null) {
                for (Object[] row : rows) {
                    if (row == null || row.length == 0 || !(row[0] instanceof Action a) || a.getId() == null) continue;
                    if (isAuthor(userId, ActionAuthorization.ownership(a))) {
                        items.add(new AuthoredObject(Kind.ACTION, a.getId(), nonBlank(a.getName(), a.getId())));
                    }
                }
            }
        }
        if (metrics != null) {
            var rows = metrics.queryList(null, null, null, domainId);
            if (rows != null) {
                for (Object[] row : rows) {
                    if (row == null || row.length == 0 || !(row[0] instanceof MetricView m) || m.getId() == null) continue;
                    if (isAuthor(userId, CapabilityDefinitions.access(m, Verb.EDIT).ownerFacts())) {
                        items.add(new AuthoredObject(Kind.METRIC, m.getId(), nonBlank(m.getName(), m.getId())));
                    }
                }
            }
        }
        if (functions != null) {
            for (String op : List.of(Function.OPERATION_READ, Function.OPERATION_WRITE)) {
                var rows = functions.queryList(op, null, domainId);
                if (rows == null) continue;
                for (Function fn : rows) {
                    if (fn == null || fn.getId() == null) continue;
                    if (isAuthor(userId, CapabilityDefinitions.access(fn, Verb.EDIT).ownerFacts())) {
                        items.add(new AuthoredObject(CapabilityDefinitions.functionKind(fn.getOperation()),
                                fn.getId(), nonBlank(fn.getName(), fn.getId())));
                    }
                }
            }
        }
        if (workflows != null) {
            var rows = workflows.queryList(null, domainId);
            if (rows != null) {
                for (Workflow wf : rows) {
                    if (wf == null || wf.getId() == null) continue;
                    if (isAuthor(userId, CapabilityDefinitions.access(wf, Verb.EDIT).ownerFacts())) {
                        items.add(new AuthoredObject(Kind.WORKFLOW, wf.getId(), nonBlank(wf.getName(), wf.getId())));
                    }
                }
            }
        }
        if (triggers != null) {
            for (Trigger trigger : triggers.candidates(domainId, null, null, null)) {
                if (trigger == null || trigger.id() == null) continue;
                if (isAuthor(userId, CapabilityDefinitions.access(trigger, Verb.EDIT).ownerFacts())) {
                    items.add(new AuthoredObject(Kind.TRIGGER, trigger.id(), nonBlank(trigger.definition().title(), trigger.id())));
                }
            }
        }
        if (applications != null) {
            for (var app : applications.all()) {
                String id = app.getString("id");
                if (id == null || id.isBlank() || !Objects.equals(domainId, app.getString("domainId"))) continue;
                String ownerId = app.getString("ownerUserId");
                var coauthors = app.getList("coauthorIds", String.class);
                var facts = new OwnerFacts(ownerId == null || ownerId.isBlank() ? null : ownerId,
                        DefinitionState.PUBLISHED, coauthors == null ? List.of() : coauthors);
                if (isAuthor(userId, facts)) {
                    items.add(new AuthoredObject(Kind.APPLICATION, id, localizedAppName(app.getJSONObject("names"), id, copy)));
                }
            }
        }
        return items;
    }

    private static boolean isAuthor(String userId, OwnerFacts facts) {
        return userId.equals(facts.ownerId()) || facts.coauthorIds().contains(userId);
    }

    public Map<String, Set<String>> effectiveUsersByRole(String domainId, Set<String> roleIds) {
        if (roleIds == null || roleIds.isEmpty()) return Map.of();
        var merged = new LinkedHashMap<String, Set<String>>();
        store.directRoleUserIds(domainId, roleIds).forEach((roleId, users) ->
                merged.computeIfAbsent(roleId, ignored -> new LinkedHashSet<>()).addAll(users));
        subjects.organizationRoleUsers(domainId, roleIds).forEach((roleId, users) ->
                merged.computeIfAbsent(roleId, ignored -> new LinkedHashSet<>()).addAll(users));
        var domainPolicy = store.domainPolicy(domainId);
        if (domainPolicy != null && roleIds.contains(domainPolicy.roleId())) {
            merged.computeIfAbsent(domainPolicy.roleId(), ignored -> new LinkedHashSet<>())
                    .addAll(store.activeDomainMemberIds(domainId));
        }
        return merged;
    }

    public int countPolicyAffectedUsers(String domainId, Set<String> roleIds) {
        if (roleIds == null || roleIds.isEmpty()) return 0;
        var usersByRole = effectiveUsersByRole(domainId, roleIds);
        var distinct = new LinkedHashSet<String>();
        for (String roleId : roleIds) {
            distinct.addAll(usersByRole.getOrDefault(roleId, Set.of()));
        }
        return distinct.size();
    }

    private static int countDistinctUsers(List<RoleRef> roles, Map<String, Set<String>> usersByRole) {
        var distinct = new LinkedHashSet<String>();
        for (var role : roles) {
            distinct.addAll(usersByRole.getOrDefault(role.id(), Set.of()));
        }
        return distinct.size();
    }

    private DomainWideSummary buildDomainWideSummary(Kind kind, boolean fixedDistribution,
            List<ObjectGrant> domainGrants, GovernancePanelCopy copy) {
        boolean supported = ObjectPermissionVocabulary.supportsDomainWide(kind);
        if (fixedDistribution) {
            return new DomainWideSummary(false, false, true, null,
                    copy.get("objectPerm.platformBuiltin"), null, null, copy.get("objectPerm.platformBuiltin"));
        }
        if (!supported || domainGrants.isEmpty()) {
            return new DomainWideSummary(supported, false, false, null, null, null, null, copy.get("objectPerm.no"));
        }
        if (kind == Kind.ACTION) {
            var execScopes = domainGrants.stream()
                    .filter(g -> g.verb() == Verb.EXECUTE && g.scope() != null)
                    .map(ObjectGrant::scope)
                    .distinct()
                    .toList();
            if (execScopes.isEmpty()) {
                return new DomainWideSummary(true, false, false, null, null, null, null, copy.get("objectPerm.no"));
            }
            var firstScope = execScopes.getFirst();
            var scopeLabel = execScopes.stream()
                    .map(s -> ObjectPermissionVocabulary.scopeLabel(s, copy))
                    .collect(Collectors.joining(copy.get("objectPerm.listSeparator")));
            return new DomainWideSummary(true, true, false, Verb.EXECUTE.name(),
                    ObjectPermissionVocabulary.actionExecuteLabel(execScopes, copy),
                    firstScope, scopeLabel,
                    copy.get("objectPerm.yes"));
        }
        var verbs = domainGrants.stream().map(ObjectGrant::verb).collect(Collectors.toSet());
        var level = ObjectPermissionVocabulary.highestLevel(kind, verbs);
        if (level == null) {
            return new DomainWideSummary(true, false, false, null, null, null, null, copy.get("objectPerm.no"));
        }
        return new DomainWideSummary(true, true, false, level.name(),
                ObjectPermissionVocabulary.verbLabel(level, copy), null, null, copy.get("objectPerm.yes"));
    }

    private MyPermissionSummary buildMyPermissionSummary(SubjectContext ctx, ResolvedObject item,
            List<ObjectGrant> allGrants, GovernancePanelCopy copy) {
        var target = item.target();
        var kind = target.kind();
        var subject = usesJavaUserId(kind) ? ctx.asJavaUser() : ctx;

        if (kind == Kind.ACTION) {
            boolean canEdit = authorization.decideObjectWithGrants(subject,
                    new ObjectAccess(target, Verb.EDIT, item.ownerFacts()), allGrants).allowed();
            var scopes = authorization.applicableActionScopes(subject, target, allGrants, item.ownerFacts());
            var verbs = new LinkedHashSet<Verb>();
            if (!scopes.isEmpty()) verbs.add(Verb.EXECUTE);
            if (canEdit) verbs.add(Verb.EDIT);
            boolean hasAccess = !verbs.isEmpty();
            String label = hasAccess
                    ? ObjectPermissionVocabulary.grantLevelLabel(kind, verbs, scopes, copy)
                    : copy.get("objectPerm.none");
            return new MyPermissionSummary(hasAccess, null, label, scopes, canEdit);
        }

        var spec = ObjectPermissionVocabulary.spec(kind);
        Verb highest = null;
        if (spec != null) {
            for (var level : spec.ladder()) {
                boolean allowed = item.fixedDistribution() && FixedProductAccess.allows(kind, level)
                        || authorization.decideObjectWithGrants(subject,
                                new ObjectAccess(target, level, item.ownerFacts()), allGrants).allowed();
                if (allowed) highest = level;
            }
        }
        if (highest == null) {
            return new MyPermissionSummary(false, null, copy.get("objectPerm.none"), null, null);
        }
        return new MyPermissionSummary(true, highest.name(),
                ObjectPermissionVocabulary.verbLabel(highest, copy), null, null);
    }

    private DomainWideRow buildDomainWideRow(Kind kind, List<NamedObjectGrant> domainGrants,
            int domainMembers, GovernancePanelCopy copy) {
        boolean supported = ObjectPermissionVocabulary.supportsDomainWide(kind);
        if (!supported) {
            return new DomainWideRow(false, false, null, copy.get("objectPerm.notOpen"), null, null, null, 0,
                    copy.get("objectPerm.editOnlyDomainHint"));
        }
        if (kind == Kind.ACTION) {
            var execScopes = domainGrants.stream()
                    .filter(g -> g.verb() == Verb.EXECUTE && g.scope() != null)
                    .map(NamedObjectGrant::scope)
                    .distinct()
                    .toList();
            if (execScopes.isEmpty()) {
                return new DomainWideRow(true, false, null, copy.get("objectPerm.notOpen"), null, null, null, 0, null);
            }
            var firstScope = execScopes.getFirst();
            var scopeLabel = execScopes.stream()
                    .map(s -> ObjectPermissionVocabulary.scopeLabel(s, copy))
                    .collect(Collectors.joining(copy.get("objectPerm.listSeparator")));
            return new DomainWideRow(true, true, Verb.EXECUTE.name(),
                    ObjectPermissionVocabulary.actionExecuteLabel(execScopes, copy),
                    firstScope, execScopes, scopeLabel,
                    domainMembers, null);
        }
        var verbs = domainGrants.stream().map(NamedObjectGrant::verb).collect(Collectors.toSet());
        var level = ObjectPermissionVocabulary.highestLevel(kind, verbs);
        if (level == null) {
            return new DomainWideRow(true, false, null, copy.get("objectPerm.notOpen"), null, null, null, 0, null);
        }
        return new DomainWideRow(true, true, level.name(), ObjectPermissionVocabulary.verbLabel(level, copy),
                null, null, null, domainMembers, null);
    }

    private AuthorRow buildAuthorRow(String domainId, Kind kind, OwnerFacts facts, GovernancePanelCopy copy) {
        var ids = new LinkedHashSet<String>();
        if (facts.ownerId() != null && !facts.ownerId().isBlank()) ids.add(facts.ownerId());
        for (String coauthor : facts.coauthorIds()) {
            if (coauthor != null && !coauthor.isBlank()) ids.add(coauthor);
        }
        if (ids.isEmpty()) return null;
        var names = principals.principalNames(domainId, List.copyOf(ids));
        var authors = ids.stream()
                .map(id -> new AuthorRef(id, names.getOrDefault(id, id)))
                .toList();
        return new AuthorRow(authors, ObjectPermissionVocabulary.authorLevelLabel(kind, copy), authors.size());
    }

    private ResolvedObject resolveObject(String domainId, Kind kind, String id, String providedName,
            OwnerFacts providedOwnerFacts, boolean fixedDistribution, GovernancePanelCopy copy, boolean requireExists) {
        if (kind == null || id == null || id.isBlank() || ObjectPermissionVocabulary.spec(kind) == null) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A valid object kind and id are required.");
        }
        if (isJavaOwned(kind)) {
            return resolveJavaObject(domainId, kind, id.trim(), copy, requireExists);
        }
        if (providedOwnerFacts == null) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Owner facts are required for " + kind + ".");
        }
        String name = providedName == null || providedName.isBlank() ? id.trim() : providedName.trim();
        return new ResolvedObject(new ObjectTarget(domainId, kind, id.trim()), name, providedOwnerFacts, fixedDistribution, null);
    }

    private ResolvedObject resolveJavaObject(String domainId, Kind kind, String id, GovernancePanelCopy copy, boolean requireExists) {
        return switch (kind) {
            case ACTION -> {
                var row = actions.queryById(id);
                var action = row != null && row.length > 0 && row[0] instanceof Action a && domainId.equals(a.getDomainId()) ? a : null;
                if (action == null) {
                    if (requireExists) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Action not found.");
                    yield new ResolvedObject(new ObjectTarget(domainId, kind, id), id,
                            new OwnerFacts(null, DefinitionState.PUBLISHED), false, null);
                }
                var target = action.getTarget();
                var meta = target != null && target.className() != null && !target.className().isBlank()
                        ? new ActionTargetMeta(target.className(), target.keyParameter()) : null;
                yield new ResolvedObject(new ObjectTarget(domainId, kind, id),
                        nonBlank(action.getName(), id), ActionAuthorization.ownership(action), false, meta);
            }
            case METRIC -> {
                var row = metrics.queryById(id, domainId);
                var metric = row != null && row.length > 0 && row[0] instanceof MetricView m ? m : null;
                if (metric == null) {
                    if (requireExists) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Metric not found.");
                    yield new ResolvedObject(new ObjectTarget(domainId, kind, id), id,
                            new OwnerFacts(null, DefinitionState.PUBLISHED), false, null);
                }
                yield new ResolvedObject(new ObjectTarget(domainId, kind, id),
                        nonBlank(metric.getName(), id), CapabilityDefinitions.access(metric, Verb.EDIT).ownerFacts(), false, null);
            }
            case READ_FUNCTION, WRITE_FUNCTION -> {
                var fn = functions.queryById(id);
                if (fn == null || !domainId.equals(fn.getDomainId())) {
                    if (requireExists) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Function not found.");
                    yield new ResolvedObject(new ObjectTarget(domainId, kind, id), id,
                            new OwnerFacts(null, DefinitionState.PUBLISHED), false, null);
                }
                var actualKind = CapabilityDefinitions.functionKind(fn.getOperation());
                yield new ResolvedObject(new ObjectTarget(domainId, actualKind, id),
                        nonBlank(fn.getName(), id), CapabilityDefinitions.access(fn, Verb.EDIT).ownerFacts(), false, null);
            }
            case WORKFLOW -> {
                var wf = workflows.queryById(id);
                if (wf == null || !domainId.equals(wf.getDomainId())) {
                    if (requireExists) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Workflow not found.");
                    yield new ResolvedObject(new ObjectTarget(domainId, kind, id), id,
                            new OwnerFacts(null, DefinitionState.PUBLISHED), false, null);
                }
                yield new ResolvedObject(new ObjectTarget(domainId, kind, id),
                        nonBlank(wf.getName(), id), CapabilityDefinitions.access(wf, Verb.EDIT).ownerFacts(), false, null);
            }
            case TRIGGER -> {
                Trigger trigger = triggers.get(id, false);
                if (trigger == null || !domainId.equals(trigger.domain())) {
                    if (requireExists) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Trigger not found.");
                    yield new ResolvedObject(new ObjectTarget(domainId, kind, id), id,
                            new OwnerFacts(null, DefinitionState.PUBLISHED), false, null);
                }
                yield new ResolvedObject(new ObjectTarget(domainId, kind, id),
                        nonBlank(trigger.definition().title(), id),
                        CapabilityDefinitions.access(trigger, Verb.EDIT).ownerFacts(), false, null);
            }
            case APPLICATION -> {
                var app = applications.all().stream()
                        .filter(a -> id.equals(a.getString("id"))
                                && (a.getString("domainId") == null || Objects.equals(domainId, a.getString("domainId"))))
                        .findFirst().orElse(null);
                if (app == null) {
                    if (requireExists) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Application not found.");
                    yield new ResolvedObject(new ObjectTarget(domainId, kind, id), id,
                            new OwnerFacts(null, DefinitionState.PUBLISHED), false, null);
                }
                String name = localizedAppName(app.getJSONObject("names"), id, copy);
                String ownerId = app.getString("ownerUserId");
                var coauthors = app.getList("coauthorIds", String.class);
                yield new ResolvedObject(new ObjectTarget(domainId, kind, id), name,
                        new OwnerFacts(ownerId == null || ownerId.isBlank() ? null : ownerId,
                                DefinitionState.PUBLISHED, coauthors == null ? List.of() : coauthors),
                        false, null);
            }
            default -> throw new IllegalStateException("Not a Java-owned object kind: " + kind);
        };
    }

    private static boolean isJavaOwned(Kind kind) {
        return switch (kind) {
            case ACTION, METRIC, READ_FUNCTION, WRITE_FUNCTION, WORKFLOW, TRIGGER, APPLICATION -> true;
            default -> false;
        };
    }

    private static boolean usesJavaUserId(Kind kind) {
        return switch (kind) {
            case ACTION, METRIC, READ_FUNCTION, WRITE_FUNCTION, WORKFLOW, TRIGGER, APPLICATION -> true;
            default -> false;
        };
    }

    private static String requireOrdinaryPolicy(String policyId, String domainPolicyId) {
        if (policyId == null || policyId.isBlank())
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "policyId is required.");
        if (domainPolicyId.equals(policyId.trim()))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Use setDomainWide to change domain-wide access.");
        return policyId.trim();
    }

    private static String nonBlank(String value, String fallback) {
        return value == null || value.isBlank() ? fallback : value.trim();
    }

    private static String localizedAppName(com.alibaba.fastjson2.JSONObject names, String fallback, GovernancePanelCopy copy) {
        if (names == null) return fallback;
        String exact = names.getString(copy.tag());
        if (exact != null && !exact.isBlank()) return exact.trim();
        String en = names.getString("en");
        if (en != null && !en.isBlank()) return en.trim();
        for (Object value : names.values()) {
            if (value instanceof String s && !s.isBlank()) return s.trim();
        }
        return fallback;
    }
}
