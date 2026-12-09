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
