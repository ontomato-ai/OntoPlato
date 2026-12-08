package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class EpistemeHistoryTest {
    @Test void historicalSearchRequiresExplicitScopeAndKeepsTheSelectedParseRevision() {
        var service = spy(new EpistemeReadService(null, null, null, false, "public"));
        var access = mock(QueryAccessService.Access.class);
        doAnswer(call -> {
            return switch ((String) call.getArgument(1)) {
                case "document" -> JSONArray.of(JSONObject.of("id", "d", "current_version_id", "v2", "state", "active"));
                case "version" -> JSONArray.of(
                    JSONObject.of("id", "v1", "document_id", "d", "parse_revision", 2, "version_no", 1, "state", "superseded", "processing_state", "indexed"),
                    JSONObject.of("id", "v2", "document_id", "d", "parse_revision", 1, "version_no", 2, "state", "active", "processing_state", "indexed"));
                case "passage" -> JSONArray.of(
                    JSONObject.of("id", "old-parse", "document_id", "d", "version_id", "v1", "parse_revision", 1),
                    JSONObject.of("id", "old", "document_id", "d", "version_id", "v1", "parse_revision", 2),
                    JSONObject.of("id", "current", "document_id", "d", "version_id", "v2", "parse_revision", 1),
                    JSONObject.of("id", "hidden", "document_id", "other", "version_id", "hidden", "parse_revision", 1));
                default -> new JSONArray();
            };
        }).when(service).query(eq(access), anyString(), any(), anyInt());
        var input = JSONObject.of("space_id", "s");
        assertEquals(List.of("current"), service.filteredPassages(access, input).stream().map(row -> row.getString("id")).toList());
        input.put("version_scope", "history");
        var history = service.filteredPassages(access, input);
        assertEquals(List.of("old"), history.stream().map(row -> row.getString("id")).toList());
        assertTrue(history.getFirst().getBooleanValue("historical"));
        input.put("version_scope", "all"); input.put("version_ids", List.of("v2"));
        assertEquals(List.of("current"), service.filteredPassages(access, input).stream().map(row -> row.getString("id")).toList());
    }
}
