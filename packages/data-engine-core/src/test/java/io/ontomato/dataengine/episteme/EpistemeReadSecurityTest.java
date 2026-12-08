package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.server.ResponseStatusException;

class EpistemeReadSecurityTest {
    private EpistemeReadService service(boolean local) {
        return new EpistemeReadService(mock(OntologyQueryService.class), mock(EmbeddingService.class), mock(JdbcTemplate.class), local, "public");
    }
    @Test void hiddenOrUnknownLabelsCannotBecomePublicByOmission() {
        var service = service(false);
        assertThrows(ResponseStatusException.class, () -> service.requireEgress(new JSONObject(), false));
        assertThrows(ResponseStatusException.class, () -> service.requireEgress(JSONObject.of("labels", "[\"restricted\"]"), true));
        assertDoesNotThrow(() -> service.requireEgress(JSONObject.of("labels", "[\"public\"]"), false));
    }
    @Test void localModelPermissionNeverAllowsExternalMcpExport() {
        var service = service(true);
        var document = JSONObject.of("labels", "[\"restricted\"]");
        assertDoesNotThrow(() -> service.requireEgress(document, true));
        assertThrows(ResponseStatusException.class, () -> service.requireEgress(document, false));
    }

    @Test void reasoningReceivesOnlyMappingsWithReadableTargetsAndEligibleSpaceLabels() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.rule(access)).thenReturn(Map.of("classDef", List.of(
            JSONObject.of("className", "episteme_space"), JSONObject.of("className", "episteme_term"),
            JSONObject.of("className", "Pump", "attrs", JSONArray.of(JSONObject.of("name", "id", "primaryKey", true), JSONObject.of("name", "capacity"))))));
        when(ontology.execute(any(), eq(access))).thenAnswer(invocation -> {
            JSONObject input = invocation.getArgument(0);
            var object = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            var rows = switch (object.getString("class")) {
                case "episteme_term" -> List.of(
                    JSONObject.of("text", "flow", "target_kind", "property", "target_class", "Pump", "target_id", "capacity", "space_id", "public-space"),
                    JSONObject.of("text", "flow", "target_kind", "property", "target_class", "Pump", "target_id", "hidden", "space_id", "public-space"),
                    JSONObject.of("text", "flow", "target_kind", "type", "target_class", "Pump", "space_id", "restricted-space"),
                    JSONObject.of("text", "flow", "target_kind", "object", "target_class", "Pump", "target_id", "hidden-row", "space_id", "public-space"));
                case "episteme_space" -> {
                    var space = object.getJSONObject("conditions").getJSONObject("properties").getString("value");
                    yield List.of(JSONObject.of("labels", "public-space".equals(space) ? "[\"public\"]" : "[\"restricted\"]"));
                }
                default -> List.of();
            };
            return Map.of("data", List.of(Map.of("answer", rows)));
        });
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertEquals(List.of(JSONObject.of("term", "flow", "kind", "property", "className", "Pump", "target", "capacity")),
            reads.reasoningTerms(access, "What is the flow?", List.of("Pump"), 10));
        assertTrue(reads.reasoningTerms(access, "What is the flow?", List.of("Site"), 10).isEmpty());
    }
    @Test void feedbackCannotExposeAHiddenSourcePassage() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.execute(any(), eq(access))).thenAnswer(invocation -> {
            JSONObject input = invocation.getArgument(0);
            var object = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            var rows = "episteme_feedback".equals(object.getString("class"))
                ? List.of(JSONObject.of("id", "feedback", "passage_id", "hidden", "document_id", "doc", "comment", "Restricted source text"))
                : List.of();
            return Map.of("data", List.of(Map.of("answer", rows)));
        });
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertTrue(reads.query(access, "feedback", null, 100).isEmpty());
    }

}
