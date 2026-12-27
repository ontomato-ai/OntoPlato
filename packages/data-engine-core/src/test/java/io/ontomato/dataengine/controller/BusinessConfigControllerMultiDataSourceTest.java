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

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.test.util.ReflectionTestUtils;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dataAdapter.ConnectionSecretCodec;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.FakeDataAdapterProvider;
import io.ontomato.dataengine.dataAdapter.MultiDataSourceAdapterProvider;
import io.ontomato.dataengine.dataAdapter.SecretCipher;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.PraxisLedgerConnectionService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.util.SpringBeanUtil;

/** Saving a multi-source definition: checked on its own and against the domain's ontomap before anything is saved. */
class BusinessConfigControllerMultiDataSourceTest {

	private final BusinessConfigService businessConfigService = mock(BusinessConfigService.class);
	private final AdminService adminService = mock(AdminService.class);
	private final BusinessConfig businessConfig = new BusinessConfig();
	private final BusinessConfigController controller = new BusinessConfigController();
	private final DataAdapterConnection singleSource = new DataAdapterConnection();

	@BeforeEach
	void setUp() throws Exception {
		User user = mock(User.class);
		when(user.getDomainId()).thenReturn("d1");
		SaTokenIdentityService identityService = mock(SaTokenIdentityService.class);
		when(identityService.getCurrentUser()).thenReturn(user);
		GenericApplicationContext context = new GenericApplicationContext();
		context.registerBean(SaTokenIdentityService.class, () -> identityService);
		context.refresh();
		new SpringBeanUtil().setApplicationContext(context);
		var management = mock(ManagementRequestAccess.class);
		when(management.require(org.mockito.ArgumentMatchers.anyString())).thenReturn(user);
		ReflectionTestUtils.setField(controller, "management", management);

		singleSource.put("url", "jdbc:postgresql://single/db");
		businessConfig.setDataAdapter("postgresql");
		businessConfig.getDataAdapterConnections().put("postgresql", singleSource);
		when(businessConfigService.get("d1")).thenReturn(businessConfig);

		var platformDb = new JdbcProps();
		platformDb.setUrl("jdbc:postgresql://platform/db");
		platformDb.setUsername("platform");
		platformDb.setPassword("secret");
		MultiDataSourceAdapterProvider multi = new MultiDataSourceAdapterProvider();
		DataAdapterRegistry registry = new DataAdapterRegistry(List.of(
				new FakeDataAdapterProvider("postgresql", "PostgreSQL", List.of("url", "user", "password")),
				new FakeDataAdapterProvider("duckdb", "DuckDB", List.of("url")),
				multi), new DataRagConfig(), platformDb);
		ReflectionTestUtils.setField(multi, "registry", registry);
		ReflectionTestUtils.setField(controller, "sandboxPermissions", mock(io.ontomato.dataengine.service.SandboxPermissionService.class));
		ReflectionTestUtils.setField(controller, "connectionSecretCodec",
				new ConnectionSecretCodec(registry, new SecretCipher("", SecretCipher.Mode.OFF)));
		ReflectionTestUtils.setField(controller, "businessConfigService", businessConfigService);
		ReflectionTestUtils.setField(controller, "dataAdapterRegistry", registry);
		ReflectionTestUtils.setField(controller, "adminService", adminService);
		when(adminService.getJSONRule("d1")).thenReturn(ontomap());
	}

	private static JSONObject ontomap() {
		return new JSONObject()
				.fluentPut("classDef", JSONArray.of(new JSONObject().fluentPut("className", "Person"),
						new JSONObject().fluentPut("className", "Invoice")))
				.fluentPut("relationship_rule", new JSONObject().fluentPut("person_invoice",
						new JSONObject().fluentPut("fromclass", "Person").fluentPut("toclass", "Invoice")));
	}

	private static JSONObject source(String id, String type, JSONObject connection) {
		return new JSONObject().fluentPut("id", id).fluentPut("label", id).fluentPut("adapterType", type)
				.fluentPut("readOnly", false).fluentPut("connection", connection);
	}

	private static JSONObject route(String className, String sourceId) {
		return new JSONObject().fluentPut("forOntoMap", className).fluentPut("sourceId", sourceId);
	}

	private static JSONObject definition(String invoiceSource) {
		return new JSONObject()
				.fluentPut("dataSources", JSONArray.of(
						source("crm", "postgresql", new JSONObject().fluentPut("url", "jdbc:postgresql://crm/db")
								.fluentPut("user", "u").fluentPut("password", "p").fluentPut("company", "ignored")),
						source("files", "duckdb", new JSONObject().fluentPut("url", "jdbc:duckdb:/data/f.duckdb")
								.fluentPut("user", "ignored"))))
				.fluentPut("classes", JSONArray.of(route("Person", "crm"), route("Invoice", invoiceSource)))
				.fluentPut("relationships", new JSONArray());
	}

	private static JSONObject sameTypeDefinition() {
		return new JSONObject()
				.fluentPut("dataSources", JSONArray.of(
						source("primary", "postgresql", JSONObject.of("url", "jdbc:postgresql://primary/db",
								"user", "u", "password", "primary-secret")),
						source("secondary", "postgresql", JSONObject.of("url", "jdbc:postgresql://secondary/db",
								"user", "u", "password", "secondary-secret"))))
				.fluentPut("classes", JSONArray.of(route("Person", "primary")))
				.fluentPut("relationships", new JSONArray());
	}

	@Test
	void savesAValidDefinitionAndSwitchesTheDomainToMulti() {
		JSONObject ret = controller.useMultiDataSource(definition("crm"));

		assertTrue(ret.getBooleanValue("success"), ret.toJSONString());
		verify(businessConfigService).set(businessConfig, "d1");
		assertEquals("multi", businessConfig.getDataAdapter());
		List<DataSourceEntry> sources = businessConfig.getMultiDataSource().getDataSources();
		assertEquals("jdbc:postgresql://crm/db", sources.get(0).getConnection().get("url"));
		assertNull(sources.get(0).getConnection().get("company"), "an undeclared connection field is not kept");
		assertNull(sources.get(1).getConnection().get("user"), "an undeclared connection field is not kept");
		assertEquals(Map.of("postgresql", singleSource), businessConfig.getDataAdapterConnections(),
				"the single-source connections are left untouched");
	}

	@Test
	void rejectsAnOntomapItCannotHonourWithLocatedProblemsAndSavesNothing() {
		JSONObject ret = controller.useMultiDataSource(definition("files"));

		assertFalse(ret.getBooleanValue("success"));
		List<JSONObject> problems = JSON.parseObject(ret.toJSONString()).getJSONObject("data")
				.getJSONArray("problems").toJavaList(JSONObject.class);
		JSONObject crossSource = problems.stream()
				.filter(problem -> "relationship_rule[person_invoice]".equals(problem.getString("path")))
				.findFirst().orElseThrow(() -> new AssertionError(ret.toJSONString()));
		assertTrue(crossSource.getString("detail").contains("crosses data sources"));
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void rejectsAnInvalidDefinitionBeforeLookingAtTheOntomap() {
		JSONObject body = definition("crm");
		body.getJSONArray("classes").add(route("Person", "nowhere"));

		JSONObject ret = controller.useMultiDataSource(body);

		assertFalse(ret.getBooleanValue("success"));
		List<JSONObject> problems = JSON.parseObject(ret.toJSONString()).getJSONObject("data")
				.getJSONArray("problems").toJavaList(JSONObject.class);
		assertTrue(problems.stream().anyMatch(problem -> "classes[Person]".equals(problem.getString("path"))
				&& problem.getString("detail").contains("unknown source")), ret.toJSONString());
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void rejectsInterfaceImplementationsSplitAcrossDataSources() {
		when(adminService.getJSONRule("d1")).thenReturn(interfaceOntomap());
		JSONObject body = definition("crm");
		body.put("classes", JSONArray.of(route("airport", "crm"), route("plant", "files")));

		JSONObject ret = controller.useMultiDataSource(body);
		JSONObject parsed = JSON.parseObject(ret.toJSONString());

		assertFalse(ret.getBooleanValue("success"));
		JSONObject problem = parsed.getJSONObject("data").getJSONArray("problems").toJavaList(JSONObject.class).stream()
				.filter(item -> "interfaceDefs[Facility]".equals(item.getString("path")))
				.findFirst().orElseThrow(() -> new AssertionError(ret.toJSONString()));
		assertTrue(problem.getString("detail").contains("span data sources"));
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void rejectsAnInterfaceWhoseSourceAdapterCannotReadInterfaces() {
		when(adminService.getJSONRule("d1")).thenReturn(interfaceOntomap());
		JSONObject body = definition("crm");
		body.put("classes", JSONArray.of(route("airport", "crm"), route("plant", "crm")));

		JSONObject ret = controller.useMultiDataSource(body);
		JSONObject parsed = JSON.parseObject(ret.toJSONString());

		assertFalse(ret.getBooleanValue("success"));
		JSONObject problem = parsed.getJSONObject("data").getJSONArray("problems").toJavaList(JSONObject.class).stream()
				.filter(item -> "interfaceDefs[Facility]".equals(item.getString("path")))
				.findFirst().orElseThrow(() -> new AssertionError(ret.toJSONString()));
		assertTrue(problem.getString("detail").contains("does not support Interface reads"));
		verify(businessConfigService, never()).set(any(), anyString());
	}

	private static JSONObject interfaceOntomap() {
		return JSON.parseObject("""
				{
				  "classDef": [
				    {"className": "airport", "attrs": [{"name": "name", "type": "varchar"}]},
				    {"className": "plant", "attrs": [{"name": "name", "type": "varchar"}]}
				  ],
				  "relationship_rule": {},
				  "interfaceDefs": [{
				    "name": "Facility",
				    "attrs": [{"name": "name", "type": "varchar"}]
				  }],
				  "interfaceImplementations": [
				    {"interface": "Facility", "className": "airport", "attributes": {"name": "name"}},
				    {"interface": "Facility", "className": "plant", "attributes": {"name": "name"}}
				  ]
				}
				""");
	}



    @Test
    void panelSourcePatchKeepsTheBuiltInSourceAndRejectsAnAttemptToReplaceIt() {
        var ledger = mock(PraxisLedgerConnectionService.class);
        when(ledger.connection("d1")).thenReturn(JSONObject.of("adapterType", "postgresql", "label", "Ledger",
                "connection", JSONObject.of("url", "jdbc:postgresql://fixture.example.com/ledger")));
        ReflectionTestUtils.setField(controller, "praxisLedgerConnectionService", ledger);
        var original = definition("crm");
        original.getJSONArray("dataSources").add(JSONObject.of("id", "ledger", "builtin", true));
        assertTrue(controller.useMultiDataSource(original).getBooleanValue("success"));

        var values = Map.<String, Object>of("dataSources", List.of(Map.of("label", "Updated", "adapter",
                Map.of("connection", Map.of("url", "ignored")))));
        var result = controller.saveDataAdapterPanel(new BusinessConfigController.DataAdapterPanelSave(
                values, List.of("/dataSources/0/label")));
        assertEquals("success", result.getString("kind"));
        var stored = businessConfig.getMultiDataSource();
        assertEquals("Updated", stored.source("crm").getLabel());
        assertEquals("jdbc:postgresql://crm/db", stored.source("crm").getConnection().get("url"));
        assertTrue(stored.source("ledger").isBuiltin());
        assertTrue(stored.source("ledger").isReadOnly());
        assertEquals("jdbc:postgresql://fixture.example.com/ledger", stored.source("ledger").getConnection().get("url"));

        var replace = Map.<String, Object>of("dataSources", List.of(Map.of("id", "ledger")));
        var refused = controller.saveDataAdapterPanel(new BusinessConfigController.DataAdapterPanelSave(
                replace, List.of("/dataSources/0/id")));
        assertEquals("refusal", refused.getString("kind"));
        assertEquals("/dataSources/0/id", refused.getJSONArray("errors").getJSONObject(0).getString("field"));
        assertEquals(stored, businessConfig.getMultiDataSource());
    }


    @Test
    void panelWholeSourceArrayMayDeleteAndReorderWithoutAcceptingBuiltinFlags() {
        var initial = definition("crm");
        initial.getJSONArray("dataSources").add(source("archive", "duckdb",
                JSONObject.of("url", "jdbc:duckdb:/fixture/archive.duckdb")));
        assertTrue(controller.useMultiDataSource(initial).getBooleanValue("success"));

        var values = Map.<String, Object>of("dataSources", List.of(
                Map.of("id", "archive", "adapterType", "duckdb", "builtin", true,
                        "connection", Map.of("url", "jdbc:duckdb:/fixture/archive.duckdb")),
                Map.of("id", "crm", "adapterType", "postgresql",
                        "connection", Map.of("url", "jdbc:postgresql://crm.example.com/db", "password", "******"))));
        var receipt = controller.saveDataAdapterPanel(new BusinessConfigController.DataAdapterPanelSave(
                values, List.of("/dataSources")));
        assertEquals("success", receipt.getString("kind"));
        var stored = businessConfig.getMultiDataSource();
        assertEquals(List.of("archive", "crm"), stored.getDataSources().stream().map(DataSourceEntry::getId).toList());
        assertFalse(stored.source("archive").isBuiltin());
        assertEquals("p", stored.source("crm").getConnection().get("password"));
        assertEquals(2, stored.getClasses().size());
    }

    @Test
    void panelPasswordEditOnOneSourcePreservesAnotherSourceOfTheSameType() {
        when(adminService.getJSONRule("d1")).thenReturn(new JSONObject()
                .fluentPut("classDef", JSONArray.of(new JSONObject().fluentPut("className", "Person")))
                .fluentPut("relationship_rule", new JSONObject()));
        assertTrue(controller.useMultiDataSource(sameTypeDefinition()).getBooleanValue("success"));

        // ObjectForm submits the whole top-level array when a nested row field changes. Saved
        // secrets are intentionally blank in the form, so untouched rows arrive with password "".
        var values = Map.<String, Object>of(
                "adapterMode", "multi",
                "dataSources", List.of(
                        Map.of("id", "primary", "label", "primary", "readOnly", false,
                                "adapter", Map.of("adapterType", "postgresql",
                                        "connection", Map.of("url", "jdbc:postgresql://primary/db", "user", "u",
                                                "password", "rotated-secret"))),
                        Map.of("id", "secondary", "label", "secondary", "readOnly", false,
                                "adapter", Map.of("adapterType", "postgresql",
                                        "connection", Map.of("url", "jdbc:postgresql://secondary/db", "user", "u",
                                                "password", "")))));
        var receipt = controller.saveDataAdapterPanel(new BusinessConfigController.DataAdapterPanelSave(
                values, List.of("/dataSources")));

        assertEquals("success", receipt.getString("kind"), receipt.toJSONString());
        var stored = businessConfig.getMultiDataSource();
        assertEquals("rotated-secret", stored.source("primary").getConnection().get("password"));
        assertEquals("secondary-secret", stored.source("secondary").getConnection().get("password"));
    }

    @Test
    void panelExplicitSecretFieldSubmissionCanStillClearOnlyThatSource() {
        when(adminService.getJSONRule("d1")).thenReturn(new JSONObject()
                .fluentPut("classDef", JSONArray.of(new JSONObject().fluentPut("className", "Person")))
                .fluentPut("relationship_rule", new JSONObject()));
        assertTrue(controller.useMultiDataSource(sameTypeDefinition()).getBooleanValue("success"));

        var receipt = controller.saveDataAdapterPanel(new BusinessConfigController.DataAdapterPanelSave(
                Map.of(
                        "adapterMode", "multi",
                        "dataSources", List.of(
                                Map.of("id", "primary", "label", "primary", "readOnly", false,
                                        "adapter", Map.of("adapterType", "postgresql",
                                                "connection", Map.of("url", "jdbc:postgresql://primary/db", "user", "u",
                                                        "password", ""))),
                                Map.of("id", "secondary", "label", "secondary", "readOnly", false,
                                        "adapter", Map.of("adapterType", "postgresql",
                                                "connection", Map.of("url", "jdbc:postgresql://secondary/db", "user", "u",
                                                        "password", ""))))),
                List.of("/dataSources/0/adapter/connection/password")));

        assertEquals("success", receipt.getString("kind"), receipt.toJSONString());
        var stored = businessConfig.getMultiDataSource();
        assertNull(stored.source("primary").getConnection().get("password"));
        assertEquals("secondary-secret", stored.source("secondary").getConnection().get("password"));
    }

    @Test
    void panelRelationshipPatchDoesNotReplaceConnectionsOrOtherRoutes() {
        var initial = definition("crm");
        assertTrue(controller.useMultiDataSource(initial).getBooleanValue("success"));
        when(adminService.getPrettyJSONRule("d1")).thenReturn(JSONObject.of(
                "classDefs", JSONArray.of(JSONObject.of("name", "Person"), JSONObject.of("name", "Invoice")),
                "relationshipDefs", JSONObject.of("person_invoice", JSONObject.of("fromClass", "Person", "toClass", "Invoice"))));
        var receipt = controller.saveDataAdapterRoutingPanel(new BusinessConfigController.DataAdapterPanelSave(
                Map.of("relationshipRoutes", List.of(Map.of("realEdge", "physical_person_invoice")),
                        "classRoutes", List.of(Map.of("className", "Invoice", "sourceId", "files")),
                        "dataSources", List.of()),
                List.of("/relationshipRoutes/0/realEdge")));
        assertEquals("success", receipt.getString("kind"));
        var stored = businessConfig.getMultiDataSource();
        assertEquals(2, stored.getDataSources().size());
        assertEquals("p", stored.source("crm").getConnection().get("password"));
        assertEquals(List.of("crm", "crm"), stored.getClasses().stream().map(route -> route.getSourceId()).toList());
        assertEquals("physical_person_invoice", stored.getRelationships().getFirst().getRealEdge());
    }

    @ParameterizedTest
    @ValueSource(booleans = { true, false })
    void panelRoutingMapsActualCrossSourceRejectionToTheRelationshipField(boolean hasRelationshipRow) {
        assertTrue(controller.useMultiDataSource(definition("crm")).getBooleanValue("success"));
        when(adminService.getPrettyJSONRule("d1")).thenReturn(JSONObject.of(
                "classDefs", JSONArray.of(JSONObject.of("name", "Person"), JSONObject.of("name", "Invoice")),
                "relationshipDefs", hasRelationshipRow
                        ? JSONObject.of("person_invoice", JSONObject.of("fromClass", "Person", "toClass", "Invoice"))
                        : new JSONObject()));

        var receipt = controller.saveDataAdapterRoutingPanel(new BusinessConfigController.DataAdapterPanelSave(
                Map.of("classRoutes", List.of(Map.of("className", "Person", "sourceId", "crm"),
                        Map.of("className", "Invoice", "sourceId", "files"))),
                List.of("/classRoutes/1/sourceId")));

        assertEquals("MULTI_DATA_SOURCE_REJECTED", receipt.getString("code"));
        assertEquals(hasRelationshipRow ? "/relationshipRoutes/0" : "/adapterMode",
                receipt.getJSONArray("errors").getJSONObject(0).getString("field"));
        assertEquals("relationship_rule[person_invoice]", receipt.getJSONObject("details").getJSONArray("problems")
                .getJSONObject(0).getString("path"));
    }

	@Test
	void theSingleSourceEndpointRefusesTheMultiType() {
		JSONObject ret = controller.useDataAdapter(new JSONObject().fluentPut("type", "multi"));

		assertFalse(ret.getBooleanValue("success"));
		assertTrue(ret.getString("message").contains("useMultiDataSource"), ret.getString("message"));
		assertEquals("postgresql", businessConfig.getDataAdapter());
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void useMultiDataSourceRejectsCallerSuppliedEpistemeAndManualRoutingOfEpistemeClasses() {
		var storage = new BusinessConfig.EpistemeStorage();
		storage.setSchema("episteme_d1");
		storage.setManagedClasses(List.of("proposed_fact"));
		businessConfig.setEpisteme(storage);

		JSONObject withEpistemeField = definition("crm");
		withEpistemeField.put("episteme", JSONObject.of("schema", "episteme_spoofed"));
		JSONObject fieldReject = controller.useMultiDataSource(withEpistemeField);
		assertFalse(fieldReject.getBooleanValue("success"));
		assertTrue(fieldReject.toJSONString().contains("episteme"), fieldReject.toJSONString());
		verify(businessConfigService, never()).set(any(), anyString());

		JSONObject routeBuiltin = definition("crm");
		routeBuiltin.getJSONArray("classes").add(route("episteme_document", "crm"));
		JSONObject builtinReject = controller.useMultiDataSource(routeBuiltin);
		assertFalse(builtinReject.getBooleanValue("success"));
		assertTrue(builtinReject.toJSONString().contains("episteme_document"), builtinReject.toJSONString());
		verify(businessConfigService, never()).set(any(), anyString());

		JSONObject routeManaged = definition("crm");
		routeManaged.getJSONArray("classes").add(route("proposed_fact", "crm"));
		JSONObject managedReject = controller.useMultiDataSource(routeManaged);
		assertFalse(managedReject.getBooleanValue("success"));
		assertTrue(managedReject.toJSONString().contains("proposed_fact"), managedReject.toJSONString());
		verify(businessConfigService, never()).set(any(), anyString());
	}

	@Test
	void useMultiDataSourceIgnoresEpistemeCrossBoundaryEdgesPreservesEpistemeAndHidesItFromReads() {
		var storage = new BusinessConfig.EpistemeStorage();
		storage.setSchema("episteme_d1");
		storage.setManagedClasses(List.of("proposed_fact"));
		businessConfig.setEpisteme(storage);

		JSONObject ruleWithEpisteme = new JSONObject()
				.fluentPut("classDef", JSONArray.of(
						new JSONObject().fluentPut("className", "Person"),
						new JSONObject().fluentPut("className", "Invoice"),
						new JSONObject().fluentPut("className", "episteme_mention"),
						new JSONObject().fluentPut("className", "proposed_fact")))
				.fluentPut("relationship_rule", new JSONObject()
						.fluentPut("person_invoice", new JSONObject().fluentPut("fromclass", "Person").fluentPut("toclass", "Invoice"))
						.fluentPut("episteme_business_ref_person",
								new JSONObject().fluentPut("fromclass", "episteme_mention").fluentPut("toclass", "Person")));
		when(adminService.getJSONRule("d1")).thenReturn(ruleWithEpisteme);

		JSONObject saved = controller.useMultiDataSource(definition("crm"));
		assertTrue(saved.getBooleanValue("success"), saved.toJSONString());
		assertEquals("episteme_d1", businessConfig.getEpisteme().getSchema());
		verify(businessConfigService).set(businessConfig, "d1");

		// getConfig hides the internal episteme block.
		JSONObject configRead = controller.getConfig();
		assertTrue(configRead.getBooleanValue("success"));
		assertFalse(configRead.getJSONObject("data").containsKey("episteme"), configRead.toJSONString());

		// routingForm ontology outline omits Episteme built-in/managed classes and cross-boundary edges.
		when(adminService.getPrettyJSONRule("d1")).thenReturn(JSONObject.of(
				"classDefs", JSONArray.of(
						JSONObject.of("name", "Person"),
						JSONObject.of("name", "Invoice"),
						JSONObject.of("name", "episteme_mention"),
						JSONObject.of("name", "proposed_fact")),
				"relationshipDefs", JSONObject.of(
						"person_invoice", JSONObject.of("fromClass", "Person", "toClass", "Invoice"),
						"episteme_business_ref_person", JSONObject.of("fromClass", "episteme_mention", "toClass", "Person"))));
		SubjectContext subject = mock(SubjectContext.class);
		when(subject.identity()).thenReturn(new VerifiedIdentity("d1", "u1", CredentialLimit.UNRESTRICTED));
		JSONObject routingFacts = JSONObject.from(
				controller.dataAdapterConfigPanelRoutingForm().handler().read(subject, Map.of("primaryKey", "domain")));
		JSONObject ontologyOutline = routingFacts.getJSONObject("ontology");
		List<String> classNames = ontologyOutline.getJSONArray("classDefs").toJavaList(JSONObject.class).stream()
				.map(item -> item.getString("name")).toList();
		assertEquals(List.of("Person", "Invoice"), classNames);
		assertEquals(java.util.Set.of("person_invoice"), ontologyOutline.getJSONObject("relationshipDefs").keySet());
	}
}
