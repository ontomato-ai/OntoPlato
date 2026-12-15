package io.ontomato.dataengine.service.agent;

import io.ontomato.dataengine.episteme.EpistemeReadService;
import io.ontomato.dataengine.episteme.EpistemeSpaceAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.*;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

class OntologyRetrievalAdmissionTest {
    @Test void directAdmissionChecksTheExecutionUserBeforeCreatingASession() {
        var store = mock(OntologyAgentStore.class);
        var retrieverAccess = mock(RetrieverAccess.class);
        var subject = mock(SubjectContext.class);
        when(retrieverAccess.subject(new OntologyAgentStore.Owner("executor", "domain"))).thenReturn(subject);
        doThrow(new AgentHttpException(403, "OBJECT_FORBIDDEN", "Denied"))
            .when(retrieverAccess).require(subject, Verb.USE);
        var service = new OntologyRetrievalService(store, null, mock(OntologyAgentDefinitions.class), null, null, null, null, null, null, null, null, null, retrieverAccess, mock(EpistemeReadService.class), mock(EpistemeSpaceAccess.class));
        var user = new QueryAccessService.GrantUser("executor", "domain");
        var access = new QueryAccessService.Access(user, null, null, null, null);
        var context = new OntologyAgentAccess.Context(new OntologyAgentStore.Owner("initiator", "domain"),
            access, null, null, "en", null, null, "executor");

        assertEquals(403, assertThrows(AgentHttpException.class,
            () -> service.begin("run", new JSONObject(), context)).status());
        verifyNoInteractions(store);
    }

    @Test void retrieverKnowledgeSpacesNarrowEffectiveAccessPermissionAndRejectDisjointCallerScope() throws Exception {
        var store = mock(OntologyAgentStore.class);
        var definitions = mock(OntologyAgentDefinitions.class);
        var ontology = mock(OntologyQueryService.class);
        var episteme = mock(EpistemeReadService.class);
        var knowledgeSpaces = mock(EpistemeSpaceAccess.class);
        var owner = new OntologyAgentStore.Owner("user", "domain");
        String session = "11111111-1111-4111-8111-111111111111";
        String run = "22222222-2222-4222-8222-222222222222";
        String callerId = "33333333-3333-4333-8333-333333333333";

        when(store.run(session, run, owner)).thenReturn(JSONObject.of(
            "id", run, "caller_id", callerId, "request", JSONObject.of("message", "follow up")));
        when(store.retrieval(session, owner)).thenReturn(JSONObject.of(
            "input", JSONObject.of("question", "q", "classNames", List.of(), "previousDatasetIds", List.of()),
            "decisions", List.of()));
        when(store.rows(anyString(), any(), any())).thenReturn(List.of());
        when(ontology.knowledge(any(), any())).thenReturn(JSONObject.of("items", List.of()));
        when(ontology.overview(any())).thenReturn(JSONObject.of("classes", List.of()));
        when(episteme.reasoningTerms(any(), anyString(), anyList(), anyInt())).thenReturn(List.of());

        doAnswer(call -> {
            UserDataPermission perm = call.getArgument(0);
            List<String> selected = call.getArgument(3);
            perm.setKnowledgeSpaceIds(List.copyOf(selected));
            return null;
        }).when(knowledgeSpaces).constrainToScopes(any(), eq("user"), eq("domain"), anyList());

        when(store.caller(callerId, owner, false)).thenReturn(JSONObject.of(
            "closed", false,
            "input", JSONObject.of("classNames", List.of(), "knowledgeSpaceIds", List.of("space-a", "space-b"))));
        when(definitions.readRetrieverDefinition("domain")).thenReturn(JSONObject.of(
            "knowledgeSpaceIds", List.of("space-b", "space-c")));

        var service = new OntologyRetrievalService(store, null, definitions, ontology, null, null, null, null,
            null, null, null, null, mock(RetrieverAccess.class), episteme, knowledgeSpaces);
        var access = new QueryAccessService.Access(new QueryAccessService.GrantUser("user", "domain"),
            new UserDataPermission(), null, null, null);
        var context = new OntologyAgentAccess.Context(owner, access, null, null, "en", null, callerId, null);

        service.prepareSteer(session, run, JSONObject.of("role", "user", "content", "more"), context);

        var passedAccess = ArgumentCaptor.forClass(QueryAccessService.Access.class);
        verify(ontology).knowledge(any(), passedAccess.capture());
        assertEquals(List.of("space-b"), passedAccess.getValue().permission().getKnowledgeSpaceIds());

        when(definitions.readRetrieverDefinition("domain")).thenReturn(JSONObject.of(
            "knowledgeSpaceIds", List.of("space-only-other")));
        assertEquals(403, assertThrows(AgentHttpException.class,
            () -> service.prepareSteer(session, run, JSONObject.of("role", "user", "content", "more"), context)).status());
    }
    @Test void retrievalAdmissionDoesNotGrantTheExecutorQueryAccess() {
        var identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenReturn(new QueryAccessService.GrantUser("executor", "domain"));
        var queries = new QueryAccessService(identity, mock(UserPermissionSvc.class), mock(QueryGrantService.class));
        var request = new MockHttpServletRequest();

        assertEquals("executor", queries.forRetrievalAdmission(request).user().getId());
        verify(identity, never()).requireQueryAccess();

        request.setAttribute(QueryGrantService.ATTRIBUTE,
            JSONObject.of("purpose", "retrieval-exploration", "userId", "executor", "domainId", "domain"));
        doThrow(new ResponseStatusException(HttpStatus.FORBIDDEN)).when(identity).requireQueryAccess("executor", "domain");
        assertEquals(HttpStatus.FORBIDDEN,
            assertThrows(ResponseStatusException.class, () -> queries.access(request)).getStatusCode());
    }
}
