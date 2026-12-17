package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;

class EpistemeDeletedSourceSecurityTest {
    @Test void historyRetainsDeletedSourcesButDoesNotAdmitRevokedSources() {
        var ontology = mock(OntologyQueryService.class);
        var permission = new UserDataPermission(); permission.setFullData(true);
        var access = new QueryAccessService.Access(new QueryAccessService.GrantUser("owner", "domain"), permission, null, null, null);
        when(ontology.execute(any(), any())).thenAnswer(call -> {
            JSONObject input = call.getArgument(0);
            String type = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0).getString("class");
            var rows = "episteme_qa".equals(type) ? JSONArray.of(
                JSONObject.of("id", "retained", "sources_json", "[{\"document_id\":\"deleted\",\"passage_id\":\"p1\"}]"),
                JSONObject.of("id", "denied", "sources_json", "[{\"document_id\":\"revoked\",\"passage_id\":\"p2\"}]")) : new JSONArray();
            return Map.of("data", List.of(Map.of("answer", rows)));
        });
        var reads = spy(new EpistemeReadService(ontology, null, null, false, "public"));
        ReflectionTestUtils.setField(reads, "spaceAccess", mock(EpistemeSpaceAccess.class));
        doReturn(JSONArray.of(JSONObject.of("id", "deleted"))).when(reads).deletedDocuments(any(), any(), eq(false));
        doReturn(java.util.Set.of("p1")).when(reads).readableDeletedPassageIds(any(), any(), any());
        var result = reads.query(access, "qa", null, 100);
        assertEquals(1, result.size());
        assertEquals("retained", result.getJSONObject(0).getString("id"));
        assertEquals(List.of("deleted"), result.getJSONObject(0).getList("deleted_source_ids", String.class));
        doReturn(java.util.Set.of()).when(reads).readableDeletedPassageIds(any(), any(), any());
        assertTrue(reads.query(access, "qa", null, 100).isEmpty());
    }

    @Test void feedbackOnAHiddenAnswerCannotUseDeletedDocumentAccessInstead() {
        var ontology = mock(OntologyQueryService.class);
        var permission = new UserDataPermission(); permission.setFullData(true);
        var access = new QueryAccessService.Access(new QueryAccessService.GrantUser("owner", "domain"), permission, null, null, null);
        when(ontology.execute(any(), any())).thenAnswer(call -> {
            JSONObject input = call.getArgument(0);
            String type = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0).getString("class");
            var rows = "episteme_feedback".equals(type) ? JSONArray.of(JSONObject.of("id", "feedback", "qa_id", "hidden",
                "document_id", "deleted", "passage_id", "p1")) : new JSONArray();
            return Map.of("data", List.of(Map.of("answer", rows)));
        });
        var reads = spy(new EpistemeReadService(ontology, null, null, false, "public"));
        ReflectionTestUtils.setField(reads, "spaceAccess", mock(EpistemeSpaceAccess.class));
        doReturn(JSONArray.of(JSONObject.of("id", "deleted"))).when(reads).deletedDocuments(any(), any(), eq(false));
        doReturn(java.util.Set.of("p1")).when(reads).readableDeletedPassageIds(any(), any(), any());
        assertTrue(reads.query(access, "feedback", null, 100).isEmpty());
    }

    @Test void recoveryMetadataKeepsOriginalRowPoliciesAndCannotBeUsedByDelegatedRuns() {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject(anyString(), eq(Boolean.class), any())).thenReturn(true);
        when(jdbc.queryForList(anyString(), eq("domain"), eq("owner"))).thenReturn(List.of());
        when(jdbc.queryForList(contains("episteme_space"))).thenReturn(List.of(Map.of(
            "id", "space", "state", "active", "owner_id", "owner", "scope_type", "personal")));
        var scopes = new EpistemeSpaceAccess(jdbc);
        var permission = new UserDataPermission();
        permission.addRowPermission("policy", "episteme_document", "{\"operator\":\"logic\",\"and\":[{\"field\":\"document_type\",\"operator\":\"=\",\"value\":\"permitted\"}]}");
        permission.getRequiredRowPermissions().put("episteme_document", EpistemeReadService.in("id", List.of("live-document")));
        var user = new QueryAccessService.GrantUser("owner", "domain");
        var access = new QueryAccessService.Access(user, permission, null, null, null);
        var recovery = scopes.deletedMetadataAccess(access, true);
        String filter = recovery.permission().getRowPermissionMQLByClassName("episteme_document").toJSONString();
        assertTrue(filter.contains("permitted"));
        assertTrue(filter.contains("deleted"));
        assertTrue(filter.contains("space"));
        assertTrue(access.permission().getRequiredRowPermissions().get("episteme_document").toJSONString().contains("live-document"));
        var delegated = new QueryAccessService.Access(user, permission, new JSONObject(), null, null);
        assertThrows(ResponseStatusException.class, () -> scopes.deletedMetadataAccess(delegated, true));
    }
}
