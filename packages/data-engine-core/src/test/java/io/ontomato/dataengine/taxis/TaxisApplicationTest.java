package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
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
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.Optional;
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

    @Test void readsDraftsWithTheScopedDraftActionAndTheAuthenticatedActor() throws Exception {
        var action = TaxisCatalogue.action("site", "creator", "RequestDraft", List.of(TaxisBridge.PROJECT));
        when(actions.queryById(action.getId())).thenReturn(new Object[]{action, "function"});
        when(functions.queryById("function")).thenReturn(action.getFunction());
        when(bridge.supports(action)).thenReturn(true);
        when(authorization.standalone(subject, action, ExecutionTarget.LIVE)).thenReturn(Admission.ALL);
        var project = UUID.randomUUID().toString();
        var assignment = UUID.randomUUID().toString();
        var expected = JSONObject.of("purpose", "draft", "projectId", project, "assignmentId", assignment, "round", 2);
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
}
