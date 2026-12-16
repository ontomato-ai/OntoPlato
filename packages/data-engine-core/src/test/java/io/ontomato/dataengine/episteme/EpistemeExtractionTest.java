package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class EpistemeExtractionTest {
    @Test void mentionIdentityCannotMatchAPrefixOfAnotherIdentity() {
        assertEquals(-1, EpistemeExtraction.mentionOffset("org:1322", "org:1", 0));
        assertEquals(-1, EpistemeExtraction.mentionOffset("UN259013", "UN25901", 0));
        assertEquals(-1, EpistemeExtraction.mentionOffset("prefix-org:1", "org:1", 0));
        assertEquals(2, EpistemeExtraction.mentionOffset("机构org:1。", "org:1", 0));
        assertEquals(9, EpistemeExtraction.mentionOffset("org:1322 org:1", "org:1", 0));
        assertEquals(0, EpistemeExtraction.mentionOffset("计算机学院负责核对", "计算机学院", 0));
        assertEquals(-1, EpistemeExtraction.mentionOffset("anything", "", 0));
    }
    @Test void unsupportedModelPredicateDoesNotPreventRetainingValidEvidence() throws Exception {
        var reads = mock(EpistemeReadService.class);
        var authority = mock(EpistemeAuthority.class);
        var ontology = mock(OntologyQueryService.class);
        var runtime = mock(AgentRuntimeClient.class);
        var user = new QueryAccessService.GrantUser("reader", "domain");
        var access = mock(QueryAccessService.Access.class);
        when(authority.access(user)).thenReturn(access);
        when(reads.one(access, "document", "doc")).thenReturn(JSONObject.of("id", "doc", "space_id", "space"));
        when(reads.one(access, "version", "version")).thenReturn(JSONObject.of("document_id", "doc", "parse_revision", 1));
        when(reads.query(eq(access), eq("passage"), any(), anyInt())).thenReturn(JSONArray.of(JSONObject.of("id", "passage", "text", "A-1 is inspected every 14 days.")));
        when(reads.query(eq(access), eq("term"), any(), anyInt())).thenReturn(new JSONArray());
        when(reads.candidates(eq(access), anyString())).thenReturn(List.of(JSONObject.of("text", "A-1", "target_class", "Asset", "target_id", "A-1")));
        when(runtime.json(eq("domain"), any(), eq("/v1/models/chat"), eq("POST"), any(), any())).thenReturn(JSONObject.of("content", JSONObject.of("assertions", List.of(
            JSONObject.of("subject_class", "Asset", "subject_id", "A-1", "predicate", "invented", "value", "x", "confidence", 0.8),
            JSONObject.of("subject_class", "Asset", "subject_id", "A-1", "predicate", "interval", "value", 14, "confidence", 0.9))).toJSONString()));
        doThrow(new ResponseStatusException(HttpStatus.FORBIDDEN)).when(authority).requireProperty(user, "Asset", "invented");
        var result = new EpistemeExtraction(reads, authority, ontology, runtime).extract(user, JSONObject.of("document_id", "doc", "version_id", "version"));
        assertEquals(1, result.getJSONArray("mentions").size());
        assertEquals(List.of("interval"), result.getJSONArray("assertions").stream().map(JSONObject::from).map(row -> row.getString("predicate")).toList());
        assertFalse(result.getJSONArray("traces").isEmpty());
    }
}
