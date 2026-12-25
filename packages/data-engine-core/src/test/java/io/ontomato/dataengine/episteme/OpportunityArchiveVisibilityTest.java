package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.contains;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.SqlArrayValue;

class OpportunityArchiveVisibilityTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final OntologyQueryService ontology = mock(OntologyQueryService.class);
    private final OpportunityArchiveVisibility visibility = new OpportunityArchiveVisibility(jdbc, ontology);
    private final List<String> documents = List.of("doc-visible", "doc-denied", "doc-ordinary");

    @BeforeEach void archiveMappings() {
        when(jdbc.queryForObject(contains("to_regclass"), eq(Boolean.class), any(String.class))).thenReturn(true);
        when(jdbc.queryForList(contains("SELECT document_id,object_id"), any(SqlArrayValue.class))).thenReturn(List.of(
            Map.of("document_id", "doc-visible", "object_id", "allowed-opportunity"),
            Map.of("document_id", "doc-denied", "object_id", "restricted-opportunity")));
    }

    @Test void intersectsTheSpaceDocumentListWithTheOriginalRowScope() {
        var permission = new UserDataPermission();
        permission.setFullData(true);
        when(ontology.execute(any(), any())).thenAnswer(invocation -> {
            QueryAccessService.Access caller = invocation.getArgument(1);
            assertEquals("reader", caller.user().getId());
            assertEquals("demo", caller.user().getDomainId());
            JSONObject dsl = invocation.getArgument(0);
            var step = dsl.getJSONObject("answer").getJSONArray("steps").getJSONObject(0);
            var object = step.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            assertEquals("opportunity", object.getString("class"));
            assertEquals("id", object.getJSONObject("conditions").getJSONObject("properties").getString("field"));
            return Map.of("data", List.of(Map.of("answer", List.of(Map.of("id", "allowed-opportunity")))));
        });
        assertEquals(List.of("doc-visible", "doc-ordinary"), visibility.visible(permission, "reader", "demo", documents));
    }

    @Test void deniesProtectedDocumentsWhenTheReaderLacksDetailFields() {
        var permission = new UserDataPermission();
        var fields = new FieldPermission("opportunity");
        fields.getVisibleFields().addAll(EpistemeActions.OPPORTUNITY_ARCHIVE_ATTRIBUTES);
        fields.getVisibleFields().remove("pain_points");
        fields.getGroupableColumns().add("pain_points");
        permission.addFieldPermission(fields);
        assertEquals(List.of("doc-ordinary"), visibility.visible(permission, "reader", "demo", documents));
        verifyNoInteractions(ontology);
    }

    @Test void incompleteRowResultsCannotGrantProtectedDocuments() {
        var permission = new UserDataPermission();
        permission.setFullData(true);
        when(ontology.execute(any(), any())).thenReturn(Map.of("data", List.of(Map.of("truncated", true,
            "answer", List.of(Map.of("id", "allowed-opportunity"))))));
        assertEquals(List.of("doc-ordinary"), visibility.visible(permission, "reader", "demo", documents));
    }
}
