package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONArray;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import jakarta.servlet.http.HttpServletRequest;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class TaxisApplicationTest {
    private final ApplicationCatalog catalog = mock(ApplicationCatalog.class);
    private final TaxisBridge bridge = mock(TaxisBridge.class);
    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final ActionAuthorization authorization = mock(ActionAuthorization.class);
    private final ActionDao actions = mock(ActionDao.class);
    private final FunctionDao functions = mock(FunctionDao.class);
    private final QueryAccessService access = mock(QueryAccessService.class);
    private final OntologyQueryService queries = mock(OntologyQueryService.class);
    private final HttpServletRequest request = mock(HttpServletRequest.class);
    private final User user = mock(User.class);
    private final SubjectContext subject = mock(SubjectContext.class);
    private final TaxisApplication controller = new TaxisApplication(catalog, Optional.of(bridge),
            mock(BusinessConfigService.class), identity, mock(ManagementRequestAccess.class),
            authorization, actions, functions, access, queries);

    TaxisApplicationTest() {
        when(identity.getCurrentUser()).thenReturn(user);
        when(user.getDomainId()).thenReturn("site");
        when(authorization.subject(user)).thenReturn(subject);
    }

    @Test void requiresLiveDomainAdminForTheManagementEntry() throws Exception {
        var roles = mock(RoleResolution.class);
        when(subject.roles()).thenReturn(roles);
        var command = JSONObject.of("op", "list");
        assertThrows(OwnerRefusal.class, () -> controller.manage(request, command));
        when(roles.administrator()).thenReturn(true);
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn("preview");
        assertThrows(OwnerRefusal.class, () -> controller.manage(request, command));
        verifyNoInteractions(bridge);
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn(null);
        controller.manage(request, command);
        verify(catalog, times(2)).resolveEntry("settings", "execution-adapters", user);
        verify(bridge).manage(user, command);
    }

    @Test void conversationRequiresLiveProjectVisibilityAndIgnoresCallerSuppliedIdentity() throws Exception {
        var context = mock(QueryAccessService.Access.class);
        when(access.access(request)).thenReturn(context);
        var project = UUID.randomUUID().toString();
        var body = JSONObject.of("op", "list", "projectId", project, "actor", "other");
        assertThrows(OwnerRefusal.class, () -> controller.conversations(request, body));
        verifyNoInteractions(bridge);
        when(queries.actionTargetExists(TaxisBridge.PROJECT_TARGET, project, Admission.ALL, context)).thenReturn(true);
        controller.conversations(request, body);
        verify(bridge).conversations(user, JSONObject.of("op", "list", "projectId", project));
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn("preview");
        assertThrows(OwnerRefusal.class, () -> controller.conversations(request, body));
    }

    @Test void detailsRequireBothProjectAndExactRowAndCannotChooseAnArbitraryClass() throws Exception {
        var context = mock(QueryAccessService.Access.class);
        when(access.access(request)).thenReturn(context);
        var project = UUID.randomUUID().toString();
        var id = UUID.randomUUID().toString();
        var body = JSONObject.of("kind", "delivery", "projectId", project, "id", id, "actor", "other");
        var target = TaxisBridge.DETAIL_TARGETS.get("delivery");
        when(queries.actionTargetExists(target, id, Admission.ALL, context)).thenReturn(true);
        assertThrows(OwnerRefusal.class, () -> controller.details(request, body));
        when(queries.actionTargetExists(TaxisBridge.PROJECT_TARGET, project, Admission.ALL, context)).thenReturn(true);
        for (String kind : List.of("review", "issue", "plan", "evidence", "arbitrary")) {
            body.put("kind", kind);
            assertThrows(OwnerRefusal.class, () -> controller.details(request, body));
        }
        verifyNoInteractions(bridge);
        body.put("kind", "delivery");
        controller.details(request, body);
        verify(bridge).details(user, JSONObject.of("kind", "delivery", "id", id, "projectId", project));
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn("preview");
        assertThrows(OwnerRefusal.class, () -> controller.details(request, body));
    }

    @Test void checksDraftAndDeliveryVisibilityAgainstTheirOwnActions() throws Exception {
        checkAssignmentScope("draft","RequestDraft");
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn(null);
        clearInvocations(bridge);
        checkAssignmentScope("delivery","SubmitDeliverable");
    }

    private void checkAssignmentScope(String purpose, String operation) throws Exception {
        var action = TaxisCatalogue.action("site", "creator", operation, List.of(TaxisBridge.PROJECT));
        when(actions.queryById(action.getId())).thenReturn(new Object[]{action, "function"});
        when(functions.queryById("function")).thenReturn(action.getFunction());
        when(bridge.supports(action)).thenReturn(true);
        when(authorization.standalone(subject, action, ExecutionTarget.LIVE)).thenReturn(Admission.ALL);
        var project = UUID.randomUUID().toString();
        var assignment = UUID.randomUUID().toString();
        var expected = JSONObject.of("purpose", purpose, "projectId", project, "assignmentId", assignment, "round", 2);
        var body = new JSONObject(expected);
        body.put("actor", "other");
        body.put("planId", project);
        var context = mock(QueryAccessService.Access.class);
        when(access.access(request)).thenReturn(context);
        assertThrows(OwnerRefusal.class, () -> controller.resources(request, body));
        verify(bridge, never()).resources(any(), any());
        when(queries.actionTargetExists(action.getTarget(), project, Admission.ALL, context)).thenReturn(true);
        controller.resources(request, body);
        verify(bridge).resources(user, expected);
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn("preview");
        assertThrows(OwnerRefusal.class, () -> controller.resources(request, body));
    }

    @Test void enforcesTheProjectScopeAndForwardsOnlyTheSelectedIdentifiers() throws Exception {
        var action = TaxisCatalogue.action("site", "creator", "SavePlanDraft", List.of(TaxisBridge.PROJECT));
        when(actions.queryById(action.getId())).thenReturn(new Object[]{action, "function"});
        when(functions.queryById("function")).thenReturn(action.getFunction());
        when(bridge.supports(action)).thenReturn(true);
        var project = UUID.randomUUID().toString();
        var plan = UUID.randomUUID().toString();
        var body = JSONObject.of("purpose", "plan", "projectId", project, "planId", plan, "op", "save", "actor", "other");
        when(authorization.standalone(subject, action, ExecutionTarget.LIVE)).thenReturn(Admission.ALL);
        var context = mock(QueryAccessService.Access.class);
        when(access.access(request)).thenReturn(context);
        assertThrows(OwnerRefusal.class, () -> controller.resources(request, body));
        verify(bridge, never()).resources(any(), any());
        when(queries.actionTargetExists(action.getTarget(), project, Admission.ALL, context)).thenReturn(true);
        controller.resources(request, body);
        verify(bridge).resources(user, JSONObject.of("projectId", project, "planId", plan));
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn("preview");
        assertThrows(OwnerRefusal.class, () -> controller.resources(request, body));
    }

    @Test void myWorkRejectsPreviewAndForgedRequestFields() throws Exception {
        var context = fullContext();
        var list = JSONObject.of("op", "list", "bucket", "pending");
        assertThrows(OwnerRefusal.class,
                () -> controller.myWork(request, new JSONObject(list) {{ put("actor", "other"); }}));
        assertThrows(OwnerRefusal.class,
                () -> controller.myWork(request, new JSONObject(list) {{ put("permissions", List.of("all")); }}));
        assertThrows(OwnerRefusal.class,
                () -> controller.myWork(request, JSONObject.of("op", "list", "bucket", "unknown")));
        verify(bridge, never()).myWork(any(), any());

        when(request.getHeader(PreviewExecution.HEADER)).thenReturn("preview");
        assertThrows(OwnerRefusal.class, () -> controller.myWork(request, list));
        verify(bridge, never()).myWork(any(), any());
    }

    @Test void myWorkFiltersProjectRecordFieldsAndActionsBeforeCounting() throws Exception {
        var context = fullContext();
        var subject = authorization.subject(user);
        var projectA = UUID.randomUUID().toString();
        var projectB = UUID.randomUUID().toString();
        var projectC = UUID.randomUUID().toString();
        var claimA = candidate("assignment", UUID.randomUUID().toString(), projectA, "pending", "claim",
                "AcknowledgeAssignment", "StartWork");
        var reviewB = candidate("review", UUID.randomUUID().toString(), projectB, "pending", "review",
                "AcceptWork", "RequestRework");
        var deliverC = candidate("assignment", UUID.randomUUID().toString(), projectC, "pending", "deliver",
                "SubmitDeliverable");
        when(bridge.myWork(eq(user), any())).thenReturn(page(List.of(claimA, reviewB, deliverC), null));
        allowOperations(context, subject, projectA, "AcknowledgeAssignment", "StartWork");
        when(queries.actionTargetExists(eq(TaxisBridge.PROJECT_TARGET), anyString(), any(), eq(context))).thenAnswer(
                invocation -> !projectB.equals(invocation.getArgument(1)));
        var assignmentC = deliverC.getJSONObject("ref").getString("subjectId");
        when(queries.actionTargetExists(eq(TaxisApplication.ASSIGNMENT_TARGET), eq(assignmentC), any(), eq(context)))
                .thenReturn(false);

        var result = controller.myWork(request, JSONObject.of("op", "list", "bucket", "pending", "pageSize", 30));
        assertTrue(result.getBooleanValue("complete"));
        assertEquals(1, result.getJSONObject("counts").getIntValue("pending"));
        assertEquals(1, result.getJSONArray("items").size());
        var item = result.getJSONArray("items").getJSONObject(0);
        assertEquals(projectA, item.getJSONObject("ref").getString("projectId"));
        assertEquals(List.of("AcknowledgeAssignment", "StartWork"),
                item.getJSONArray("availableActions").toJavaList(String.class));
        assertFalse(item.containsKey("_sort"));
        verify(bridge).myWork(eq(user), argThat(query -> "list".equals(query.getString("op"))
                && "pending".equals(query.getString("bucket"))
                && query.getIntValue("pageSize") == 100));
    }

    @Test void myWorkRestrictsHiddenFieldsAndReturnsUniformUnavailableOnResolve() throws Exception {
        var restricted = restrictedContext();
        var project = UUID.randomUUID().toString();
        var subject = authorization.subject(user);
        var item = candidate("assignment", UUID.randomUUID().toString(), project, "pending", "deliver",
                "SubmitDeliverable");
        when(bridge.myWork(eq(user), any())).thenReturn(page(List.of(item), null));
        when(queries.actionTargetExists(any(), anyString(), any(), any())).thenReturn(true);
        allowOperations(restricted, subject, project, "SubmitDeliverable");

        var result = controller.myWork(request, JSONObject.of("op", "list", "bucket", "pending"));
        var filtered = result.getJSONArray("items").getJSONObject(0);
        assertFalse(filtered.containsKey("title"));
        assertTrue(filtered.getJSONArray("restrictions").contains("TITLE_RESTRICTED"));

        var ref = item.getJSONObject("ref");
        when(bridge.myWork(eq(user), argThat(query -> "resolve".equals(query.getString("op")))))
                .thenReturn(item);
        var resolved = controller.myWork(request, JSONObject.of("op", "resolve", "ref", ref));
        assertEquals(ref.getString("subjectId"), resolved.getJSONObject("ref").getString("subjectId"));
        var missing = JSONObject.of("projectId", project, "family", "assignment",
                "subjectId", UUID.randomUUID().toString(), "round", 1);
        when(bridge.myWork(eq(user), argThat(query -> "resolve".equals(query.getString("op")))))
                .thenThrow(new OwnerRefusal("TAXIS_FORBIDDEN", "not the assignee"));
        var refused = assertThrows(OwnerRefusal.class,
                () -> controller.myWork(request, JSONObject.of("op", "resolve", "ref", missing)));
        assertEquals("TAXIS_UNAVAILABLE", refused.code());
    }

    @Test void myWorkUsesOpaqueBoundaryCursorAndRejectsCrossFilterReuse() throws Exception {
        var context = fullContext();
        var subject = authorization.subject(user);
        var project = UUID.randomUUID().toString();
        var one = candidate("assignment", UUID.randomUUID().toString(), project, "pending", "claim", "StartWork");
        var two = candidate("assignment", UUID.randomUUID().toString(), project, "pending", "claim", "StartWork");
        var three = candidate("assignment", UUID.randomUUID().toString(), project, "pending", "claim", "StartWork");
        one.getJSONObject("_sort").put("key", "a");
        two.getJSONObject("_sort").put("key", "b");
        three.getJSONObject("_sort").put("key", "c");
        when(bridge.myWork(eq(user), any())).thenReturn(page(List.of(one, two, three), null));
        when(queries.actionTargetExists(any(), anyString(), any(), any())).thenReturn(true);
        allowOperations(context, subject, project, "StartWork");
        when(bridge.myWorkCursor(eq(user), any(), any())).thenReturn("signed-cursor");

        var first = controller.myWork(request, JSONObject.of("op", "list", "bucket", "pending", "pageSize", 1));
        assertEquals("signed-cursor", first.getString("nextCursor"));
        var boundary = new JSONObject(one.getJSONObject("_sort"));
        when(bridge.readMyWorkCursor(eq(user), any(), eq("signed-cursor"))).thenReturn(boundary);
        var second = controller.myWork(request, JSONObject.of("op", "list", "bucket", "pending",
                "pageSize", 1, "cursor", "signed-cursor"));
        assertEquals(1, second.getJSONArray("items").size());
        assertEquals(two.getJSONObject("ref").getString("subjectId"),
                second.getJSONArray("items").getJSONObject(0).getJSONObject("ref").getString("subjectId"));
        assertEquals("signed-cursor", second.getString("nextCursor"));

        when(bridge.readMyWorkCursor(eq(user), any(), eq("tampered")))
                .thenThrow(new OwnerRefusal("TAXIS_INVALID_CURSOR", "bad cursor"));
        var invalid = assertThrows(OwnerRefusal.class,
                () -> controller.myWork(request, JSONObject.of("op", "list", "bucket", "pending", "cursor", "tampered")));
        assertEquals("TAXIS_INVALID_CURSOR", invalid.code());
    }

    @Test void projectContextUsesStrictLifecycleAllowlistAndProjectVisibility() throws Exception {
        var context = fullContext();
        var project = UUID.randomUUID().toString();
        var parameters = new JSONObject();
        parameters.put("reason", "  试点取消  ");
        var body = JSONObject.of("op", "lifecycle", "projectId", project, "projectRevision", 7,
                "intent", "terminate_project", "parameters", parameters);
        assertThrows(OwnerRefusal.class, () -> controller.projectContext(request, body));
        verifyNoInteractions(bridge);
        when(queries.actionTargetExists(TaxisBridge.PROJECT_TARGET, project, Admission.ALL, context)).thenReturn(true);
        var expected = JSONObject.of("op", "lifecycle", "projectId", project, "projectRevision", 7,
                "intent", "terminate_project",
                "parameters", JSONObject.of("reason", "试点取消"));
        when(bridge.projectContext(user, expected)).thenReturn(JSONObject.of("ready", true));
        assertEquals(true, controller.projectContext(request, body).getBooleanValue("ready"));
        verify(bridge).projectContext(user, expected);

        for (var forged : List.of(
                JSONObject.of("op", "graph", "projectId", project, "projectRevision", 7),
                JSONObject.of("op", "lifecycle", "projectId", project, "projectRevision", -1,
                        "intent", "terminate_project"),
                JSONObject.of("op", "lifecycle", "projectId", project, "projectRevision", 7,
                        "intent", "delete_project"),
                JSONObject.of("op", "lifecycle", "projectId", project, "projectRevision", 7,
                        "intent", "pause_project", "actor", "other"),
                JSONObject.of("op", "lifecycle", "projectId", project, "projectRevision", 7,
                        "intent", "pause_project", "parameters", JSONObject.of("reason", "x", "force", true))))
            assertThrows(OwnerRefusal.class, () -> controller.projectContext(request, forged));
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn("preview");
        assertThrows(OwnerRefusal.class, () -> controller.projectContext(request, body));
    }

    private QueryAccessService.Access fullContext() {
        var permission = new UserDataPermission();
        permission.setFullData(true);
        return context(permission);
    }

    private QueryAccessService.Access restrictedContext() {
        var permission = new UserDataPermission(false, List.of(
                fields("taxis_project_v1", "title", "rev"),
                fields("taxis_plan_work_v1", "reviewer"),
                fields("taxis_assignment_v1", "actor_id", "due_at", "accept_by"),
                fields("taxis_deliverable_revision_v1", "submitted_by"),
                fields("taxis_decision_v1", "actor_id")), List.of(), Set.of());
        return context(permission);
    }

    private QueryAccessService.Access context(UserDataPermission permission) {
        when(request.getHeader(PreviewExecution.HEADER)).thenReturn(null);
        var context = mock(QueryAccessService.Access.class);
        when(context.permission()).thenReturn(permission);
        when(access.access(request)).thenReturn(context);
        when(authorization.subject(user)).thenReturn(subject);
        return context;
    }

    private static FieldPermission fields(String name, String... values) {
        return new FieldPermission(name, new java.util.HashSet<>(Set.of(values)), new java.util.HashSet<>());
    }

    private void allowOperations(QueryAccessService.Access context,
            io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext subject,
            String project, String... operations) {
        Map<String, Action> catalogue = new HashMap<>();
        for (String operation : operations) {
            var action = TaxisCatalogue.action("site", "creator", operation, List.of(TaxisBridge.PROJECT));
            catalogue.put(action.getId(), action);
        }
        when(actions.queryById(anyString())).thenAnswer(invocation -> {
            var found = catalogue.get(invocation.<String>getArgument(0));
            return found == null ? null : new Object[]{found, found.getFunction().getId()};
        });
        when(functions.queryById(anyString())).thenAnswer(invocation -> {
            var id = invocation.<String>getArgument(0);
            return catalogue.values().stream().filter(action -> action.getFunction().getId().equals(id))
                    .findFirst().map(Action::getFunction).orElse(null);
        });
        when(bridge.supports(any())).thenReturn(true);
        when(authorization.standalone(eq(subject), any(), eq(ExecutionTarget.LIVE))).thenReturn(Admission.ALL);
        when(queries.actionTargetExists(any(), anyString(), any(), eq(context))).thenReturn(true);
    }

    private static JSONObject page(List<JSONObject> items, String next) {
        var result = new JSONObject();
        result.put("complete", true);
        result.put("items", new JSONArray(items));
        result.put("nextCursor", next);
        return result;
    }

    private static JSONObject candidate(String family, String subjectId, String projectId,
            String bucket, String kind, String... actions) {
        var ref = JSONObject.of("projectId", projectId, "family", family,
                "subjectId", subjectId, "round", 1);
        var item = JSONObject.of("ref", ref, "bucket", bucket, "kind", kind,
                "projectRevision", 7, "projectStatus", "active", "projectTitle", "Visible project",
                "planWorkId", UUID.randomUUID().toString(), "title", "Sensitive work title",
                "previousActorId", "previous", "nextActorId", "next",
                "revisionNo", 1, "openItems", List.of("result"), "requiredItem", "result",
                "dueAt", null, "eventAt", "2026-12-31T00:00:00Z",
                "availableActions", List.of(actions), "detailRefs", new JSONObject(),
                "restrictions", new JSONArray());
        item.put("_sort", JSONObject.of("rank", 1, "due", null,
                "event", "2026-12-31T00:00:00Z", "key", subjectId));
        return item;
    }
}
