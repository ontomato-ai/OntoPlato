package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class EpistemePredicateSearchTest {
    @Test void predicateFilterMatchesConfirmedMountsAndAssertionsOnlyForOntologyPredicates() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.rule(access)).thenReturn(Map.of(
            "classDef", List.of(JSONObject.of("className", "Pump", "attrs", JSONArray.of(
                JSONObject.of("name", "id", "primaryKey", true), JSONObject.of("name", "model")))),
            "relationship_rule", Map.of("located_at", Map.of("fromclass", "Pump", "toclass", "Site"))));
        var service = spy(new EpistemeReadService(ontology, null, null, false, "public"));
        doAnswer(call -> switch ((String) call.getArgument(1)) {
            case "document" -> JSONArray.of(JSONObject.of("id", "d", "space_id", "s", "state", "active", "current_version_id", "v", "current_parse_revision", 1));
            case "version" -> JSONArray.of(JSONObject.of("id", "v", "document_id", "d", "parse_revision", 1, "version_no", 1, "state", "active", "processing_state", "indexed"));
            case "mention" -> {
                String condition = ((JSONObject) call.getArgument(2)).toJSONString();
                if (condition.contains("property_name")) yield condition.contains("model")
                    ? JSONArray.of(JSONObject.of("passage_id", "mounted", "target_class", "Pump", "target_id", "P-1", "property_name", "model", "state", "confirmed")) : new JSONArray();
                yield JSONArray.of(
                    JSONObject.of("passage_id", "mounted", "target_class", "Pump", "target_id", "P-1", "property_name", "model", "state", "confirmed"),
                    JSONObject.of("passage_id", "other-property", "target_class", "Pump", "target_id", "P-1", "property_name", "id", "state", "confirmed"),
                    JSONObject.of("passage_id", "proposed", "target_class", "Pump", "target_id", "P-1", "property_name", "model", "state", "proposed"));
            }
            case "assertion" -> ((JSONObject) call.getArgument(2)).toJSONString().contains("model")
                ? JSONArray.of(JSONObject.of("passage_id", "asserted", "subject_class", "Pump", "subject_id", "P-1", "predicate", "model", "state", "confirmed")) : new JSONArray();
            case "passage" -> JSONArray.of(
                JSONObject.of("id", "mounted", "document_id", "d", "version_id", "v", "parse_revision", 1),
                JSONObject.of("id", "other-property", "document_id", "d", "version_id", "v", "parse_revision", 1),
                JSONObject.of("id", "proposed", "document_id", "d", "version_id", "v", "parse_revision", 1),
                JSONObject.of("id", "asserted", "document_id", "d", "version_id", "v", "parse_revision", 1));
            default -> new JSONArray();
        }).when(service).query(eq(access), anyString(), any(), anyInt());

        var input = JSONObject.of("space_id", "s", "object_type", "Pump", "predicate", "model");
        assertEquals(List.of("mounted", "asserted"), service.filteredPassages(access, input).stream().map(row -> row.getString("id")).toList());
        input.put("predicate", "untrusted_filter");
        assertThrows(IllegalArgumentException.class, () -> service.filteredPassages(access, input));
        input.put("predicate", "located_at");
        assertTrue(service.filteredPassages(access, input).isEmpty());
        input.remove("object_type");
        assertThrows(IllegalArgumentException.class, () -> service.filteredPassages(access, input));
    }
}
