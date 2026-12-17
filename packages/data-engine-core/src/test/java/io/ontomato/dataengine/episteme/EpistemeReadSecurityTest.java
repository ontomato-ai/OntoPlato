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
    @Test void numericObjectCodesDoNotMatchFinancialFigures() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.rule(access)).thenReturn(Map.of("classDef", List.of(JSONObject.of(
            "className", "Organization", "attrs", JSONArray.of(
                JSONObject.of("name", "id", "primaryKey", true), JSONObject.of("name", "code"), JSONObject.of("name", "name"))))));
        when(ontology.execute(any(), eq(access))).thenReturn(Map.of("data", List.of(Map.of("answer", List.of(
            JSONObject.of("id", "10", "code", "2020", "name", "Campus Security"),
            JSONObject.of("id", "BW0001", "code", "BW0001", "name", "Patrol Team"))))));
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertTrue(reads.candidates(access, "Revenue increased 10 percent in 2020.").isEmpty());
        var candidates = reads.candidates(access, "Campus Security assigned BW0001 to Patrol Team.");
        assertTrue(candidates.stream().anyMatch(row -> "Campus Security".equals(row.getString("text"))));
        assertTrue(candidates.stream().anyMatch(row -> "BW0001".equals(row.getString("text"))));
        assertTrue(candidates.stream().noneMatch(row -> "10".equals(row.getString("text"))));
    }

    @Test void statusWordsAndPartialIdentifiersDoNotCreateObjectCandidates() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.rule(access)).thenReturn(Map.of("classDef", List.of(JSONObject.of(
            "className", "Duty", "attrs", JSONArray.of(JSONObject.of("name", "id", "primaryKey", true), JSONObject.of("name", "name"))))));
        when(ontology.execute(any(), eq(access))).thenReturn(Map.of("data", List.of(Map.of("answer", List.of(
            JSONObject.of("id", "duty-1", "name", "在职"), JSONObject.of("id", "A-1", "name", "Patrol Team"))))));
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertTrue(reads.candidates(access, "在职人数由 A-10 小组复核").isEmpty());
        assertTrue(reads.candidates(access, "岗位编码 duty-1；由 Patrol Team 复核").stream()
            .anyMatch(row -> "duty-1".equals(row.getString("text"))));
    }

    @Test void policyRestrictedPassagesAreNotReportedAsMissingVectors() {
        var access = mock(QueryAccessService.Access.class);
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("reader", "domain"));
        var embedding = mock(EmbeddingService.class);
        when(embedding.selection("domain")).thenReturn(new io.ontomato.dataengine.service.ai.EmbeddingSelection("test-model", 3));
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject(anyString(), eq(Boolean.class), any())).thenReturn(true);
        when(jdbc.queryForObject(anyString(), eq(Long.class), any(), eq("test-model"))).thenReturn(1L);
        var reads = spy(new EpistemeReadService(null, embedding, jdbc, false, "public"));
        doReturn(new JSONObject()).when(reads).one(eq(access), eq("space"), eq("space"));
        doReturn(List.of(JSONObject.of("id", "p1", "document_id", "public-doc"), JSONObject.of("id", "p2", "document_id", "internal-doc")))
            .when(reads).filteredPassages(eq(access), any());
        doReturn(JSONArray.of(JSONObject.of("id", "public-doc", "current_version_id", "v1", "labels", "[\"public\"]"),
            JSONObject.of("id", "internal-doc", "current_version_id", "v2", "labels", "[\"internal\"]")))
            .when(reads).query(eq(access), eq("document"), any(), eq(10000));
        var result = reads.indexStatus(access, "space");
        assertEquals(1, result.get("eligible"));
        assertEquals(1, result.get("blockedByPolicy"));
        assertEquals(false, result.get("needsRebuild"));
        when(jdbc.queryForObject(anyString(), eq(Long.class), any(), eq("test-model"))).thenReturn(0L);
        assertEquals(true, reads.indexStatus(access, "space").get("needsRebuild"));
        verify(embedding, never()).embedWith(any(), anyString(), anyString());
    }

    @Test void highlyAmbiguousNamesRequireCuratedTermsButExplicitCodesStillMatch() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.rule(access)).thenReturn(Map.of("classDef", List.of(JSONObject.of(
            "className", "Role", "attrs", JSONArray.of(JSONObject.of("name", "id", "primaryKey", true), JSONObject.of("name", "name"))))));
        var rows = java.util.stream.IntStream.range(0, 20).mapToObj(index -> JSONObject.of("id", "role-" + index, "name", "代表")).toList();
        when(ontology.execute(any(), eq(access))).thenReturn(Map.of("data", List.of(Map.of("answer", rows))));
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertTrue(reads.candidates(access, "本单不代表项目立项").isEmpty());
        var candidates = reads.candidates(access, "明确引用 role-12");
        assertTrue(candidates.stream().anyMatch(candidate -> "role-12".equals(candidate.getString("target_id"))));
        assertTrue(candidates.stream().noneMatch(candidate -> "role-1".equals(candidate.getString("target_id"))));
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

    @Test void readableSpaceOptionsHonorInstallationAndPermissionAndExposeFailures() {
        var ontology = mock(OntologyQueryService.class);
        var authority = mock(EpistemeAuthority.class);
        var schema = mock(EpistemeSchema.class);
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        org.springframework.test.util.ReflectionTestUtils.setField(reads, "authority", authority);
        org.springframework.test.util.ReflectionTestUtils.setField(reads, "schema", schema);

        when(schema.isInstalled("domain-a")).thenReturn(false);
        assertTrue(reads.readableSpaceOptions("domain-a", "user-1").isEmpty());
        verifyNoInteractions(authority, ontology);

        when(schema.isInstalled("domain-a")).thenReturn(true);
        var access = mock(QueryAccessService.Access.class);
        when(authority.access(any())).thenReturn(access);
        when(ontology.rule(access)).thenReturn(Map.of("classDef", List.of(JSONObject.of("className", "Order"))));
        assertTrue(reads.readableSpaceOptions("domain-a", "user-1").isEmpty());
        verify(ontology, never()).execute(any(), any());

        when(ontology.rule(access)).thenReturn(Map.of("classDef", List.of(JSONObject.of("className", "episteme_space"))));
        when(ontology.execute(any(), eq(access))).thenReturn(Map.of("data", List.of(Map.of("answer", List.of(
            JSONObject.of("id", "space-1", "title", "Engineering"))))));
        var options = reads.readableSpaceOptions("domain-a", "user-1");
        assertEquals(1, options.size());
        assertEquals("space-1", options.getFirst().getString("value"));
        assertEquals("Engineering", options.getFirst().getString("label"));
        assertEquals(false, options.getFirst().getBoolean("disabled"));
        assertNull(options.getFirst().get("description"));
        assertNull(options.getFirst().get("disabledReason"));

        when(ontology.execute(any(), eq(access))).thenThrow(new IllegalStateException("Storage offline"));
        assertThrows(IllegalStateException.class, () -> reads.readableSpaceOptions("domain-a", "user-1"));
    }

    @Test void repeatedRecordSourcesUseBoundedQueriesAndRecheckRevocation() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        var user = mock(io.ontomato.dataengine.core.bean.User.class);
        when(access.user()).thenReturn(user);
        when(user.getId()).thenReturn("reader");
        var revoked = new java.util.concurrent.atomic.AtomicBoolean(false);
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        when(ontology.execute(any(), eq(access))).thenAnswer(invocation -> {
            calls.incrementAndGet();
            JSONObject input = invocation.getArgument(0);
            var object = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            String kind = object.getString("class");
            List<JSONObject> rows;
            if ("episteme_qa".equals(kind)) {
                rows = java.util.stream.IntStream.range(0, 100).mapToObj(index -> JSONObject.of(
                    "id", "record-" + index, "sources_json", JSONArray.of(
                        JSONObject.of("passage_id", "p1", "document_id", "d1"),
                        JSONObject.of("passage_id", "p2", "document_id", "d1")).toJSONString())).toList();
            } else if ("episteme_passage".equals(kind)) {
                rows = revoked.get() ? List.of(JSONObject.of("id", "p1"))
                    : List.of(JSONObject.of("id", "p1"), JSONObject.of("id", "p2"));
            } else rows = List.of(JSONObject.of("id", "d1"));
            return Map.of("data", List.of(Map.of("answer", rows)));
        });
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertEquals(100, reads.query(access, "qa", null, 1000).size());
        assertTrue(calls.get() <= 3, "Repeated evidence must not cause a query per record or citation");
        revoked.set(true);
        calls.set(0);
        assertTrue(reads.query(access, "qa", null, 1000).isEmpty());
        assertTrue(calls.get() <= 3);
    }

    @Test void sourceFailureAndFactOwnershipRemainFailClosed() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        var user = mock(io.ontomato.dataengine.core.bean.User.class);
        when(access.user()).thenReturn(user);
        when(user.getId()).thenReturn("reader");
        when(ontology.execute(any(), eq(access))).thenAnswer(invocation -> {
            JSONObject input = invocation.getArgument(0);
            var object = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            if ("episteme_passage".equals(object.getString("class")))
                throw new ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN);
            var rows = "episteme_qa".equals(object.getString("class")) ? List.of(
                JSONObject.of("id", "no-evidence", "sources_json", "[]"),
                JSONObject.of("id", "missing-id", "sources_json", "[{\"document_id\":\"d\"}]"),
                JSONObject.of("id", "other-owner", "created_by", "someone-else", "fact_sources_json", "[{}]", "sources_json", "[]"),
                JSONObject.of("id", "hidden", "sources_json", "[{\"passage_id\":\"p\",\"document_id\":\"d\"}]"))
                : List.of(JSONObject.of("id", "d"));
            return Map.of("data", List.of(Map.of("answer", rows)));
        });
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertEquals(List.of("no-evidence"), reads.query(access, "qa", null, 1000).stream()
            .map(value -> JSONObject.from(value).getString("id")).toList());
    }

    @Test void feedbackFollowsQuestionVisibilityAndPropagatesStorageFailures() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        var fail = new java.util.concurrent.atomic.AtomicBoolean(false);
        when(ontology.execute(any(), eq(access))).thenAnswer(invocation -> {
            JSONObject input = invocation.getArgument(0);
            var object = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            if ("episteme_feedback".equals(object.getString("class")))
                return Map.of("data", List.of(Map.of("answer", List.of(
                    JSONObject.of("id", "feedback", "qa_id", "hidden-question", "comment", "Hidden answer text")))));
            if (fail.get()) throw new ResponseStatusException(org.springframework.http.HttpStatus.BAD_GATEWAY);
            return Map.of("data", List.of(Map.of("answer", List.of())));
        });
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertTrue(reads.query(access, "feedback", null, 100).isEmpty());
        fail.set(true);
        assertThrows(ResponseStatusException.class, () -> reads.query(access, "feedback", null, 100));
    }


    @Test void largeSourceSetsRemainCompleteAndTruncationFailsExplicitly() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        var truncated = new java.util.concurrent.atomic.AtomicBoolean(false);
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        when(ontology.execute(any(), eq(access))).thenAnswer(invocation -> {
            calls.incrementAndGet();
            JSONObject input = invocation.getArgument(0);
            var object = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0);
            if ("episteme_article".equals(object.getString("class"))) {
                var rows = java.util.stream.IntStream.range(0, 501).mapToObj(index -> JSONObject.of(
                    "id", "record-" + index, "sources_json", JSONArray.of(JSONObject.of(
                        "passage_id", "p" + index, "document_id", "d" + index)).toJSONString())).toList();
                return Map.of("data", List.of(Map.of("answer", rows)));
            }
            var ids = object.getJSONObject("conditions").getJSONObject("properties").getList("value", String.class);
            var rows = ids.stream().map(id -> JSONObject.of("id", id)).toList();
            return Map.of("data", List.of(Map.of("answer", rows, "truncated", truncated.get())));
        });
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertEquals(501, reads.query(access, "article", null, 1000).size());
        assertTrue(calls.get() <= 7, "Large histories must avoid one authorization query per citation");
        truncated.set(true);
        var error = assertThrows(ResponseStatusException.class, () -> reads.query(access, "article", null, 1000));
        assertEquals(422, error.getStatusCode().value());
    }

}
