package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

class EpistemeObjectOptionsTest {
    @Test void pickerUsesOnlyReadableTypesAndRoutesSearchThroughGovernedQueries() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.rule(access)).thenReturn(Map.of("classDef", List.of(
            JSONObject.of("className", "Staff", "showName", "教职工", "attrs", JSONArray.of(
                JSONObject.of("name", "staffId", "primaryKey", true), JSONObject.of("name", "name"), JSONObject.of("name", "account"))),
            JSONObject.of("className", "episteme_document", "attrs", JSONArray.of(JSONObject.of("name", "id", "primaryKey", true))))));
        when(ontology.execute(any(), eq(access))).thenAnswer(invocation -> {
            JSONObject input = invocation.getArgument(0);
            var object = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            assertEquals("Staff", object.getString("class"));
            assertTrue(object.getJSONObject("conditions").toJSONString().contains("like"));
            return Map.of("data", List.of(Map.of("answer", List.of(Map.of("id", "staff-1", "name", "Test Staff", "account", "A001")))));
        });
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertEquals(List.of("Staff"), reads.objectTypes(access).stream().map(row -> row.getString("name")).toList());
        var result = reads.objectOptions(access, "Staff", "A001", 30);
        assertEquals("staff-1", result.getJSONArray("items").getJSONObject(0).getString("id"));
        assertEquals("Test Staff", result.getJSONArray("items").getJSONObject(0).getString("label"));
        assertThrows(ResponseStatusException.class, () -> reads.objectOptions(access, "Hidden", "", 30));
        verify(ontology, times(1)).execute(any(), eq(access));
    }
}
