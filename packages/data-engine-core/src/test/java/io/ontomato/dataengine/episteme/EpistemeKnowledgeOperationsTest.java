package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONArray;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone;
import io.ontomato.dataengine.service.authorization.AuthorizationService.WorkflowStep;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class EpistemeKnowledgeOperationsTest {
    @Test void equivalentEvaluationSourcesRemainAuthorizedAndLegacyCasesStayStrict() {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var user = new QueryAccessService.GrantUser("reader", "domain");
        when(jdbc.queryForObject(anyString(), eq(String.class), eq("space"))).thenReturn("[\"public\"]");
        when(jdbc.queryForMap(anyString(), eq("p"))).thenReturn(Map.of("space_id", "space", "document_id", "doc", "version_id", "v", "content_hash", "hash"));
        var operations = new EpistemeKnowledgeOperations(jdbc, authority);
        var body = JSONObject.of("space_id", "space", "title", "Inspection", "question", "How often?", "passage_ids", List.of("p"));
        var strict = JSONObject.from(operations.execute("save-evaluation", body, user));
        assertNull(JSONArray.parseArray(strict.getString("sources_json")).getJSONObject(0).get("alternative_group"));
        body.put("evidence_mode", "any");
        var equivalent = JSONObject.from(operations.execute("save-evaluation", body, user));
        assertEquals("equivalent", JSONArray.parseArray(equivalent.getString("sources_json")).getJSONObject(0).getString("alternative_group"));
        doThrow(new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN))
            .when(authority).require(user, "episteme_passage", "p");
        assertThrows(org.springframework.web.server.ResponseStatusException.class, () -> operations.execute("save-evaluation", body, user));
    }
    @Test void scenarioAnswersPreserveSourceIdentityAndRejectRevokedSourceAccess() {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var scopes = mock(EpistemeSpaceAccess.class);
        var user = new QueryAccessService.GrantUser("reader", "domain");
        when(jdbc.queryForObject(anyString(), eq(String.class), eq("scene"))).thenReturn("[\"public\"]");
        when(jdbc.queryForMap(anyString(), eq("p"))).thenReturn(Map.of(
            "space_id", "source", "document_id", "chosen", "version_id", "v1",
            "content_hash", "hash", "labels", "[\"internal\"]"));
        var operations = new EpistemeKnowledgeOperations(jdbc, authority);
        org.springframework.test.util.ReflectionTestUtils.setField(operations, "spaceAccess", scopes);
        var body = JSONObject.of("space_id", "scene", "question", "What is the rule?",
            "answer", "The source rule.", "route", "narrative", "passage_ids", List.of("p"));
        var row = JSONObject.from(operations.execute("save-qa", body, user));
        assertEquals(List.of("public", "internal"), JSONArray.parseArray(row.getString("labels"), String.class));
        assertEquals("chosen", JSONArray.parseArray(row.getString("sources_json")).getJSONObject(0).getString("document_id"));
        verify(scopes).requireEvidenceScope(user, "scene", "chosen", "source");
        doThrow(new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN))
            .when(authority).require(user, "episteme_document", "chosen");
        clearInvocations(jdbc, scopes);
        assertThrows(org.springframework.web.server.ResponseStatusException.class,
            () -> operations.execute("save-qa", body, user));
        verify(scopes, never()).requireEvidenceScope(any(), anyString(), anyString(), anyString());
        verify(jdbc, never()).update(anyString(), org.mockito.ArgumentMatchers.<Object[]>any());
    }
    @Test void extensionWorkflowsCannotApplyStandaloneOrAfterRejection() {
        var actions = new EpistemeActions(null, mock(org.springframework.transaction.PlatformTransactionManager.class), null, null, null, null, null, null);
        var action = new Action();
        var function = new Function();
        function.setSourceArtifact(JSONObject.of("operation", "apply-schema-proposal"));
        action.setFunction(function);
        var user = new QueryAccessService.GrantUser("reviewer", "domain");
        assertThrows(IllegalArgumentException.class, () ->
            actions.executeAdmitted(action, JSONObject.of("decision", "approved"), "zh-CN", user, ExecutionTarget.LIVE, new Standalone()));
        var wrongWorkflow = new WorkflowStep("another-workflow", 1, 1, "run", null, null);
        assertThrows(IllegalArgumentException.class, () ->
            actions.executeAdmitted(action, JSONObject.of("decision", "approved"), "zh-CN", user, ExecutionTarget.LIVE, wrongWorkflow));
        var workflow = new WorkflowStep(EpistemeWorkflow.extensionId("domain", "apply-schema-proposal"), 1, 1, "run", null, null);
        assertEquals("rejected", JSONObject.from(actions.executeAdmitted(action, JSONObject.of("decision", "rejected"), "zh-CN", user, ExecutionTarget.LIVE, workflow)).getString("state"));
    }

    @Test void derivedKnowledgeRequiresSameSpaceEvidenceAndInheritsEverySourceLabel() {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var user = new QueryAccessService.GrantUser("reader", "domain");
        when(jdbc.queryForObject(anyString(), eq(String.class), eq("space"))).thenReturn("[\"internal\"]");
        when(jdbc.queryForMap(anyString(), eq("p"))).thenReturn(Map.of("space_id", "space", "document_id", "doc", "version_id", "version", "content_hash", "hash", "labels", "[\"restricted\"]"));
        var operations = new EpistemeKnowledgeOperations(jdbc, authority);
        var body = JSONObject.of("space_id", "space", "question", "What is the rule?", "answer", "Evidence says…", "route", "narrative", "passage_ids", List.of("p"));
        var row = JSONObject.from(operations.execute("save-qa", body, user));
        assertEquals(List.of("internal", "restricted"), JSONArray.parseArray(row.getString("labels"), String.class));
        assertEquals("proposed", row.getString("state"));
        verify(authority).require(user, "episteme_passage", "p");
        verify(authority).require(user, "episteme_document", "doc");
        when(jdbc.queryForMap(anyString(), eq("p"))).thenReturn(Map.of("space_id", "another", "document_id", "doc"));
        assertThrows(IllegalArgumentException.class, () -> operations.execute("save-qa", body, user));
    }
}
