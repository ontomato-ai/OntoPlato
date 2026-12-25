package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

class EpistemeHttpBoundaryTest {
    @Test void editContextTreatsTheCurrentActiveVersionAsLatestEvenWhenAnUnpublishedDraftExists() throws Exception {
        var reads = mock(EpistemeReadService.class); var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class); var jdbc = mock(JdbcTemplate.class);
        var spaceAccess = mock(EpistemeSpaceAccess.class);
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("writer", "test-domain"));
        when(accessService.access(any())).thenReturn(access);
        when(reads.one(access, "document", "doc-1")).thenReturn(JSONObject.of("id", "doc-1", "state", "active", "current_version_id", "v1"));
        when(reads.one(access, "version", "v1")).thenReturn(JSONObject.of("id", "v1", "document_id", "doc-1", "media_ref", "m1"));
        when(jdbc.queryForObject(anyString(), eq(Integer.class), eq("m1"))).thenReturn(12);
        var controller = new EpistemeController(null, null, null, null, null, reads, accessService, null, jdbc, null, null);
        org.springframework.test.util.ReflectionTestUtils.setField(controller, "spaceAccess", spaceAccess);
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        mvc.perform(post("/episteme/document-edit-context").contentType(MediaType.APPLICATION_JSON)
            .content("{\"document_id\":\"doc-1\",\"version_id\":\"v1\",\"latest_required\":true}"))
            .andExpect(status().isOk());
        verify(spaceAccess).requireDocumentWrite(any(), eq("doc-1"));
        verify(jdbc, never()).queryForObject(anyString(), eq(String.class), any());
    }

    @Test void attributeDocumentBindingUsesTheRealJsonBoundaryAndDocumentWritePermission() throws Exception {
        var reads = mock(EpistemeReadService.class); var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class); var jdbc = mock(JdbcTemplate.class);
        var spaceAccess = mock(EpistemeSpaceAccess.class); var authority = mock(EpistemeAuthority.class);
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("writer", "test-domain"));
        when(accessService.access(any())).thenReturn(access);
        when(reads.one(access, "document", "doc-1")).thenReturn(JSONObject.of("id", "doc-1", "space_id", "space-1", "title", "Guide"));
        when(jdbc.queryForList(anyString(), eq("Equipment"), eq("pump-1"), eq("maintenance"))).thenReturn(List.of(Map.of(
            "class_name", "Equipment", "object_id", "pump-1", "attribute_name", "maintenance", "document_id", "doc-1", "space_id", "space-1")));
        var controller = new EpistemeController(null, null, null, null, null, reads, accessService, null, jdbc, authority, null);
        org.springframework.test.util.ReflectionTestUtils.setField(controller, "spaceAccess", spaceAccess);
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        var response = mvc.perform(post("/episteme/attribute-document-binding").contentType(MediaType.APPLICATION_JSON)
            .content("{\"operation\":\"save\",\"class_name\":\"Equipment\",\"object_id\":\"pump-1\",\"attribute_name\":\"maintenance\",\"document_id\":\"doc-1\",\"space_id\":\"space-1\"}"))
            .andExpect(status().isOk()).andReturn();
        var body = JSONObject.parseObject(response.getResponse().getContentAsString());
        assertTrue(body.getBooleanValue("linked"));
        assertEquals("doc-1", body.getString("document_id"));
        assertEquals("pump-1", body.getString("object_id"));
        verify(authority).require(any(), eq("Equipment"), eq("pump-1"));
        verify(authority).requireProperty(any(), eq("Equipment"), eq("maintenance"));
        verify(spaceAccess).requireDocumentWrite(any(), eq("doc-1"));
        verify(jdbc).update(contains("ON CONFLICT (class_name,object_id,attribute_name)"), eq("Equipment"), eq("pump-1"),
            eq("maintenance"), eq("doc-1"), eq("space-1"), eq("writer"));
        verify(jdbc).queryForList(contains("WHERE class_name=? AND object_id=? AND attribute_name=?"),
            eq("Equipment"), eq("pump-1"), eq("maintenance"));
    }

    private static JSONObject archiveGrant(String actionId, String target, String space) {
        return JSONObject.of("purpose", "action-execution", "writeClassNames", List.of("opportunity"),
            "classScopeMode", "caller", "knowledgeSpaceIds", List.of(space),
            "actionExecution", JSONObject.of("actionId", actionId, "target",
                JSONObject.of("className", "opportunity", "key", target)));
    }

    private static String archiveRequest(String id, String space) {
        return JSONObject.of("class_name", "opportunity", "object_id", id, "space_id", space,
            "document_title", "Opportunity.md", "request_id", "request-1", "phase", "commit").toJSONString();
    }

    @Test void appendAttributeHistoryAdmitsOnlyTheConfiguredActionTargetAndSpace() throws Exception {
        var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class); var actions = mock(EpistemeActions.class);
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("writer", "test-domain"));
        when(access.target()).thenReturn(io.ontomato.dataengine.service.ExecutionTarget.LIVE);
        when(accessService.access(any())).thenReturn(access);
        when(actions.appendAttributeHistory(any(), any(), any())).thenReturn(JSONObject.of("status", "history_appended"));
        var controller = new EpistemeController(null, actions, null, null, null, null, accessService, null, null, null, null);
        var mvc = MockMvcBuilders.standaloneSetup(controller).setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        when(access.grant()).thenReturn(archiveGrant("update-1", "opp-1", "space-1"));
        mvc.perform(post("/episteme/append-attribute-history").contentType(MediaType.APPLICATION_JSON)
            .content(archiveRequest("opp-1", "space-1"))).andExpect(status().isForbidden());
        org.springframework.test.util.ReflectionTestUtils.setField(controller, "opportunityArchiveConfig", JSONObject.of("test-domain",
            JSONObject.of("spaceId", "space-1", "createActionId", "create-1", "updateActionId", "update-1")).toJSONString());
        mvc.perform(post("/episteme/append-attribute-history").contentType(MediaType.APPLICATION_JSON)
            .content(archiveRequest("opp-2", "space-1"))).andExpect(status().isForbidden());
        mvc.perform(post("/episteme/append-attribute-history").contentType(MediaType.APPLICATION_JSON)
            .content(archiveRequest("opp-1", "space-2"))).andExpect(status().isForbidden());
        when(access.grant()).thenReturn(archiveGrant("other-action", "opp-1", "space-1"));
        mvc.perform(post("/episteme/append-attribute-history").contentType(MediaType.APPLICATION_JSON)
            .content(archiveRequest("opp-1", "space-1"))).andExpect(status().isForbidden());
        verifyNoInteractions(actions);
        when(access.grant()).thenReturn(archiveGrant("update-1", "opp-1", "space-1"));
        var response = mvc.perform(post("/episteme/append-attribute-history").contentType(MediaType.APPLICATION_JSON)
            .content(archiveRequest("opp-1", "space-1"))).andExpect(status().isOk()).andReturn();
        assertEquals("history_appended", JSONObject.parseObject(response.getResponse().getContentAsString()).getString("status"));
        verify(actions).appendAttributeHistory(eq(access.user()), argThat(input -> "opp-1".equals(input.getString("object_id"))), any());
    }

    @Test void appendAttributeHistoryTrialDoesNotCallTheLiveArchiveWriter() throws Exception {
        var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class); var actions = mock(EpistemeActions.class);
        var trial = io.ontomato.dataengine.service.ExecutionTarget.actionTrial("sandbox-1", List.of("opportunity"), Long.MAX_VALUE);
        when(access.target()).thenReturn(trial);
        var grant = archiveGrant("draft-1", "sandbox-opp", "space-1");
        grant.put("classNames", List.of("opportunity"));
        grant.put("classScopeMode", "restricted");
        grant.put("executionKind", "action-trial");
        grant.put("contextId", "sandbox-1");
        grant.put("sandboxId", "sandbox-1");
        when(access.grant()).thenReturn(grant);
        when(accessService.access(any())).thenReturn(access);
        var controller = new EpistemeController(null, actions, null, null, null, null, accessService, null, null, null, null);
        var mvc = MockMvcBuilders.standaloneSetup(controller).setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        var response = mvc.perform(post("/episteme/append-attribute-history").contentType(MediaType.APPLICATION_JSON)
            .content(archiveRequest("sandbox-opp", "space-1"))).andExpect(status().isOk()).andReturn();
        assertEquals("simulated", JSONObject.parseObject(response.getResponse().getContentAsString()).getString("status"));
        verifyNoInteractions(actions);
    }

    @Test void linkedAttributeWriterCanReadOnlyTheLatestWritableTextSource() throws Exception {
        var reads = mock(EpistemeReadService.class); var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class); var jdbc = mock(JdbcTemplate.class);
        var spaceAccess = mock(EpistemeSpaceAccess.class);
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("writer", "test-domain"));
        when(accessService.access(any())).thenReturn(access);
        when(reads.one(access, "document", "doc-1")).thenReturn(JSONObject.of("id", "doc-1", "current_version_id", "v1", "state", "active"));
        when(reads.one(access, "version", "v1")).thenReturn(JSONObject.of("id", "v1", "document_id", "doc-1", "media_ref", "media-1"));
        when(jdbc.queryForObject(anyString(), eq(String.class), eq("doc-1"))).thenReturn("v1");
        doReturn("# Manual\n".getBytes(StandardCharsets.UTF_8)).when(jdbc)
            .queryForObject(anyString(), any(RowMapper.class), eq("media-1"));
        var controller = new EpistemeController(null, null, null, null, null, reads, accessService, null, jdbc, null, null);
        org.springframework.test.util.ReflectionTestUtils.setField(controller, "spaceAccess", spaceAccess);
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        var response = mvc.perform(post("/episteme/document-edit-source").contentType(MediaType.APPLICATION_JSON)
            .content("{\"document_id\":\"doc-1\",\"version_id\":\"v1\"}"))
            .andExpect(status().isOk()).andReturn();
        var body = JSONObject.parseObject(response.getResponse().getContentAsString());
        assertEquals("# Manual\n", new String(java.util.Base64.getDecoder().decode(body.getString("bytes")), StandardCharsets.UTF_8));
        verify(spaceAccess).requireDocumentWrite(any(), eq("doc-1"));
    }

    @Test void recycleBinAndDeletionPreviewUseTheRealJsonBoundaryAndCaller() throws Exception {
        var reads = mock(EpistemeReadService.class);
        var accessService = mock(QueryAccessService.class);
        var lifecycle = mock(EpistemeDocumentLifecycle.class);
        var access = mock(QueryAccessService.Access.class);
        when(accessService.access(any())).thenReturn(access);
        when(reads.deletedDocuments(eq(access), any(), eq(true))).thenReturn(new com.alibaba.fastjson2.JSONArray());
        when(lifecycle.preview(access, "doc", "en")).thenReturn(Map.of("document_id", "doc", "pending_tasks", 0));
        var controller = new EpistemeController(null, null, null, null, null, reads, accessService, null, null, null, null);
        org.springframework.test.util.ReflectionTestUtils.setField(controller, "documentLifecycle", lifecycle);
        var mvc = MockMvcBuilders.standaloneSetup(controller).setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        mvc.perform(post("/episteme/recycle-bin").contentType(MediaType.APPLICATION_JSON).content("{\"space_id\":\"space\"}"))
            .andExpect(status().isOk());
        verify(reads).deletedDocuments(eq(access), eq(EpistemeReadService.eq("space_id", "space")), eq(true));
        mvc.perform(post("/episteme/document-deletion-preview").header("Accept-Language", "en").contentType(MediaType.APPLICATION_JSON)
            .content("{\"document_id\":\"doc\"}")) .andExpect(status().isOk());
        verify(lifecycle).preview(access, "doc", "en");
    }

    @Test void partialPassageReadersCannotDownloadTheWholeSource() throws Exception {
        var reads = mock(EpistemeReadService.class); var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class); var jdbc = mock(JdbcTemplate.class);
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("reader", "test-domain"));
        when(accessService.access(any())).thenReturn(access);
        when(reads.one(access, "version", "v1")).thenReturn(JSONObject.of("document_id", "d1", "media_ref", "media", "filename", "source.txt"));
        when(reads.one(access, "document", "d1")).thenReturn(JSONObject.of("id", "d1"));
        when(reads.query(eq(access), eq("passage"), any(), eq(10000))).thenReturn(
            com.alibaba.fastjson2.JSONArray.of(JSONObject.of("id", "p1", "text", "Allowed")));
        when(jdbc.queryForList(anyString(), eq("v1"))).thenReturn(List.of(Map.of("id", "p1", "text", "Allowed"), Map.of("id", "p2", "text", "Restricted")));
        var controller = new EpistemeController(null, null, null, null, null, reads, accessService, null, jdbc, null, null);
        MockMvcBuilders.standaloneSetup(controller).build().perform(get("/episteme/files/v1"))
            .andExpect(status().isForbidden());
        verify(jdbc, never()).queryForObject(anyString(), eq(byte[].class), any());
    }

    @Test void nestedFiltersSurviveTheRealJacksonBoundary() throws Exception {
        var reads = mock(EpistemeReadService.class);
        var controller = new EpistemeController(null, null, null, null, null, reads, mock(QueryAccessService.class), null, null, null, null);
        when(reads.search(any(), any())).thenAnswer(call -> {
            JSONObject body = call.getArgument(1);
            assertEquals("pump", body.getString("query"));
            assertEquals("P-100", body.getJSONArray("object_ids").getString(0));
            assertEquals("active", body.getJSONObject("filters").getString("state"));
            return new com.alibaba.fastjson2.JSONArray();
        });
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        mvc.perform(post("/episteme/search").contentType(MediaType.APPLICATION_JSON)
            .content("{\"query\":\"pump\",\"object_ids\":[\"P-100\"],\"filters\":{\"state\":\"active\"}}"))
            .andExpect(status().isOk());
        verify(reads).search(any(), any());
    }
    @Test void linkEndpointsRespectObjectIdentityAndSelectedVersionAcrossJackson() throws Exception {
        var reads = mock(EpistemeReadService.class);
        var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class);
        when(accessService.access(any())).thenReturn(access);
        var controller = spy(new EpistemeController(null, null, null, null, null, reads, accessService, null, null, null, null));
        doReturn(Map.of("review", "review-action")).when(controller).capabilities();
        when(reads.liveObject(access, "Pump", "P-204")).thenReturn(JSONObject.of("properties", List.of()));
        when(reads.filteredPassages(eq(access), any())).thenReturn(List.of());
        when(reads.query(eq(access), anyString(), any(), eq(10000))).thenReturn(new com.alibaba.fastjson2.JSONArray());
        when(reads.one(access, "document", "doc")).thenReturn(JSONObject.of("id", "doc", "current_version_id", "latest"));
        when(reads.one(access, "version", "historic")).thenReturn(JSONObject.of("id", "historic", "document_id", "doc", "parse_revision", 1));
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        var result = mvc.perform(post("/episteme/object-backlinks").contentType(MediaType.APPLICATION_JSON)
            .content("{\"space_id\":\"space\",\"class_name\":\"Pump\",\"object_id\":\"P-204\"}"))
            .andExpect(status().isOk()).andReturn();
        var body = JSONObject.parseObject(result.getResponse().getContentAsString());
        assertTrue(body.getBooleanValue("canReview"));
        assertFalse(body.getBooleanValue("canAddAlias"));
        assertEquals("P-204", body.getJSONObject("object").getString("objectId"));
        mvc.perform(post("/episteme/document-links").contentType(MediaType.APPLICATION_JSON)
            .content("{\"document_id\":\"doc\",\"version_id\":\"historic\"}"))
            .andExpect(status().isOk());
        verify(reads).one(access, "version", "historic");
        verify(reads, never()).one(access, "version", "latest");
        mvc.perform(post("/episteme/document-graph").contentType(MediaType.APPLICATION_JSON)
            .content("{\"space_id\":\"space\"}"))
            .andExpect(status().isOk());
        verify(reads, atLeastOnce()).one(access, "space", "space");
    }

}
