package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.multisource.ClassRoute;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterProvider;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DslContractViolationException;
import io.ontomato.dataengine.dataAdapter.MultiDataSourceAdapter;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.mock.http.MockHttpInputMessage;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;

class DataServiceImplClassPageTest {
    private final DataServiceImpl service = new DataServiceImpl();
    private final DataAdapter adapter = mock(DataAdapter.class);
    private final UserDataPermission permission = new UserDataPermission();
    private final List<JSONObject> queries = new ArrayList<>();

    @BeforeEach
    void setUp() throws Exception {
        var admin = mock(AdminService.class);
        when(admin.getJSONRule("domain")).thenReturn(JSONObject.parseObject("""
                {"classDef":[{"className":"Device","attrs":[
                    {"name":"id","type":"varchar","primaryKey":true},
                    {"name":"title","type":"varchar","bizzkey":true},
                    {"name":"size","type":"int"},
                    {"name":"secret","type":"varchar"},
                    {"name":"disabled","type":"varchar","enable":false}
                ]}],"relationship_rule":{}}
                """));
        var configs = mock(BusinessConfigService.class);
        when(configs.get("domain")).thenReturn(new BusinessConfig());
        var registry = mock(DataAdapterRegistry.class);
        when(registry.create(any(), any())).thenReturn(adapter);
        ReflectionTestUtils.setField(service, "adminService", admin);
        ReflectionTestUtils.setField(service, "businessConfigService", configs);
        ReflectionTestUtils.setField(service, "dataAdapterRegistry", registry);

        var fields = new FieldPermission("Device");
        fields.getVisibleFields().addAll(List.of("id", "title", "size", "disabled"));
        fields.getGroupableColumns().add("secret");
        permission.addFieldPermission(fields);
        permission.getFullRowPermissions().add("Device");

        when(adapter.executeDsl(anyString(), any(), any(), any(), any())).thenCallRealMethod();
        when(adapter.executeDsl(anyString(), anyString(), any(), anyList())).thenAnswer(call -> {
            var step = JSONArray.parseArray(call.getArgument(0)).getJSONObject(0)
                    .getJSONObject("answer").getJSONArray("steps").getJSONObject(0);
            queries.add(step);
            var output = step.getJSONObject("output");
            var answer = output.containsKey("limit")
                    ? JSONArray.of(JSONObject.of("id", "d2", "title", "Pump", "size", 4, "secret", "masked"))
                    : JSONArray.of(JSONObject.of("count_id", 3));
            return JSONArray.of(JSONObject.of("answer", answer)).toJSONString();
        });
    }

    @Test
    void allOperatorsAndSearchReachBothQueriesWhileSortAndPageApplyOnlyToRows() throws Exception {
        // Jackson binds nested request structures as List and Map.
        var body = new MockHttpInputMessage("""
                {"classname":"Device","pagenum":2,"pagecount":1,"search":"pump",
                 "filters":[{"field":"size","operator":"eq","value":4},
                   {"field":"size","operator":"ne","value":1},{"field":"title","operator":"contains","value":"%_!"},
                   {"field":"size","operator":"gt","value":2},{"field":"size","operator":"lt","value":8},
                   {"field":"size","operator":"gte","value":"4"},{"field":"size","operator":"lte","value":5},
                   {"field":"title","operator":"null"},{"field":"title","operator":"notnull"}],
                 "sort":{"field":"title","order":"desc"}}
                """.getBytes(StandardCharsets.UTF_8));
        var request = (JSONObject) new MappingJackson2HttpMessageConverter().read(JSONObject.class, body);
        var response = service.getWholeClassDataByPage(request, "en", permission, "domain");

        var conditions = conditions(queries.getFirst());
        assertEquals(conditions, conditions(queries.getLast()));
        assertFalse(conditions.containsKey("text"));
        var topAnd = conditions.getJSONObject("properties").getJSONArray("and");
        assertEquals(2, topAnd.size());
        var filters = topAnd.getJSONObject(0).getJSONArray("and");
        assertEquals(List.of("=", "!=", "like", ">", "<", ">=", "<=", "is", "is not"),
                filters.stream().map(JSONObject::from).map(filter -> filter.getString("operator")).toList());
        assertEquals("%!%!_!!%", filters.getJSONObject(2).getString("value"));
        assertEquals("!", filters.getJSONObject(2).getString("escape"));
        assertInstanceOf(Number.class, filters.getJSONObject(5).get("value"));
        assertNull(filters.getJSONObject(7).get("value"));
        assertNull(filters.getJSONObject(8).get("value"));
        var textOr = topAnd.getJSONObject(1).getJSONArray("or");
        assertEquals(List.of("id", "title"),
                textOr.stream().map(JSONObject::from).map(clause -> clause.getString("field")).toList());
        assertTrue(textOr.stream().map(JSONObject::from)
                .allMatch(clause -> "like".equals(clause.getString("operator")) && "%pump%".equals(clause.getString("value"))));

        var output = queries.getFirst().getJSONObject("output");
        var sort = output.getJSONObject("sort").getJSONArray("fields");
        assertEquals("title", sort.getJSONObject(0).getString("field"));
        assertEquals("desc", sort.getJSONObject(0).getString("order"));
        assertEquals(1, output.getJSONObject("limit").getIntValue("offset"));
        assertFalse(queries.getLast().getJSONObject("output").containsKey("limit"));
        assertEquals(3, response.getIntValue("total_count"));
        assertEquals(1, response.getJSONArray("data").size());
        assertEquals(List.of("id", "title", "size"), response.getList("readable_fields", String.class));
    }

    @Test
    void rejectsNonReadableDisabledAndMissingFieldsBeforeReadingRows() {
        for (String field : List.of("secret", "disabled", "missing")) {
            int status = field.equals("secret") ? 403 : 400;
            var filter = JSONObject.of("classname", "Device", "pagenum", 1, "pagecount", 20,
                    "filters", List.of(JSONObject.of("field", field, "operator", "eq", "value", "x")));
            assertEquals(status, assertThrows(ResponseStatusException.class,
                    () -> service.getWholeClassDataByPage(filter, "en", permission, "domain")).getStatusCode().value());
            var sort = JSONObject.of("classname", "Device", "pagenum", 1, "pagecount", 20,
                    "sort", JSONObject.of("field", field, "order", "asc"));
            assertEquals(status, assertThrows(ResponseStatusException.class,
                    () -> service.getWholeClassDataByPage(sort, "en", permission, "domain")).getStatusCode().value());
        }
        verifyNoInteractions(adapter);
    }

    @Test
    void searchPassesResolvedDetailTextFieldsWhenAdapterHandlesText() throws Exception {
        when(adapter.handlesTextCondition()).thenReturn(true);
        var request = JSONObject.of("classname", "Device", "pagenum", 1, "pagecount", 10, "search", "pump");

        service.getWholeClassDataByPage(request, "en", permission, "domain");

        var conditions = conditions(queries.getFirst());
        assertEquals(conditions, conditions(queries.getLast()));
        assertEquals("pump", conditions.getJSONObject("text").getString("query"));
        assertEquals(List.of("id", "title"), conditions.getJSONObject("text").getList("fields", String.class));
    }

    @Test
    void searchOnClassWithNoAuthorizedTextFieldsReturns422InsteadOf500() {
        var intOnlyPermission = new UserDataPermission();
        var fields = new FieldPermission("Device");
        fields.getVisibleFields().add("size");
        fields.getGroupableColumns().add("secret");
        intOnlyPermission.addFieldPermission(fields);
        intOnlyPermission.getFullRowPermissions().add("Device");

        var request = JSONObject.of("classname", "Device", "pagenum", 1, "pagecount", 10, "search", "pump");
        var refusal = assertThrows(ResponseStatusException.class,
                () -> service.getWholeClassDataByPage(request, "en", intOnlyPermission, "domain"));
        assertEquals(422, refusal.getStatusCode().value());
        assertTrue(refusal.getReason().contains("varchar or text attribute"), refusal.getReason());
        verifyNoInteractions(adapter);
    }

    @Test
    void adapterContractViolationSurfacesAs422RefusalInsteadOf500() throws Exception {
        doThrow(new DslContractViolationException(
                DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
                "conditions.properties",
                "M3 cannot match a literal % in a like pattern"))
                .when(adapter).executeDsl(anyString(), anyString(), any(), anyList());

        var request = JSONObject.of("classname", "Device", "pagenum", 1, "pagecount", 10, "search", "pump");
        var refusal = assertThrows(ResponseStatusException.class,
                () -> service.getWholeClassDataByPage(request, "en", permission, "domain"));
        assertEquals(422, refusal.getStatusCode().value());
        assertTrue(refusal.getReason().contains("M3 cannot match a literal %"), refusal.getReason());
    }

    @Test
    void classWithoutDeclaredPrimaryKeyReadsWithImplicitIdAcrossSingleAndMultiSourceAdapters() throws Exception {
        var rule = JSONObject.parseObject("""
                {"classDef":[
                    {"className":"org","showName":"Organization","attrs":[
                        {"name":"name","type":"varchar","bizzkey":true,"enable":true},
                        {"name":"code","type":"varchar","enable":true}
                    ]}
                ],"relationship_rule":{}}
                """);
        var admin = mock(AdminService.class);
        when(admin.getJSONRule("domain")).thenReturn(rule);

        var multiConfig = new BusinessConfig();
        multiConfig.setDataAdapter("multi");
        var source = new DataSourceEntry();
        source.setId("m3_primary");
        source.setAdapterType("m3");
        source.setConnection(new DataAdapterConnection());
        var route = new ClassRoute();
        route.setForOntoMap("org");
        route.setSourceId("m3_primary");
        var multiDef = new MultiDataSourceDefinition();
        multiDef.setDataSources(List.of(source));
        multiDef.setClasses(List.of(route));
        multiConfig.setMultiDataSource(multiDef);

        var delegate = mock(DataAdapter.class);
        when(delegate.executeDsl(anyString(), any(), any(), any(), any())).thenCallRealMethod();
        when(delegate.executeDsl(anyString(), anyString(), any(), anyList())).thenAnswer(call -> {
            var step = JSONArray.parseArray(call.getArgument(0)).getJSONObject(0)
                    .getJSONObject("answer").getJSONArray("steps").getJSONObject(0);
            queries.add(step);
            var output = step.getJSONObject("output");
            var answer = output.containsKey("limit")
                    ? JSONArray.of(JSONObject.of("name", "Engineering", "code", "ENG", "id", "org-1"))
                    : JSONArray.of(JSONObject.of("count_id", 1));
            return JSONArray.of(JSONObject.of("answer", answer)).toJSONString();
        });

        var provider = mock(DataAdapterProvider.class);
        when(provider.type()).thenReturn("m3");
        when(provider.create(any(DataAdapterConnection.class), any(), any())).thenReturn(delegate);
        var configs = mock(BusinessConfigService.class);
        when(configs.get("domain")).thenReturn(multiConfig);
        var registry = mock(DataAdapterRegistry.class);
        when(registry.isInstalled("m3")).thenReturn(true);
        when(registry.provider("m3")).thenReturn(provider);
        var multiAdapter = new MultiDataSourceAdapter(registry, multiConfig, null, rule);
        when(registry.create(multiConfig, rule)).thenReturn(multiAdapter);

        var localService = new DataServiceImpl();
        ReflectionTestUtils.setField(localService, "adminService", admin);
        ReflectionTestUtils.setField(localService, "businessConfigService", configs);
        ReflectionTestUtils.setField(localService, "dataAdapterRegistry", registry);

        var fullAdmin = new UserDataPermission();
        fullAdmin.setFullData(true);
        var response = localService.getWholeClassDataByPage(
                JSONObject.of("classname", "org", "pagenum", 1, "pagecount", 20,
                        "filters", List.of(JSONObject.of("field", "id", "operator", "eq", "value", "org-1")),
                        "sort", JSONObject.of("field", "id", "order", "desc")),
                "en", fullAdmin, "domain");

        assertTrue(response.getBooleanValue("success"));
        assertEquals(1, response.getIntValue("total_count"));
        assertEquals(List.of("name", "code", "id"), response.getList("readable_fields", String.class));
        assertEquals("org-1", response.getJSONArray("data").getJSONObject(0).getString("id"));
        assertEquals("Engineering", response.getJSONArray("data").getJSONObject(0).getString("name"));

        // Non-admin without permission on implicit id does not receive id in readable_fields.
        var limited = new UserDataPermission();
        var fields = new FieldPermission("org");
        fields.getVisibleFields().add("name");
        limited.addFieldPermission(fields);
        limited.getFullRowPermissions().add("org");
        var limitedResponse = localService.getWholeClassDataByPage(
                JSONObject.of("classname", "org", "pagenum", 1, "pagecount", 20), "en", limited, "domain");
        assertEquals(List.of("name"), limitedResponse.getList("readable_fields", String.class));
        assertEquals("****", limitedResponse.getJSONArray("data").getJSONObject(0).getString("id"));
    }

    @Test
    void duplicateAttributeInStoredModelReportsClassAndAttributeAs422BeforeQueryingAdapter() throws Exception {
        var admin = mock(AdminService.class);
        when(admin.getJSONRule("domain")).thenReturn(JSONObject.parseObject("""
                {"classDef":[{"className":"person","showName":"教职工","attrs":[
                    {"name":"sex","type":"varchar","enable":true},
                    {"name":"sex","type":"varchar","enable":true}
                ]}],"relationship_rule":{}}
                """));
        ReflectionTestUtils.setField(service, "adminService", admin);

        var fullAdmin = new UserDataPermission();
        fullAdmin.setFullData(true);
        var packs = LangServiceImplTest.langService(Path.of("conf-defaults"));
        ReflectionTestUtils.setField(service, "langService", (LangService) packs::apply);
        var request = JSONObject.of("classname", "person", "pagenum", 1, "pagecount", 20);
        var english = assertThrows(ResponseStatusException.class,
                () -> service.getWholeClassDataByPage(request, "en", fullAdmin, "domain"));
        var chinese = assertThrows(ResponseStatusException.class,
                () -> service.getWholeClassDataByPage(request, "zh-CN", fullAdmin, "domain"));
        assertEquals(422, english.getStatusCode().value());
        assertEquals(422, chinese.getStatusCode().value());
        assertEquals("Class “教职工” (person) contains duplicate attribute “sex”.", english.getReason());
        assertEquals("类“教职工”（person）的属性“sex”重名。", chinese.getReason());
        verifyNoInteractions(adapter);
    }

    @Test
    void explicitlyDisabledIdWithoutPrimaryKeyIsNotBypassedAndReportsClassAndAttributeAs422() {
        var admin = mock(AdminService.class);
        when(admin.getJSONRule("domain")).thenReturn(JSONObject.parseObject("""
                {"classDef":[{"className":"legacy_org","attrs":[
                    {"name":"id","type":"varchar","enable":false},
                    {"name":"name","type":"varchar","enable":true}
                ]}],"relationship_rule":{}}
                """));
        ReflectionTestUtils.setField(service, "adminService", admin);

        var fullAdmin = new UserDataPermission();
        fullAdmin.setFullData(true);
        var refusal = assertThrows(ResponseStatusException.class, () -> service.getWholeClassDataByPage(
                JSONObject.of("classname", "legacy_org", "pagenum", 1, "pagecount", 20), "en", fullAdmin, "domain"));
        assertEquals(422, refusal.getStatusCode().value());
        assertTrue(refusal.getReason().contains("legacy_org"), refusal.getReason());
        assertTrue(refusal.getReason().contains("id"), refusal.getReason());
        verifyNoInteractions(adapter);
    }

    private static JSONObject conditions(JSONObject step) {
        return step.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
                .getJSONArray("objects").getJSONObject(0).getJSONObject("conditions");
    }
}
