package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import jakarta.servlet.http.HttpServletRequest;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

/** Resolve the built-in entry against the current domain. Execution still requires Action admission. */
@Owned
@RestController
public class TaxisApplication {
    private final ApplicationCatalog applications;
    private final Optional<TaxisBridge> bridge;
    private final BusinessConfigService settings;
    private final SaTokenIdentityService identity;
    private final ManagementRequestAccess management;
    private final ActionAuthorization authorization;
    private final ActionDao actions;
    private final FunctionDao functions;
    private final QueryAccessService queryAccess;
    private final OntologyQueryService queries;

    public TaxisApplication(ApplicationCatalog applications, Optional<TaxisBridge> bridge,
            BusinessConfigService settings, SaTokenIdentityService identity, ManagementRequestAccess management,
            ActionAuthorization authorization, ActionDao actions, FunctionDao functions,
            QueryAccessService queryAccess, OntologyQueryService queries) {
        this.applications = applications;
        this.bridge = bridge;
        this.settings = settings;
        this.identity = identity;
        this.management = management;
        this.authorization = authorization;
        this.actions = actions;
        this.functions = functions;
        this.queryAccess = queryAccess;
        this.queries = queries;
    }

    public record Access(boolean configured, boolean installed, boolean canInstall, Map<String, String> actions) {}

    @PostMapping("/taxis/access")
    public Access access(HttpServletRequest request) {
        identity.requireQueryAccess();
        var user = identity.getCurrentUser();
        applications.resolveEntry("taxis", "taxis", user);
        String domain = user.getDomainId();
        if (bridge.isEmpty() || !bridge.get().enabled(domain))
            return new Access(false, false, false, Map.of());

        var executor = bridge.get();
        boolean installed = TaxisInstaller.installed(settings.get(domain), executor.site(domain));
        if (PreviewExecution.isPreview(request)) return new Access(true, installed, false, Map.of());
        var subject = authorization.subject(user);
        if (!installed) {
            boolean canInstall = subject.roles().administrator() && management.systemOrDomainDecisions(List.of("taxis.install"))
                    .operations().get("taxis.install").allowed();
            return new Access(true, false, canInstall, Map.of());
        }
        var allowed = new LinkedHashMap<String, String>();
        for (String operation : TaxisBridge.OPERATIONS) {
            String id = TaxisBridge.id(domain, operation);
            var action = action(id);
            if (action != null && executor.supports(action) && authorization.standalone(subject, action, ExecutionTarget.LIVE).admitted())
                allowed.put(operation, id);
        }
        return new Access(true, true, false, allowed);
    }

    private Action action(String id) {
        var row = actions.queryById(id);
        if (row == null) return null;
        var action = (Action) row[0];
        action.setFunction(functions.queryById((String) row[1]));
        return action;
    }

    private TaxisBridge live(HttpServletRequest request) {
        identity.requireQueryAccess();
        if (PreviewExecution.isPreview(request))
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "Execution resources require a live domain");
        return bridge.orElseThrow(() -> new OwnerRefusal("TAXIS_DISABLED", "Taxis is not configured"));
    }

    @PostMapping("/taxis/executors/manage")
    @ManagementEndpoint("taxis.executors")
    public JSONObject manage(HttpServletRequest request, @RequestBody JSONObject command) throws Exception {
        var executor = live(request);
        var user = identity.getCurrentUser();
        applications.resolveEntry("settings", "execution-adapters", user);
        if (!authorization.subject(user).roles().administrator())
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "A domain administrator is required");
        return executor.manage(user, command);
    }

    @PostMapping("/taxis/details")
    public JSONObject details(HttpServletRequest request, @RequestBody JSONObject body) throws Exception {
        var executor = live(request);
        var user = identity.getCurrentUser();
        applications.resolveEntry("taxis", "taxis", user);
        var project = TaxisBridge.uuid(body.getString("projectId"));
        var id = TaxisBridge.uuid(body.getString("id"));
        String kind = body.getString("kind");
        var target = kind == null ? null : TaxisBridge.DETAIL_TARGETS.get(kind);
        var context = queryAccess.access(request);
        if (target == null || !queries.actionTargetExists(TaxisBridge.PROJECT_TARGET, project, Admission.ALL, context)
                || !queries.actionTargetExists(target, id, Admission.ALL, context))
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "Project record is not visible");
        return executor.details(user, JSONObject.of("kind", kind, "id", id, "projectId", project));
    }

    @PostMapping("/taxis/conversations")
    public JSONObject conversations(HttpServletRequest request, @RequestBody JSONObject body) throws Exception {
        var executor = live(request);
        var user = identity.getCurrentUser();
        applications.resolveEntry("taxis", "taxis", user);
        String project = TaxisBridge.uuid(body.getString("projectId"));
        // Private notes require visibility of this project row. Business actions have their own admission.
        if (!queries.actionTargetExists(TaxisBridge.PROJECT_TARGET, project, Admission.ALL, queryAccess.access(request)))
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "Project is not visible");
        var query = JSONObject.of("projectId", project);
        for (String key : List.of("op", "threadId", "before", "turn")) {
            if (body.containsKey(key)) query.put(key, body.get(key));
        }
        return executor.conversations(user, query);
    }

    @PostMapping("/taxis/executors")
    public JSONObject resources(HttpServletRequest request, @RequestBody JSONObject body) throws Exception {
        var executor = live(request);
        var user = identity.getCurrentUser();
        applications.resolveEntry("taxis", "taxis", user);
        String domain = user.getDomainId();
        String project = TaxisBridge.uuid(body.getString("projectId"));
        boolean planning = "plan".equals(body.getString("purpose"));
        boolean drafting = "draft".equals(body.getString("purpose"));
        boolean delivery = "delivery".equals(body.getString("purpose"));
        String operation = "SetRuntimeBinding";
        if (planning) operation = "SavePlanDraft";
        if (drafting) operation = "RequestDraft";
        if (delivery) operation = "SubmitDeliverable";
        var action = action(TaxisBridge.id(domain, operation));
        if (action == null || !executor.supports(action) || !domain.equals(action.getDomainId()))
            throw new OwnerRefusal("TAXIS_DISABLED", "Taxis actions are unavailable");
        var grant = authorization.standalone(authorization.subject(user), action, ExecutionTarget.LIVE);
        if (!grant.admitted() || !queries.actionTargetExists(action.getTarget(), project, grant, queryAccess.access(request)))
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "Project outside the action scope");
        var query = JSONObject.of("projectId", project);
        if (drafting || delivery) {
            query.put("purpose", drafting ? "draft" : "delivery");
            query.put("assignmentId", TaxisBridge.uuid(body.getString("assignmentId")));
            query.put("round", body.get("round"));
        }
        if (planning && body.containsKey("planId")) query.put("planId", TaxisBridge.uuid(body.getString("planId")));
        return executor.resources(user, query);
    }
}
