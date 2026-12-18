package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.sql.SQLException;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dataAdapter.ConnectionSecretCodec;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnectionField;
import io.ontomato.dataengine.dataAdapter.DataAdapterProvider;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.SecretCipher;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.util.SpringBeanUtil;

class BusinessConfigControllerTestDataAdapterTest {

	private final BusinessConfigService businessConfigService = mock(BusinessConfigService.class);
	private final AdminService adminService = mock(AdminService.class);
	private final BusinessConfig businessConfig = new BusinessConfig();
	private final BusinessConfigController controller = new BusinessConfigController();
	private final io.ontomato.dataengine.service.SandboxPermissionService permissions =
			mock(io.ontomato.dataengine.service.SandboxPermissionService.class);
	private final ManagementRequestAccess management = mock(ManagementRequestAccess.class);
	private final StubProvider duckdb = new StubProvider("duckdb", List.of("url"));
	private final StubProvider postgresql = new StubProvider("postgresql", List.of("url", "user", "password"));
	private final StubProvider m3 = new StubProvider("m3", List.of("url", "company", "user", "password"));
    private final StubProvider requiredSecret = new StubProvider("required-secret", List.of("password")) {
        @Override
        public List<DataAdapterConnectionField> connectionFieldDefinitions() {
            return List.of(new DataAdapterConnectionField("password", "Password", true, true, null, false));
        }
    };


	@BeforeEach
	void setUp() {
		User user = mock(User.class);
		when(user.getDomainId()).thenReturn("d1");
		SaTokenIdentityService identityService = mock(SaTokenIdentityService.class);
		when(identityService.getCurrentUser()).thenReturn(user);
		GenericApplicationContext context = new GenericApplicationContext();
		context.registerBean(SaTokenIdentityService.class, () -> identityService);
		context.refresh();
		new SpringBeanUtil().setApplicationContext(context);
		when(management.require(org.mockito.ArgumentMatchers.anyString())).thenReturn(user);
		ReflectionTestUtils.setField(controller, "management", management);

		businessConfig.setDataAdapter("postgresql");
		businessConfig.getDataAdapterConnections().clear();
		when(businessConfigService.get("d1")).thenReturn(businessConfig);
		when(adminService.getJSONRule("d1")).thenReturn(JSONObject.of(
				"classDef", List.of(), "relationship_rule", Map.of()));
		DataAdapterRegistry registry = new DataAdapterRegistry(List.of(duckdb, postgresql, m3, requiredSecret), new DataRagConfig(), new io.ontomato.dataengine.core.db.jdbc.JdbcProps());
		ReflectionTestUtils.setField(controller, "sandboxPermissions", permissions);
		ReflectionTestUtils.setField(controller, "businessConfigService", businessConfigService);
		ReflectionTestUtils.setField(controller, "dataAdapterRegistry", registry);
		ReflectionTestUtils.setField(controller, "adminService", adminService);
		ReflectionTestUtils.setField(controller, "connectionSecretCodec", new ConnectionSecretCodec(registry, mock(SecretCipher.class)));
	}

	@AfterEach
	void resetLocale() {
		LocaleContextHolder.resetLocaleContext();
	}

	@Test
	void getConfigReadsThePriorCapabilityAndOnlyExplicitCheckRunsTheProbe() {
		var unchecked = JSONObject.of("status", "unchecked");
		var passed = JSONObject.of("status", "passed");
		when(permissions.read("d1", businessConfig)).thenReturn(unchecked);
		when(permissions.check("d1")).thenReturn(passed);
		assertEquals(unchecked, controller.getConfig().getJSONObject("data").getJSONObject("sandboxCapability"));
		verify(permissions, never()).check("d1");

		assertEquals(passed, controller.checkSandboxPermission().getJSONObject("data").getJSONObject("sandboxCapability"));
		verify(permissions).check("d1");
	}

	@Test
	void successTakesOnlyTheDeclaredFieldsAndLeavesTheSavedConfigAlone() throws Exception {
		JSONObject data = JSON.parseObject("{\"elapsedMs\":12,\"tables\":[]}");
		when(duckdb.adapter.testConnection()).thenReturn(data);

		JSONObject ret = controller.testDataAdapter(JSON.parseObject(
				"{\"type\":\"duckdb\",\"url\":\"jdbc:duckdb:/data/a.db\",\"user\":\"u\",\"password\":\"p\"}"));

		assertTrue(ret.getBooleanValue("success"), ret.toJSONString());
		assertEquals(data, ret.getJSONObject("data"));
		assertEquals("jdbc:duckdb:/data/a.db", duckdb.lastConnection.get("url"));
		assertNull(duckdb.lastConnection.get("user"));
		assertNull(duckdb.lastConnection.get("password"));
		assertEquals("postgresql", businessConfig.getDataAdapter());
		assertTrue(businessConfig.getDataAdapterConnections().isEmpty());
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void uninstalledTypesFailWithoutCreatingAnAdapter() {
		JSONObject ret = controller.testDataAdapter(JSON.parseObject("{\"type\":\"oracle\",\"url\":\"jdbc:oracle\"}"));

		assertFalse(ret.getBooleanValue("success"));
		assertTrue(ret.getString("message").contains("oracle"), ret.getString("message"));
		assertTrue(ret.getString("message").contains("not installed"), ret.getString("message"));
		assertTrue(ret.getString("message").contains("plugin API version"), ret.getString("message"));
		assertFalse(duckdb.created);
		assertFalse(postgresql.created);
	}

	@Test
	void anM3TestReceivesItsFourCandidateFields() throws Exception {
		JSONObject data = JSON.parseObject("{\"elapsedMs\":3,\"tables\":[]}");
		when(m3.adapter.testConnection()).thenReturn(data);

		JSONObject ret = controller.testDataAdapter(JSON.parseObject(
				"{\"type\":\"m3\",\"url\":\"m3.test:8080\",\"company\":\"acme\",\"user\":\"admin\",\"password\":\"pw\"}"));

		// Design 5: M3 is tested through the same endpoint with the values on the page.
		assertTrue(ret.getBooleanValue("success"), ret.toJSONString());
		assertEquals("m3.test:8080", m3.lastConnection.get("url"));
		assertEquals("acme", m3.lastConnection.get("company"));
		assertEquals("admin", m3.lastConnection.get("user"));
		assertEquals("pw", m3.lastConnection.get("password"));
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void driverFailuresSurfaceTheDriverMessage() throws Exception {
		when(postgresql.adapter.testConnection())
				.thenThrow(new SQLException("Connection refused", "08001", 101));

		JSONObject ret = controller.testDataAdapter(JSON.parseObject(
				"{\"type\":\"postgresql\",\"url\":\"jdbc:postgresql://gone:5432/db\",\"user\":\"u\",\"password\":\"p\"}"));

		assertFalse(ret.getBooleanValue("success"));
		assertTrue(ret.getString("message").contains("Connection refused"), ret.getString("message"));
		assertTrue(ret.getString("message").contains("08001"), ret.getString("message"));
		assertTrue(ret.getString("message").contains("101"), ret.getString("message"));
		assertEquals("u", postgresql.lastConnection.get("user"));
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void aSearchReportKeepsItsNullableFieldsOnTheWire() throws Exception {
		// The shared schema types databaseVersion and clusterName as string|null, so the keys must
		// survive JSON serialization even when the cluster reports neither.
		JSONObject data = new JSONObject();
		data.put("kind", "search");
		data.put("elapsedMs", 5);
		data.put("databaseProduct", "OpenSearch");
		data.put("databaseVersion", null);
		data.put("clusterName", null);
		data.put("indices", new JSONArray());
		when(postgresql.adapter.testConnection()).thenReturn(data);

		MockMvc mvc = MockMvcBuilders.standaloneSetup(controller).build();
		String body = mvc.perform(post("/businessConfig/testDataAdapter")
						.contentType(MediaType.APPLICATION_JSON)
						.content("{\"type\":\"postgresql\",\"url\":\"http://host:9200\"}"))
				.andExpect(status().isOk())
				.andReturn().getResponse().getContentAsString();

		assertTrue(body.contains("\"databaseVersion\":null"), body);
		assertTrue(body.contains("\"clusterName\":null"), body);
		assertTrue(body.contains("\"indices\":[]"), body);
	}


    @Test
    void panelSaveUsesSubmittedFieldsAndKeepsTheRestOfTheConnection() throws Exception {
        var previous = new DataAdapterConnection();
        previous.put("url", "jdbc:postgresql://old.example.com/sample");
        previous.put("user", "fixture-user");
        previous.put("password", "fixture-secret");
        businessConfig.getDataAdapterConnections().put("postgresql", previous);

        String body = MockMvcBuilders.standaloneSetup(controller).build()
                .perform(post("/businessConfig/panel/saveDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"values":{"adapterMode":"duckdb","connection":{"url":"jdbc:postgresql://new.example.com/sample",
                                  "user":"unsubmitted","password":"unsubmitted"}},"submittedFields":["/connection/url"]}
                                """))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();

        assertEquals("success", JSON.parseObject(body).getString("kind"), body);
        assertEquals("postgresql", businessConfig.getDataAdapter());
        var saved = businessConfig.getDataAdapterConnections().get("postgresql");
        assertEquals("jdbc:postgresql://new.example.com/sample", saved.get("url"));
        assertEquals("fixture-user", saved.get("user"));
        assertEquals("fixture-secret", saved.get("password"));
    }


    @Test
    void panelSaveDistinguishesExplicitSecretClearFromEmptySubmissionAndTheLegacyForm() throws Exception {
        var previous = new DataAdapterConnection();
        previous.put("url", "jdbc:postgresql://old.example.com/sample");
        previous.put("password", "fixture-secret");
        businessConfig.getDataAdapterConnections().put("postgresql", previous);

        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller).build();
        String empty = mvc.perform(post("/businessConfig/panel/saveDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"values":{"connection":{"password":""}},"submittedFields":[]}
                                """))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertEquals("success", JSON.parseObject(empty).getString("kind"));
        assertEquals("fixture-secret", businessConfig.getDataAdapterConnections().get("postgresql").get("password"));

        String legacy = mvc.perform(post("/businessConfig/panel/saveDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"values":{"adapterMode":"postgresql","connection":{"password":""}}}
                                """))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertEquals("success", JSON.parseObject(legacy).getString("kind"));
        assertEquals("fixture-secret", businessConfig.getDataAdapterConnections().get("postgresql").get("password"));
        assertNull(businessConfig.getDataAdapterConnections().get("postgresql").get("url"));

        String cleared = mvc.perform(post("/businessConfig/panel/saveDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"values":{"connection":{"password":""}},"submittedFields":["/connection/password"]}
                                """))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertEquals("success", JSON.parseObject(cleared).getString("kind"));
        assertNull(businessConfig.getDataAdapterConnections().get("postgresql").get("password"));
    }


    @Test
    void panelSaveRefusesToClearARequiredSecret() {
        var saved = new DataAdapterConnection();
        saved.put("password", "fixture-secret");
        businessConfig.setDataAdapter("required-secret");
        businessConfig.getDataAdapterConnections().put("required-secret", saved);

        var receipt = controller.saveDataAdapterPanel(new BusinessConfigController.DataAdapterPanelSave(
                Map.of("connection", Map.of("password", "")), List.of("/connection/password")));
        assertEquals("refusal", receipt.getString("kind"));
        var field = receipt.getJSONArray("errors").getJSONObject(0);
        assertEquals("/connection/password", field.getString("field"));
        assertEquals("required", field.getString("code"));
        assertEquals("fixture-secret", businessConfig.getDataAdapterConnections().get("required-secret").get("password"));
        verify(businessConfigService, never()).set(any(), anyString());
    }

    @Test
    void panelTrialUsesTheRequestedDraftSourceAndReturnsSearchSectionsWithoutSaving() throws Exception {
        when(m3.adapter.testConnection()).thenReturn(JSON.parseObject("""
                {"kind":"search","elapsedMs":5,"databaseProduct":"Fixture Search","databaseVersion":null,
                  "clusterName":null,"indices":["sample-index"]}
                """));

        String body = MockMvcBuilders.standaloneSetup(controller).build()
                .perform(post("/businessConfig/panel/testDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"draft":{"adapterMode":"multi","dataSources":[{"id":"other","adapter":{"adapterType":"duckdb"}},
                                  {"id":"selected","adapter":{"adapterType":"m3","connection":{"url":"https://search.example.com"}}}]},
                                  "parameters":{"sourceId":"selected","unused":true}}
                                """))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();

        var parsed = JSON.parseObject(body);
        assertEquals("success", parsed.getString("kind"));
        var result = parsed.getJSONObject("data");
        assertEquals("sections", result.getString("kind"));
        var section = result.getJSONArray("sections").getJSONObject(1);
        assertEquals("objects", section.getString("id"));
        assertEquals("sample-index", section.getJSONArray("rows").getJSONObject(0).getString("name"));
        assertEquals("https://search.example.com", m3.lastConnection.get("url"));
        assertFalse(duckdb.created);
        verify(businessConfigService, never()).set(any(), anyString());
    }


    @Test
    void panelTrialReturnsOwnerStatusAndCodeForInvalidSourceAndMalformedReport() throws Exception {
        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller).build();
        String missing = mvc.perform(post("/businessConfig/panel/testDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"draft":{"adapterMode":"multi","dataSources":[]},"parameters":{}}
                                """))
                .andExpect(status().isUnprocessableEntity()).andReturn().getResponse().getContentAsString();
        var missingReceipt = JSON.parseObject(missing);
        assertEquals("refusal", missingReceipt.getString("kind"));
        assertEquals("DATA_SOURCE_REQUIRED", missingReceipt.getString("code"));
        assertFalse(postgresql.created);

        when(postgresql.adapter.testConnection()).thenReturn(JSONObject.of("kind", "catalog"));
        String invalid = mvc.perform(post("/businessConfig/panel/testDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"draft":{"adapterMode":"postgresql"},"parameters":{}}
                                """))
                .andExpect(status().isBadGateway()).andReturn().getResponse().getContentAsString();
        var invalidReceipt = JSON.parseObject(invalid);
        assertEquals("failure", invalidReceipt.getString("kind"));
        assertEquals("INVALID_TEST_REPORT", invalidReceipt.getString("code"));
        verify(businessConfigService, never()).set(any(), anyString());
    }

    @Test
    void readPermissionAloneDoesNotAuthorizeATrial() throws Exception {
        when(management.require("settings.connections.test"))
                .thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN, "Fixture test denied"));
        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller).build();
        mvc.perform(post("/businessConfig/panel/testDataAdapter")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"draft":{"adapterMode":"postgresql"},"parameters":{}}
                                """))
                .andExpect(status().isForbidden());

        verify(management).require("settings.connections.read");
        verify(management).require("settings.connections.test");
        assertFalse(postgresql.created);
    }

    @Test
    void panelSavesKeepTheSpringForbiddenResponseForAReader() throws Exception {
        when(management.require("settings.connections.change"))
                .thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN, "Fixture change denied"));
        businessConfig.setMultiDataSource(JSON.parseObject("""
                {"dataSources":[{"id":"sample","adapterType":"postgresql"}],"classes":[],"relationships":[]}
                """, MultiDataSourceDefinition.class));
        var adminService = mock(AdminService.class);
        when(adminService.getPrettyJSONRule("d1")).thenReturn(JSONObject.of(
                "classDefs", new JSONArray(), "relationshipDefs", new JSONObject()));
        ReflectionTestUtils.setField(controller, "adminService", adminService);

        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller).build();
        for (String endpoint : List.of("saveDataAdapter", "saveDataAdapterRouting")) {
            var response = mvc.perform(post("/businessConfig/panel/" + endpoint)
                            .contentType(MediaType.APPLICATION_JSON)
                            .content("""
                                    {"values":{"adapterMode":"postgresql","connection":{"url":"jdbc:postgresql://fixture.example.com/app"}}}
                                    """))
                    .andExpect(status().isForbidden()).andReturn().getResponse();
            assertEquals("", response.getContentAsString());
        }
        verify(businessConfigService, never()).set(any(), anyString());
    }

    @Test
    void panelSaveReceiptReturnsLocalizedMessageAndToneForSandboxStates() {
        var saveInput = new BusinessConfigController.DataAdapterPanelSave(
                Map.of("adapterMode", "postgresql", "connection", Map.of("url", "jdbc:postgresql://new.example.com/sample")),
                List.of("/connection/url"));

        LocaleContextHolder.setLocale(Locale.SIMPLIFIED_CHINESE);
        when(permissions.check(anyString(), any())).thenReturn(JSONObject.of("status", "passed", "supported", true,
                "canCreateAndDrop", true, "reason", "", "probeNote", "", "details", JSONObject.of()));
        var passed = controller.saveDataAdapterPanel(saveInput);
        assertEquals("success", passed.getString("kind"));
        assertNull(passed.getString("tone"));
        assertEquals("数据适配器配置已保存。", passed.getString("message"));

        when(permissions.check(anyString(), any())).thenReturn(JSONObject.of("status", "failed", "supported", true,
                "canCreateAndDrop", false, "reason", "CREATE denied", "probeNote", "", "details", JSONObject.of()));
        var failed = controller.saveDataAdapterPanel(saveInput);
        assertEquals("success", failed.getString("kind"));
        assertEquals("warning", failed.getString("tone"));
        assertEquals("配置已保存，但沙箱权限检查失败。获得建表和删表权限后才能试跑或发布动作。CREATE denied", failed.getString("message"));

        LocaleContextHolder.setLocale(Locale.ENGLISH);
        when(permissions.check(anyString(), any())).thenReturn(JSONObject.of("status", "unsupported", "supported", false,
                "canCreateAndDrop", false, "reason", "", "probeNote", "", "details", JSONObject.of()));
        var unsupported = controller.saveDataAdapterPanel(saveInput);
        assertEquals("success", unsupported.getString("kind"));
        assertEquals("info", unsupported.getString("tone"));
        assertEquals("Configuration saved. This data source is read-only and does not support write actions.",
                unsupported.getString("message"));
    }

	/** A provider that hands out one stubbed adapter and records what it was given. */
	static class StubProvider implements DataAdapterProvider {
		private final String type;
		private final List<String> fields;
		final DataAdapter adapter = mock(DataAdapter.class);
		DataAdapterConnection lastConnection;
		boolean created;

		StubProvider(String type, List<String> fields) {
			this.type = type;
			this.fields = fields;
		}

		@Override
		public String type() {
			return type;
		}

		@Override
		public String label() {
			return type;
		}

		@Override
		public boolean requiresJoinFields() {
			return !fields.isEmpty();
		}

		@Override
		public List<String> connectionFields() {
			return fields;
		}

		@Override
		public Map<String, String> connectionExamples() {
			return Map.of();
		}

		@Override
		public DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig, Map<String, Object> jsonRule) {
			created = true;
			lastConnection = connection;
			return adapter;
		}
	}
}
