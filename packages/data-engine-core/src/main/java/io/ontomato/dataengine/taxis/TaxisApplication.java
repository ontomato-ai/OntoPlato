package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import jakarta.servlet.http.HttpServletRequest;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

/** Resolve the built-in entry against the current domain. Execution still requires Action admission. */
@Owned
@RestController
public class TaxisApplication {
    static final ActionTarget ASSIGNMENT_TARGET =
            new ActionTarget("taxis_assignment_v1", "assignment_id");
    private static final ActionTarget PLAN_WORK_TARGET =
            new ActionTarget("taxis_plan_work_v1", "plan_work_id");
    private static final Set<String> WORK_BUCKETS = Set.of("pending", "tracking", "handled");
    private static final Set<String> WORK_KINDS = Set.of(
            "claim", "deliver", "rework", "review", "submitted", "approved", "returned", "invalidated");
    private static final Set<String> LIST_FIELDS =
            Set.of("op", "bucket", "kinds", "projectId", "due", "cursor", "pageSize");
    private static final Set<String> RESOLVE_FIELDS = Set.of("op", "ref", "item");
    private static final Set<String> PROJECT_CONTEXT_FIELDS =
            Set.of("op", "projectId", "projectRevision", "intent", "parameters");
    private static final Set<String> LIFECYCLE_INTENTS =
            Set.of("terminate_project", "pause_project", "resume_project", "close_project");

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

    @PostMapping("/taxis/my-work")
    public JSONObject myWork(HttpServletRequest request, @RequestBody JSONObject body) throws Exception {
        var executor = live(request);
        var user = identity.getCurrentUser();
        applications.resolveEntry("taxis", "taxis", user);
        if (body == null) throw invalidQuery();
        String op = body.getString("op");
        if ("list".equals(op)) return listMyWork(request, executor, user, body);
        if ("resolve".equals(op)) return resolveMyWork(request, executor, user, body);
        throw invalidQuery();
    }

    @PostMapping("/taxis/project-context")
    public JSONObject projectContext(HttpServletRequest request, @RequestBody JSONObject body) throws Exception {
        var executor = live(request);
        var user = identity.getCurrentUser();
        applications.resolveEntry("taxis", "taxis", user);
        if (body == null || !"lifecycle".equals(body.getString("op"))) throw invalidQuery();
        requireFields(body, PROJECT_CONTEXT_FIELDS);
        String project = TaxisBridge.uuid(body.getString("projectId"));
        Object rawRevision = body.get("projectRevision");
        if (!(rawRevision instanceof Number revision) || revision.doubleValue() != revision.intValue()
                || revision.intValue() < 0)
            throw invalidQuery();
        String intent = body.getString("intent");
        if (intent == null || !LIFECYCLE_INTENTS.contains(intent)) throw invalidQuery();
        var parameters = new JSONObject();
        if (body.containsKey("parameters")) {
            if (!(body.get("parameters") instanceof Map<?, ?> raw)) throw invalidQuery();
            var input = JSONObject.from(raw);
            requireFields(input, Set.of("reason"));
            if (input.containsKey("reason")) {
                Object value = input.get("reason");
                if (!(value instanceof String reason) || reason.isBlank() || reason.length() > 2000)
                    throw invalidQuery();
                parameters.put("reason", reason.trim());
            }
        }
        if (!queries.actionTargetExists(TaxisBridge.PROJECT_TARGET, project, Admission.ALL, queryAccess.access(request)))
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "Project is not visible");
        return executor.projectContext(user, JSONObject.of("op", "lifecycle", "projectId", project,
                "projectRevision", revision.intValue(), "intent", intent, "parameters", parameters));
    }

    private JSONObject listMyWork(HttpServletRequest request, TaxisBridge executor,
            io.ontomato.dataengine.core.bean.User user, JSONObject body) throws Exception {
        requireFields(body, LIST_FIELDS);
        String bucket = body.getString("bucket");
        if (bucket == null || !WORK_BUCKETS.contains(bucket)) throw invalidQuery();

        var filters = new JSONObject();
        filters.put("bucket", bucket);
        if (body.get("projectId") != null)
            filters.put("projectId", TaxisBridge.uuid(body.getString("projectId")));
        if (body.get("kinds") != null) filters.put("kinds", validatedKinds(body.get("kinds")));
        if (body.get("due") != null) {
            String due = body.getString("due");
            if (!Set.of("overdue", "upcoming", "none").contains(due)) throw invalidQuery();
            filters.put("due", due);
        }
        int pageSize = 30;
        if (body.get("pageSize") != null) {
            Object value = body.get("pageSize");
            if (!(value instanceof Number number) || number.doubleValue() != number.intValue()
                    || number.intValue() < 1 || number.intValue() > 100)
                throw invalidQuery();
            pageSize = number.intValue();
        }
        String cursor = body.getString("cursor");
        if (body.get("cursor") != null && (cursor == null || cursor.length() > 2048)) throw invalidQuery();

        var readQuery = new JSONObject(filters);
        readQuery.put("op", "list");
        readQuery.put("pageSize", 100);
        boolean complete = true;
        var candidates = new ArrayList<JSONObject>();
        String next = null;
        for (int pageNo = 0; pageNo < 1000; pageNo++) {
            var pageQuery = new JSONObject(readQuery);
            if (next != null) pageQuery.put("cursor", next);
            JSONObject page;
            try {
                page = executor.myWork(user, pageQuery);
            } catch (OwnerRefusal refusal) {
                if (refusal.code().endsWith("FORBIDDEN") || refusal.code().contains("AUTH")) throw refusal;
                if (candidates.isEmpty()) throw refusal;
                complete = false;
                break;
            } catch (RuntimeException error) {
                if (candidates.isEmpty()) throw error;
                complete = false;
                break;
            }
            if (page == null || !(page.get("items") instanceof List<?> rawItems)) {
                if (candidates.isEmpty()) throw new IllegalStateException("Taxis returned no work list");
                complete = false;
                break;
            }
            for (Object raw : rawItems) {
                if (raw instanceof Map<?, ?> item) candidates.add(JSONObject.from(item));
                else complete = false;
            }
            if (!page.getBooleanValue("complete")) complete = false;
            next = page.getString("nextCursor");
            if (next == null || next.isBlank()) break;
            if (pageNo == 999) throw new IllegalStateException("Taxis returned too many pages");
        }

        var context = queryAccess.access(request);
        var subject = authorization.subject(user);
        var visible = new ArrayList<VisibleWork>();
        var visibility = new VisibilityCache(context);
        for (var candidate : candidates) {
            var item = visibleWork(executor, user, subject, visibility, candidate);
            if (item != null) visible.add(item);
        }
        visible.sort((left, right) -> compareSort(left.sort(), right.sort()));

        int start = 0;
        if (cursor != null) {
            var boundarySort = sort(executor.readMyWorkCursor(user, filters, cursor));
            if (boundarySort == null) throw invalidCursor();
            while (start < visible.size() && compareSort(visible.get(start).sort(), boundarySort) <= 0) start++;
        }
        int end = Math.min(visible.size(), start + pageSize);
        var pageItems = new JSONArray();
        WorkSort lastSort = null;
        for (int i = start; i < end; i++) {
            var entry = visible.get(i);
            lastSort = entry.sort();
            pageItems.add(entry.item());
        }

        Map<String, Integer> counts = new LinkedHashMap<>();
        counts.put("pending", 0);
        counts.put("tracking", 0);
        counts.put("handled", 0);
        for (var entry : visible) {
            String itemBucket = entry.item().getString("bucket");
            if (counts.containsKey(itemBucket)) counts.put(itemBucket, counts.get(itemBucket) + 1);
        }
        var result = new JSONObject();
        result.put("complete", complete);
        result.put("counts", complete ? counts : null);
        result.put("items", pageItems);
        result.put("nextCursor",
                complete && end < visible.size() && lastSort != null
                        ? executor.myWorkCursor(user, filters, sortJson(lastSort))
                        : null);
        return result;
    }

    private JSONObject resolveMyWork(HttpServletRequest request, TaxisBridge executor,
            io.ontomato.dataengine.core.bean.User user, JSONObject body) throws Exception {
        requireFields(body, RESOLVE_FIELDS);
        if (!(body.get("ref") instanceof Map<?, ?> rawRef)) throw invalidQuery();
        var ref = JSONObject.from(rawRef);
        var canonical = canonicalRef(ref);
        String item = body.getString("item");
        if (item != null && (item.isBlank() || item.length() > 128 || !item.equals(item.trim())))
            throw invalidQuery();
        var query = JSONObject.of("op", "resolve", "ref", canonical);
        if (item != null) query.put("item", item);
        JSONObject candidate;
        try {
            candidate = executor.myWork(user, query);
        } catch (OwnerRefusal refusal) {
            if ("TAXIS_FORBIDDEN".equals(refusal.code())) throw unavailable();
            throw refusal;
        }
        if (candidate == null || !(candidate.get("ref") instanceof JSONObject returnedRef)
                || !sameRef(canonical, returnedRef)) throw unavailable();
        var visible = visibleWork(executor, user, authorization.subject(user),
                new VisibilityCache(queryAccess.access(request)), candidate);
        if (visible == null) throw unavailable();
        return visible.item();
    }

    private VisibleWork visibleWork(TaxisBridge executor, io.ontomato.dataengine.core.bean.User user,
            io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext subject,
            VisibilityCache visibility, JSONObject candidate) {
        var context = visibility.context();
        JSONObject ref = candidate.getJSONObject("ref");
        if (ref == null) return null;
        String family = ref.getString("family");
        String projectId, subjectId;
        int round;
        try {
            projectId = TaxisBridge.uuid(ref.getString("projectId"));
            subjectId = TaxisBridge.uuid(ref.getString("subjectId"));
            round = ref.getIntValue("round");
            if (!Set.of("assignment", "review").contains(family) || round < 1) return null;
        } catch (OwnerRefusal refusal) {
            return null;
        }
        var item = new JSONObject(candidate);
        item.put("ref", JSONObject.of("projectId", projectId, "family", family,
                "subjectId", subjectId, "round", round));

        if (!visibility.visible(TaxisBridge.PROJECT_TARGET, projectId)) return null;
        ActionTarget target = "assignment".equals(family) ? ASSIGNMENT_TARGET
                : TaxisBridge.DETAIL_TARGETS.get("delivery");
        if (target == null || !visibility.visible(target, subjectId)) return null;

        JSONObject rawSort = candidate.getJSONObject("_sort");
        WorkSort sort = sort(rawSort);
        if (sort == null) return null;
        item.remove("_sort");

        String domain = user.getDomainId();
        if (!canRead(context, TaxisBridge.PROJECT, "title")) {
            item.remove("projectTitle");
            appendRestriction(item, "TITLE_RESTRICTED");
        }
        if (!canRead(context, TaxisBridge.PROJECT, "rev")) {
            item.remove("projectRevision");
            appendRestriction(item, "PROJECT_VERSION_RESTRICTED");
        }
        String planWorkId = item.getString("planWorkId");
        boolean planWorkVisible = false;
        if (planWorkId != null) {
            try {
                planWorkVisible = visibility.visible(PLAN_WORK_TARGET, TaxisBridge.uuid(planWorkId));
            } catch (OwnerRefusal ignored) {
                planWorkVisible = false;
            }
        }
        if (!planWorkVisible || !canRead(context, "taxis_plan_work_v1", "title")) {
            item.remove("title");
            appendRestriction(item, "TITLE_RESTRICTED");
        }
        String kind = String.valueOf(item.get("kind"));
        String bucket = String.valueOf(item.get("bucket"));
        boolean hadDue = item.get("dueAt") != null;
        if ("claim".equals(kind)) {
            if (!canRead(context, "taxis_assignment_v1", "accept_by")) item.remove("dueAt");
        } else if (!canRead(context, "taxis_assignment_v1", "due_at")
                && !Set.of("submitted", "approved", "returned", "invalidated").contains(kind)) {
            item.remove("dueAt");
        }
        if (hadDue && !item.containsKey("dueAt")) appendRestriction(item, "DUE_RESTRICTED");

        boolean assignmentActor = canRead(context, "taxis_assignment_v1", "actor_id");
        boolean planReviewer = canRead(context, "taxis_plan_work_v1", "reviewer");
        boolean revisionSubmitter = canRead(context, "taxis_deliverable_revision_v1", "submitted_by");
        boolean decisionActor = canRead(context, "taxis_decision_v1", "actor_id");
        if ("review".equals(family)) {
            if (!revisionSubmitter) item.remove("previousActorId");
            if (!planReviewer) item.remove("nextActorId");
        } else if ("handled".equals(bucket)) {
            if (!revisionSubmitter) item.remove("previousActorId");
            if (!decisionActor) item.remove("nextActorId");
        } else if ("tracking".equals(bucket)) {
            if (!assignmentActor) item.remove("previousActorId");
            if (!planReviewer) item.remove("nextActorId");
        } else if ("rework".equals(kind)) {
            if (!decisionActor) item.remove("previousActorId");
            if (!assignmentActor) item.remove("nextActorId");
        } else if (!assignmentActor) {
            item.remove("previousActorId");
            item.remove("nextActorId");
        }

        var requestedActions = item.getJSONArray("availableActions");
        var allowedActions = new JSONArray();
        boolean restrictedActions = false;
        if (requestedActions != null) {
            for (Object raw : requestedActions) {
                String operation = String.valueOf(raw);
                if (canOperate(executor, user, subject, context, domain, projectId, operation, visibility.actions()))
                    allowedActions.add(operation);
                else restrictedActions = true;
            }
        }
        item.put("availableActions", allowedActions);
        if (restrictedActions) appendRestriction(item, "ACTION_RESTRICTED");
        if (!item.containsKey("projectRevision")) item.put("availableActions", new JSONArray());

        item.put("detailRefs", visibleDetailRefs(visibility, item.getJSONObject("detailRefs")));
        item.put("restrictions", restrictions(item));
        return new VisibleWork(item, sort);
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

    private boolean targetVisible(ActionTarget target, String id, Admission admission,
            QueryAccessService.Access context) {
        try {
            return queries.actionTargetExists(target, id, admission, context);
        } catch (io.ontomato.dataengine.config.PlatformRefusalException refused) {
            return false;
        }
    }

    private JSONObject visibleDetailRefs(VisibilityCache visibility, JSONObject refs) {
        var visible = new JSONObject();
        if (refs == null) return visible;
        for (String key : refs.keySet()) {
            Object raw = refs.get(key);
            if (!(raw instanceof JSONObject ref)) continue;
            String id = ref.getString("id");
            if (id == null) {
                if ("executor".equals(key)) visible.put(key, ref);
                continue;
            }
            try {
                String canonical = TaxisBridge.uuid(id);
                ActionTarget target = "review".equals(ref.getString("kind"))
                        ? TaxisBridge.DETAIL_TARGETS.get("review")
                        : TaxisBridge.DETAIL_TARGETS.get("delivery");
                if (target != null && visibility.visible(target, canonical)) {
                    var copy = new JSONObject(ref);
                    copy.put("id", canonical);
                    visible.put(key, copy);
                }
            } catch (OwnerRefusal ignored) {
                // Hidden or malformed detail references never reach the browser.
            }
        }
        return visible;
    }

    private boolean canOperate(TaxisBridge executor,
            io.ontomato.dataengine.core.bean.User user,
            io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext subject,
            QueryAccessService.Access context, String domain, String projectId, String operation,
            Map<String, Boolean> cache) {
        if (!TaxisBridge.OPERATIONS.contains(operation)) return false;
        String key = projectId + ":" + operation;
        if (cache.containsKey(key)) return cache.get(key);
        boolean allowed = false;
        try {
            var definition = action(TaxisBridge.id(domain, operation));
            if (definition != null && definition.getTarget() != null && executor.supports(definition)) {
                var grant = authorization.standalone(subject, definition, ExecutionTarget.LIVE);
                allowed = grant.admitted()
                        && queries.actionTargetExists(definition.getTarget(), projectId, grant, context);
            }
        } catch (OwnerRefusal | io.ontomato.dataengine.config.PlatformRefusalException refused) {
            allowed = false;
        }
        cache.put(key, allowed);
        return allowed;
    }

    private static boolean canRead(QueryAccessService.Access context, String className, String field) {
        return context.permission() != null
                && QueryPermissions.allowed(context.permission(), className, field, QueryPermissions.Use.DETAIL);
    }

    private static JSONArray restrictions(JSONObject item) {
        if (item.get("restrictions") instanceof JSONArray existing) return existing;
        return new JSONArray();
    }

    private static void appendRestriction(JSONObject item, String restriction) {
        JSONArray values = restrictions(item);
        if (!values.contains(restriction)) values.add(restriction);
        item.put("restrictions", values);
    }

    private static List<String> validatedKinds(Object raw) {
        if (!(raw instanceof List<?> list) || list.isEmpty() || list.size() > WORK_KINDS.size())
            throw invalidQuery();
        var kinds = new ArrayList<String>();
        for (Object value : list) {
            if (!(value instanceof String kind) || !WORK_KINDS.contains(kind)) throw invalidQuery();
            if (!kinds.contains(kind)) kinds.add(kind);
        }
        return kinds;
    }

    private static void requireFields(JSONObject body, Set<String> allowed) {
        for (String field : body.keySet())
            if (!allowed.contains(field)) throw invalidQuery();
    }

    private static JSONObject canonicalRef(JSONObject ref) {
        if (!ref.keySet().equals(Set.of("projectId", "family", "subjectId", "round"))) throw invalidQuery();
        String family = ref.getString("family");
        if (!Set.of("assignment", "review").contains(family)) throw invalidQuery();
        Object roundValue = ref.get("round");
        if (!(roundValue instanceof Number round) || round.doubleValue() != round.intValue()
                || round.intValue() < 1)
            throw invalidQuery();
        return JSONObject.of("projectId", TaxisBridge.uuid(ref.getString("projectId")),
                "family", family, "subjectId", TaxisBridge.uuid(ref.getString("subjectId")),
                "round", round.intValue());
    }

    private static boolean sameRef(JSONObject left, JSONObject right) {
        return left.getString("projectId").equals(right.getString("projectId"))
                && left.getString("family").equals(right.getString("family"))
                && left.getString("subjectId").equals(right.getString("subjectId"))
                && left.getIntValue("round") == right.getIntValue("round");
    }

    private static OwnerRefusal invalidQuery() {
        return new OwnerRefusal("TAXIS_INVALID_QUERY", "Unsupported Taxis work query");
    }

    private static OwnerRefusal invalidCursor() {
        return new OwnerRefusal("TAXIS_INVALID_CURSOR", "Refresh the list before continuing");
    }

    private static OwnerRefusal unavailable() {
        return new OwnerRefusal("TAXIS_UNAVAILABLE", "This work item is no longer available");
    }

    private final class VisibilityCache {
        private final QueryAccessService.Access context;
        private final Map<String, Boolean> targets = new HashMap<>();
        private final Map<String, Boolean> actions = new HashMap<>();

        private VisibilityCache(QueryAccessService.Access context) {
            this.context = context;
        }

        private QueryAccessService.Access context() {
            return context;
        }

        private Map<String, Boolean> actions() {
            return actions;
        }

        private boolean visible(ActionTarget target, String id) {
            return targets.computeIfAbsent(target.className() + ":" + id,
                    ignored -> targetVisible(target, id, Admission.ALL, context));
        }
    }

    private record WorkSort(int rank, String due, String event, String key) {}
    private record VisibleWork(JSONObject item, WorkSort sort) {}

    private static WorkSort sort(JSONObject value) {
        if (value == null || !(value.get("rank") instanceof Number rank)
                || !(value.get("event") instanceof String event)
                || !(value.get("key") instanceof String key))
            return null;
        Object due = value.get("due");
        if (due != null && !(due instanceof String)) return null;
        return new WorkSort(rank.intValue(), (String) due, event, key);
    }

    private static JSONObject sortJson(WorkSort value) {
        var result = new JSONObject();
        result.put("rank", value.rank());
        result.put("due", value.due());
        result.put("event", value.event());
        result.put("key", value.key());
        return result;
    }

    private static int compareSort(JSONObject left, JSONObject right) {
        return compareSort(sort(left), sort(right));
    }

    private static int compareSort(WorkSort left, WorkSort right) {
        if (left == null || right == null) return left == null ? 1 : -1;
        int rank = Integer.compare(left.rank(), right.rank());
        if (rank != 0) return rank;
        if (left.due() != null || right.due() != null) {
            if (left.due() == null) return 1;
            if (right.due() == null) return -1;
            int due = left.due().compareTo(right.due());
            if (due != 0) return due;
        }
        int event = right.event().compareTo(left.event());
        if (event != 0) return event;
        return left.key().compareTo(right.key());
    }
}
