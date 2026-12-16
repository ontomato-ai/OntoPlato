package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class EpistemeLinksTest {
    private final EpistemeReadService reads = mock(EpistemeReadService.class);
    private final QueryAccessService.Access access = mock(QueryAccessService.Access.class);
    private final EpistemeLinks links = new EpistemeLinks(reads);
    private final JSONObject input = JSONObject.of("space_id", "space", "class_name", "Pump", "object_id", "P-2");
    private JSONObject passage(String id, int ordinal) {
        return JSONObject.of("id", id, "document_id", "doc", "version_id", "v2", "version_no", 2,
            "parse_revision", 2, "ordinal", ordinal, "text", "Check pump", "location", JSONObject.of("page", 3));
    }
    private JSONObject mention(String id, String passage, String state) {
        return JSONObject.of("id", id, "passage_id", passage, "document_id", "doc", "target_class", "Pump", "target_id", "P-2",
            "state", state, "start_offset", 6, "end_offset", 10);
    }
    private void setup() {
        when(reads.query(eq(access), eq("document_relation"), any(), eq(10000))).thenReturn(new JSONArray());
        when(reads.liveObject(any(), any(), any())).thenReturn(JSONObject.of("properties", List.of(JSONObject.of("name", "name", "value", "Pump Two"))));
        when(reads.query(eq(access), eq("document"), any(), eq(10000))).thenReturn(JSONArray.of(JSONObject.of("id", "doc", "title", "Guide", "state", "active", "current_version_id", "v2")));
    }
    @Test void joinsOnlyReadableCurrentEvidenceAndSeparatesReviewCandidates() {
        setup();
        when(reads.filteredPassages(eq(access), any())).thenReturn(List.of(passage("before", 0), passage("p", 1)));
        var malformed = mention("broken", "p", "confirmed"); malformed.put("end_offset", 900);
        when(reads.query(eq(access), eq("mention"), any(), eq(10000))).thenReturn(JSONArray.of(
            mention("confirmed", "p", "confirmed"), mention("candidate", "p", "proposed"), mention("hidden", "hidden", "confirmed"),
            mention("historical", "old", "confirmed"), mention("rejected", "p", "rejected"), malformed));
        var ordinary = links.backlinks(access, input, false, false).getJSONArray("links");
        assertEquals(List.of("confirmed"), ordinary.stream().map(JSONObject::from).map(row -> row.getString("id")).toList());
        assertEquals("pump", ordinary.getJSONObject(0).getString("quote"));
        assertEquals(6, ordinary.getJSONObject(0).getIntValue("quoteStart"));
        assertEquals(10, ordinary.getJSONObject(0).getIntValue("quoteEnd"));
        assertEquals("before", ordinary.getJSONObject(0).getJSONArray("context").getJSONObject(0).getString("id"));
        var reviewer = links.backlinks(access, input, true, false).getJSONArray("links");
        assertEquals(List.of("confirmed", "candidate"), reviewer.stream().map(JSONObject::from).map(row -> row.getString("id")).toList());
    }
    @Test void documentGraphKeepsHomonymsSeparateAndOmitsUnreadableTargetsAndOldParses() {
        setup();
        when(reads.one(access, "document", "doc")).thenReturn(JSONObject.of("id", "doc", "title", "Guide", "current_version_id", "v2"));
        when(reads.one(access, "version", "v2")).thenReturn(JSONObject.of("id", "v2", "document_id", "doc", "parse_revision", 2, "version_no", 2));
        var old = passage("old", 0); old.put("parse_revision", 1);
        when(reads.query(eq(access), eq("passage"), any(), eq(10000))).thenReturn(JSONArray.of(passage("p", 0), old));
        var other = mention("other", "p", "confirmed"); other.put("target_id", "P-3");
        var hidden = mention("hidden", "p", "confirmed"); hidden.put("target_id", "P-4");
        when(reads.liveObject(access, "Pump", "P-4")).thenThrow(new ResponseStatusException(HttpStatus.NOT_FOUND));
        when(reads.query(eq(access), eq("mention"), any(), eq(10000))).thenReturn(JSONArray.of(mention("one", "p", "confirmed"), other, hidden, mention("old", "old", "confirmed")));
        var objects = links.documentLinks(access, JSONObject.of("document_id", "doc", "version_id", "v2")).getJSONArray("objects");
        assertEquals(2, objects.size());
        assertEquals(List.of("P-2", "P-3"), objects.stream().map(JSONObject::from).map(row -> row.getString("objectId")).toList());
        assertEquals(1, objects.getJSONObject(0).getJSONArray("links").size());
    }
    @Test void refusesVersionFromAnotherDocument() {
        when(reads.one(access, "document", "doc")).thenReturn(JSONObject.of("id", "doc"));
        when(reads.one(access, "version", "foreign")).thenReturn(JSONObject.of("id", "foreign", "document_id", "other"));
        assertThrows(IllegalArgumentException.class, () -> links.documentLinks(access, JSONObject.of("document_id", "doc", "version_id", "foreign")));
    }
    @Test void globalGraphUsesOnlyReadableCurrentEvidenceAndKeepsIsolatedDocuments() {
        setup();
        when(reads.query(eq(access), eq("document"), any(), eq(10000))).thenReturn(JSONArray.of(
            JSONObject.of("id", "doc", "space_id", "space", "title", "Guide", "state", "active", "current_version_id", "v2"),
            JSONObject.of("id", "isolated", "space_id", "space", "title", "Draft", "state", "draft"),
            JSONObject.of("id", "foreign", "space_id", "other", "title", "Foreign", "state", "active", "current_version_id", "v2")));
        var historical = passage("old", 0); historical.put("version_id", "v1");
        when(reads.filteredPassages(eq(access), any())).thenReturn(List.of(passage("p", 0), historical));
        var denied = mention("denied", "p", "confirmed"); denied.put("target_id", "P-4");
        var malformed = mention("malformed", "p", "confirmed"); malformed.put("end_offset", 99);
        when(reads.liveObject(access, "Pump", "P-4")).thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN));
        when(reads.query(eq(access), eq("mention"), any(), eq(10000))).thenReturn(JSONArray.of(
            mention("one", "p", "confirmed"), mention("duplicate", "p", "confirmed"), mention("old", "old", "confirmed"),
            mention("candidate", "p", "proposed"), mention("missing", "hidden", "confirmed"), denied, malformed));
        var graph = links.documentGraph(access, JSONObject.of("space_id", "space"));
        assertEquals(List.of("doc", "isolated"), graph.getJSONArray("documents").stream().map(JSONObject::from).map(row -> row.getString("id")).toList());
        var objects = graph.getJSONArray("objects");
        assertEquals(1, objects.size());
        assertEquals("P-2", objects.getJSONObject(0).getString("objectId"));
        assertEquals(1, objects.getJSONObject(0).getJSONArray("mentions").size());
        assertEquals("v2", objects.getJSONObject(0).getJSONArray("mentions").getJSONObject(0).getString("versionId"));
        verify(reads).one(access, "space", "space");
    }
    @Test void scenarioGraphKeepsAuthorizedDocumentsFromTheirOriginalSpaces() {
        setup();
        when(reads.one(access, "space", "scene")).thenReturn(JSONObject.of("scope_type", "scenario"));
        when(reads.query(eq(access), eq("document"), any(), eq(10000))).thenReturn(JSONArray.of(
            JSONObject.of("id", "doc", "space_id", "source", "title", "Guide", "state", "active", "current_version_id", "v2")));
        when(reads.filteredPassages(eq(access), any())).thenReturn(List.of(passage("p", 0)));
        when(reads.query(eq(access), eq("mention"), any(), eq(10000))).thenReturn(JSONArray.of(mention("one", "p", "confirmed")));

        var graph = links.documentGraph(access, JSONObject.of("space_id", "scene"));

        assertEquals("doc", graph.getJSONArray("documents").getJSONObject(0).getString("id"));
        assertEquals("P-2", graph.getJSONArray("objects").getJSONObject(0).getString("objectId"));
        verify(reads).query(access, "document", EpistemeReadService.eq("space_id", "scene"), 10000);
    }

    @Test void draftDocumentLinksIncludeManualRelationsWithoutExtractedEvidence() {
        var source = JSONObject.of("id", "doc", "space_id", "space", "title", "Draft");
        when(reads.one(access, "document", "doc")).thenReturn(source);
        when(reads.one(access, "document", "other")).thenReturn(JSONObject.of("id", "other", "space_id", "space", "title", "Source"));
        when(reads.query(eq(access), eq("document_relation"), any(), eq(10000))).thenReturn(JSONArray.of(
            JSONObject.of("id", "link", "document_id", "doc", "target_document_id", "other", "kind", "references", "note", "Evidence")));
        var result = links.documentLinks(access, JSONObject.of("document_id", "doc"));
        assertTrue(result.getJSONArray("objects").isEmpty());
        assertEquals("references", result.getJSONArray("relations").getJSONObject(0).getString("kind"));
    }

    @Test void chunkingRequiresBoundedIntegersAndSmallerOverlap() {
        assertEquals(1600, EpistemeActions.chunkingOptions(null).getIntValue("maxLength"));
        assertThrows(IllegalArgumentException.class, () -> EpistemeActions.chunkingOptions(JSONObject.of("maxLength", 200, "overlap", 200)));
        assertThrows(IllegalArgumentException.class, () -> EpistemeActions.chunkingOptions(JSONObject.of("maxLength", 200.5)));
        assertThrows(IllegalArgumentException.class, () -> EpistemeActions.chunkingOptions(JSONObject.of("maxLength", 20000)));
        assertEquals(50, EpistemeActions.chunkingOptions(JSONObject.of("maxLength", 500, "overlap", 50)).getIntValue("overlap"));
    }

    @Test void confirmingAMentionDoesNotAddAnAliasOrWriteBusinessData() {
        var jdbc = mock(org.springframework.jdbc.core.JdbcTemplate.class);
        var tx = mock(org.springframework.transaction.PlatformTransactionManager.class);
        when(tx.getTransaction(any())).thenReturn(new org.springframework.transaction.support.SimpleTransactionStatus());
        var ontology = mock(io.ontomato.dataengine.service.AdminService.class);
        when(ontology.getJSONRule("domain")).thenReturn(Map.of("classDef", List.of(JSONObject.of("className", "Pump", "attrs", new JSONArray()))));
        when(jdbc.queryForList(contains("episteme_mention"), eq("m"))).thenReturn(List.of(Map.of("id", "m", "document_id", "doc", "state", "proposed")));
        var actions = new EpistemeActions(jdbc, tx, null, null, ontology, mock(EpistemeAuthority.class), reads, null);
        var action = new io.ontomato.dataengine.bean.action.Action();
        var function = new io.ontomato.dataengine.bean.function.Function(); function.setSourceArtifact(JSONObject.of("operation", "review")); action.setFunction(function);
        var payload = JSONObject.of("kind", "mention", "id", "m", "document_id", "doc", "state", "confirmed", "target_class", "Pump", "target_id", "P-2");
        var result = JSONObject.from(actions.execute(action, JSONObject.of("payload", payload.toJSONString(), "idempotency_key", "review-1"), "en",
            new QueryAccessService.GrantUser("reader", "domain"), io.ontomato.dataengine.service.ExecutionTarget.LIVE, null));
        assertEquals("confirmed", result.getString("state"));
        verify(jdbc, never()).update(contains("episteme_term"), any(Object[].class));
        verify(jdbc, never()).update(contains("UPDATE \"Pump\""), any(Object[].class));
    }
}
