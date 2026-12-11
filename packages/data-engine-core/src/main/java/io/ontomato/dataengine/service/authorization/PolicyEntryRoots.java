package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.PolicyEntryCatalog;
import io.ontomato.dataengine.applications.PolicyEntryCatalog.EntryRoot;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.service.authorization.AuthorizationAccessInspector.WorkflowStepAction;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

@Service
public class PolicyEntryRoots {
    public record EntryRootsResult(String policyId, List<EntryRoot> entries, List<ExistingGrant> existingGrants,
                                   Set<String> targetPolicyRoleIds, Map<Verb, String> grantRestrictions,
                                   List<PublishedAction> publishedActions,
                                   List<WorkflowStepAction> workflowStepActions,
                                   boolean canManage, String manageRefusal,
                                   Map<String, List<ExistingGrant>> grantsByPolicy,
                                   Map<String, Map<Verb, String>> restrictionsByPolicy,
                                   Map<String, Map<String, String>> objectNames,
                                   List<ObjectPermissionVocabulary.ScopeOption> scopes) {
        public EntryRootsResult(String policyId, List<EntryRoot> entries, List<ExistingGrant> existingGrants,
                                Set<String> targetPolicyRoleIds, Map<Verb, String> grantRestrictions,
                                List<PublishedAction> publishedActions,
                                List<WorkflowStepAction> workflowStepActions) {
            this(policyId, entries, existingGrants, targetPolicyRoleIds, grantRestrictions, publishedActions,
                    workflowStepActions, true, null, Map.of(), Map.of(), Map.of(), List.of());
        }
    }
    public record PublishedAction(String id, String name, String targetClass, String targetKeyField) {}
    public record ExistingGrant(String policyId, Kind kind, String id, Verb verb, GrantScope scope) {}

    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final AuthorizationAccessInspector inspector;
    private final ApplicationCatalog catalog;
    private final JdbcAuthorizationStore store;
    private final ActionDao actions;
    private final MetricViewDao metrics;
    private final FunctionDao functions;

    public PolicyEntryRoots(AuthorizationService authorization, AuthorizationPolicies policies,
            AuthorizationAccessInspector inspector, ApplicationCatalog catalog,
            JdbcAuthorizationStore store, ActionDao actions, MetricViewDao metrics, FunctionDao functions) {
        this.authorization = authorization;
        this.policies = policies;
        this.inspector = inspector;
        this.catalog = catalog;
        this.store = store;
        this.actions = actions;
        this.metrics = metrics;
        this.functions = functions;
    }

    public EntryRootsResult read(SubjectContext ctx, String policyId, Set<String> entryIds, Locale locale) {
        return read(ctx, policyId, Set.of(), entryIds, locale);
    }

    public EntryRootsResult read(SubjectContext ctx, String policyId, Set<String> policyIds, Set<String> entryIds, Locale locale) {
        requireRead(ctx);
        var domainId = ctx.identity().domainId();
        var entries = PolicyEntryCatalog.list(catalog, domainId, entryIds, locale);
        var detailEntries = catalog.detailEntryIds(domainId);
        var targetPolicyId = policyId == null || policyId.isBlank() ? null : policyId;
        var existing = List.<ExistingGrant>of();
        var roles = Set.<String>of();
        if (targetPolicyId != null) {
            existing = policies.listObjectGrants(ctx, targetPolicyId).stream()
                    .filter(grant -> grant.target().kind() != Kind.ENTRY || !detailEntries.contains(grant.target().id()))
                    .map(grant -> new ExistingGrant(grant.policyId(), grant.target().kind(),
                            grant.target().id(), grant.verb(), grant.scope()))
                    .toList();
            roles = policies.policyRoleIds(ctx, targetPolicyId);
        }
        var restrictions = targetPolicyId == null ? Map.<Verb, String>of() : store.objectGrantRestrictions(domainId, targetPolicyId);
        var changeDecision = authorization.decide(ctx, new Management(AuthorizationPolicies.CHANGE));
        var grantsByPolicy = new LinkedHashMap<String, List<ExistingGrant>>();
        var restrictionsByPolicy = new LinkedHashMap<String, Map<Verb, String>>();
        if (policyIds != null && !policyIds.isEmpty()) {
            var batchGrants = store.policyObjectGrants(domainId, policyIds);
            for (var pid : policyIds) {
                var list = batchGrants.getOrDefault(pid, List.of()).stream()
                        .filter(grant -> grant.target().kind() != Kind.ENTRY || !detailEntries.contains(grant.target().id()))
                        .map(grant -> new ExistingGrant(grant.policyId(), grant.target().kind(),
                                grant.target().id(), grant.verb(), grant.scope()))
                        .toList();
                grantsByPolicy.put(pid, list);
                restrictionsByPolicy.put(pid, store.objectGrantRestrictions(domainId, pid));
            }
        }
        var scopes = ObjectPermissionVocabulary.describe(
                GovernancePanelCopy.of(locale == null ? null : locale.toLanguageTag())).scopes();
        return new EntryRootsResult(targetPolicyId, entries, existing, roles, restrictions,
                publishedActions(domainId), inspector.workflowStepActions(domainId),
                changeDecision.allowed(), changeDecision.reason(),
                Map.copyOf(grantsByPolicy), Map.copyOf(restrictionsByPolicy),
                objectNames(domainId), scopes);
    }

    private List<PublishedAction> publishedActions(String domainId) {
        return actions.queryList(null, null, null, domainId).stream()
                .map(row -> (Action) row[0])
                .filter(action -> Action.STATUS_PUBLISHED.equals(action.getStatus()))
                .map(action -> {
                    var target = action.getTarget();
                    return new PublishedAction(action.getId(), action.getName(), target == null ? null : target.className(),
                            target == null ? null : target.keyParameter());
                }).toList();
    }

    private Map<String, Map<String, String>> objectNames(String domainId) {
        var metricNames = new LinkedHashMap<String, String>();
        for (var row : metrics.queryList(null, null, null, domainId)) {
            var metric = (MetricView) row[0];
            if (metric.getName() != null && !metric.getName().isBlank()) {
                metricNames.put(metric.getId(), metric.getName());
            }
        }
        var readFunctionNames = new LinkedHashMap<String, String>();
        for (var fn : functions.queryList(Function.OPERATION_READ, null, domainId)) {
            if (fn.getName() != null && !fn.getName().isBlank()) {
                readFunctionNames.put(fn.getId(), fn.getName());
            }
        }
        return Map.of(
                Kind.METRIC.name(), Map.copyOf(metricNames),
                Kind.READ_FUNCTION.name(), Map.copyOf(readFunctionNames));
    }

    private void requireRead(SubjectContext ctx) {
        var decision = authorization.decide(ctx, new Management(AuthorizationPolicies.READ));
        if (!decision.allowed()) throw new ResponseStatusException(HttpStatus.FORBIDDEN, decision.reason());
    }
}
