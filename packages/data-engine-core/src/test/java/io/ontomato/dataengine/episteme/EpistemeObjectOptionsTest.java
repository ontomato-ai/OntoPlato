package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.impl.AdminServiceImpl;
import io.ontomato.dataengine.util.DslUtil;
import io.ontomato.dataengine.service.QueryAccessService;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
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
    @Test void knowledgeInstallPreservesImplicitBusinessKeyAndUsesItForPickerAndRelations() {
        String domain = "domain";
        var legacy = JSONObject.of("className", "Staff", "showName", "教职工",
            "attrs", JSONArray.of(JSONObject.of("name", "name", "type", "varchar")));
        var stored = JSONObject.of("classDef", JSONArray.of(legacy), "classlist", List.of("Staff"));
        var dao = mock(JSONRuleDao.class);
        when(dao.query(domain)).thenReturn(stored);
        var admin = new AdminServiceImpl();
        ReflectionTestUtils.setField(admin, "jsonRuleDao", dao);
        var configs = mock(BusinessConfigService.class);
        when(configs.get(domain)).thenReturn(new BusinessConfig());
        new EpistemeSchema(mock(JdbcTemplate.class), admin, configs).install(domain);

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> saved = ArgumentCaptor.forClass(Map.class);
        verify(dao).save(saved.capture(), eq(domain));
        var rule = new JSONObject(saved.getValue());
        var staff = rule.getJSONArray("classDef").stream().map(JSONObject::from)
            .filter(definition -> "Staff".equals(definition.getString("className"))).findFirst().orElseThrow();
        assertEquals("id", DslUtil.getPrimaryKey(staff));
        assertEquals(List.of("name"), staff.getJSONArray("attrs").stream().map(JSONObject::from)
            .map(attribute -> attribute.getString("name")).toList());
        var relation = rule.getJSONObject("relationship_rule")
            .getJSONObject("episteme_business_" + EpistemeSchema.referenceField("Staff"));
        assertEquals("id", relation.getString("toField"));

        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        when(ontology.rule(access)).thenReturn(rule);
        var reads = new EpistemeReadService(ontology, null, null, false, "public");
        assertEquals("id", reads.objectTypes(access).getFirst().getString("primaryKey"));
    }

    @Test void missingObjectTableDoesNotHideOtherCoverageOrBecomeZero() {
        var ontology = mock(OntologyQueryService.class);
        var access = mock(QueryAccessService.Access.class);
        var reads = spy(new EpistemeReadService(ontology, null, null, false, "public"));
        doReturn(List.of()).when(reads).passages(access, "space", null, null);
        doReturn(List.of(JSONObject.of("name", "Asset", "label", "Assets", "primaryKey", "id"),
            JSONObject.of("name", "Missing", "label", "Missing", "primaryKey", "id"))).when(reads).objectTypes(access);
        when(ontology.execute(any(), eq(access))).thenAnswer(call -> {
            JSONObject input = call.getArgument(0);
            String type = input.getJSONObject("answer").getJSONArray("steps").getJSONObject(0).getJSONObject("graph")
                .getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0).getString("class");
            if ("Missing".equals(type)) throw new IllegalStateException(new java.sql.SQLException("Missing table", "42P01"));
            return Map.of("data", List.of(Map.of("answer", List.of(Map.of("total", 12)))));
        });
        var result = reads.objectCoverage(access, "space");
        assertEquals(12, result.getFirst().getIntValue("total"));
        assertEquals("CLASS_TABLE_NOT_FOUND", result.get(1).getString("reasonCode"));
        assertNull(result.get(1).get("total"));
    }

}
