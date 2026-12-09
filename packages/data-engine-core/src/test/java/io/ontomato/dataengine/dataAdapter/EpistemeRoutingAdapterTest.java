package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.ClassRoute;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/**
 * Verifies Episteme storage routing over single-source, empty, single-business-plus-builtin, and
 * multi-business-source domains.
 */
class EpistemeRoutingAdapterTest {

	private static final class RecordingProvider implements DataAdapterProvider {
		private final String type;
		final List<DataAdapterConnection> connections = new ArrayList<>();
		final List<Map<String, Object>> rules = new ArrayList<>();
		final List<String> executedUrls = new ArrayList<>();
		final List<String> validatedClasses = new ArrayList<>();
		final List<String> validatedPrimaryKeys = new ArrayList<>();
		final List<String> createdEdgeTypes = new ArrayList<>();
		final List<String> lastExecutedDsls = new ArrayList<>();

		RecordingProvider(String type) {
			this.type = type;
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
			return true;
		}

		@Override
		public List<String> connectionFields() {
			return List.of("url", "user", "password");
		}

		@Override
		public Map<String, String> connectionExamples() {
			return Map.of("url", "jdbc:postgresql://host:5432/db");
		}

		@Override
		public DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig, Map<String, Object> jsonRule) {
			DataAdapterConnection copy = new DataAdapterConnection();
			if (connection != null) {
				copy.putAll(connection);
			}
			connections.add(copy);
			rules.add(jsonRule);
			String url = copy.getOrDefault("url", "");
			DataAdapter delegate = mock(DataAdapter.class);
			try {
				when(delegate.executeDsl(anyString(), any(), any(), anyList())).thenAnswer(call -> {
					executedUrls.add(url);
					lastExecutedDsls.add(call.getArgument(0));
					return JSONArray.of(JSONObject.of("answer", JSONArray.of(JSONObject.of("url", url)))).toJSONString();
				});
				when(delegate.supportsSandbox()).thenReturn(true);
				when(delegate.supportsWriteActions()).thenReturn(true);
				when(delegate.supportsSandbox(anyList())).thenReturn(true);
				when(delegate.probeSandboxPermission(anyString())).thenReturn(
						SandboxCapability.passed().withDetails(JSONObject.of("url", url)));
				when(delegate.listSandboxArtifacts(anyString())).thenReturn(List.of(JSONObject.of("name", "tbl:" + url)));
				org.mockito.Mockito.doAnswer(call -> {
					validatedClasses.add(url + "|" + call.getArgument(0));
					return null;
				}).when(delegate).validateClassNameFormat(anyString());
				org.mockito.Mockito.doAnswer(call -> {
					validatedPrimaryKeys.add(url + "|" + call.getArgument(0));
					return null;
				}).when(delegate).validatePrimaryKeyName(anyString());
				org.mockito.Mockito.doAnswer(call -> {
					createdEdgeTypes.add(url + "|" + call.getArgument(1));
					return null;
				}).when(delegate).createEdgeType(anyString(), anyString());
			} catch (Exception e) {
				throw new RuntimeException(e);
			}
			return delegate;
		}
	}

	private static JdbcProps platformDb() {
		var props = new JdbcProps();
		props.setUrl("jdbc:postgresql://platform-pg:5432/ontoplato_engine");
		props.setUsername("platform_user");
		props.setPassword("platform_secret");
		return props;
	}

	private static BusinessConfig.EpistemeStorage episteme(String schema, String... managedClasses) {
		var storage = new BusinessConfig.EpistemeStorage();
		storage.setSchema(schema);
		storage.setManagedClasses(new ArrayList<>(List.of(managedClasses)));
		return storage;
	}

	private static DataAdapterConnection conn(String url) {
		var c = new DataAdapterConnection();
		c.put("url", url);
		c.put("user", "u");
		c.put("password", "p");
		return c;
	}

	private static String dslFor(String... classes) {
		var objects = new JSONArray();
		for (int i = 0; i < classes.length; i++) {
			objects.add(JSONObject.of("class", classes[i], "variable", "v" + i));
		}
		var step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", objects))));
		return JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)))).toJSONString();
	}

	private static Map<String, Object> ruleWithEpistemeAndBusiness() {
		var rule = new LinkedHashMap<String, Object>();
		rule.put("classDef", List.of(
				Map.of("className", "Course"),
				Map.of("className", "episteme_document"),
				Map.of("className", "episteme_mention"),
				Map.of("className", "proposed_fact")));
		rule.put("classlist", List.of("Course", "episteme_document", "episteme_mention", "proposed_fact"));
		rule.put("relationship_rule", Map.of(
				"episteme_mention_doc", Map.of("fromclass", "episteme_mention", "toclass", "episteme_document"),
				"episteme_business_ref_course", Map.of("fromclass", "episteme_mention", "toclass", "Course")));
		return rule;
	}

	private static DataAdapterRegistry registryWith(RecordingProvider pg, RecordingProvider mysql, JdbcProps db) {
		var multi = new MultiDataSourceAdapterProvider();
		var providers = new ArrayList<DataAdapterProvider>();
		providers.add(pg);
		if (mysql != null) {
			providers.add(mysql);
		}
		providers.add(multi);
		var registry = new DataAdapterRegistry(providers, new DataRagConfig(), db);
		org.springframework.test.util.ReflectionTestUtils.setField(multi, "registry", registry);
		return registry;
	}

	@Test
	void singleSourceWithEpistemeRoutesBusinessToBusinessDbAndKnowledgeToPlatformSchema() throws Exception {
		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, null, platformDb());

		var config = new BusinessConfig();
		config.setDataAdapter("postgresql");
		config.getDataAdapterConnections().put("postgresql", conn("jdbc:postgresql://biz-pg:5432/univ"));
		config.setEpisteme(episteme("episteme_abc123", "proposed_fact"));

		DataAdapter adapter = registry.create(config, ruleWithEpistemeAndBusiness());
		assertInstanceOf(EpistemeRoutingAdapter.class, adapter);

		// Creating/validating a new business type routes to business DB, not Episteme schema.
		adapter.validateClassNameFormat("NewCourse");
		adapter.validatePrimaryKeyName("id");
		assertEquals(List.of("jdbc:postgresql://biz-pg:5432/univ|NewCourse"), pg.validatedClasses);

		// A business class whose name merely starts with episteme_ is NOT routed to Episteme (no prefix guessing).
		adapter.validateClassNameFormat("episteme_custom_business");
		assertEquals("jdbc:postgresql://biz-pg:5432/univ|episteme_custom_business", pg.validatedClasses.get(1));

		// Business DSL hits business DB; Episteme built-in and proposed managed classes hit platform PG schema.
		String bizRes = DslAdapterExecution.execute(adapter, dslFor("Course"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(bizRes.contains("jdbc:postgresql://biz-pg:5432/univ"), bizRes);

		String docRes = DslAdapterExecution.execute(adapter, dslFor("episteme_document"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(docRes.contains("jdbc:postgresql://platform-pg:5432/ontoplato_engine?currentSchema=episteme_abc123"), docRes);

		String proposedRes = DslAdapterExecution.execute(adapter, dslFor("proposed_fact"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(proposedRes.contains("currentSchema=episteme_abc123"), proposedRes);

		// Cross-boundary single-step DSL is rejected explicitly.
		var crossError = assertThrows(DslContractViolationException.class,
				() -> DslAdapterExecution.execute(adapter, dslFor("episteme_mention", "Course"), "s1", DslExecutionMode.RAW, new ArrayList<>()));
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
				crossError.getViolations().get(0).getCode());

		// Sandbox probes and artifact scans target ONLY the business adapter; Episteme classes are non-sandboxable.
		assertTrue(adapter.supportsSandbox());
		assertTrue(adapter.supportsSandbox(List.of("Course")));
		assertFalse(adapter.supportsSandbox(List.of("episteme_document")));
		assertFalse(adapter.supportsSandbox(List.of("proposed_fact")));
		assertEquals("jdbc:postgresql://biz-pg:5432/univ",
				adapter.probeSandboxPermission("dep1").details().getString("url"));
		assertEquals(1, adapter.listSandboxArtifacts("ot_sb_").size());
		assertEquals("tbl:jdbc:postgresql://biz-pg:5432/univ", adapter.listSandboxArtifacts("ot_sb_").get(0).getString("name"));
	}

	@Test
	void emptyDomainWithEpistemeNeverRoutesNewBusinessClassesIntoEpistemeSchema() throws Exception {
		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, null, platformDb());

		// Subcase A: default empty domain has dataAdapter="postgresql" and no saved connection.
		var emptyDefault = new BusinessConfig();
		emptyDefault.setDataAdapter("postgresql");
		emptyDefault.setEpisteme(episteme("episteme_empty1"));
		DataAdapter defaultAdapter = registry.create(emptyDefault, Map.of("classDef", List.of(), "relationship_rule", Map.of()));
		defaultAdapter.validateClassNameFormat("Customer");
		assertEquals(List.of("|Customer"), pg.validatedClasses,
				"empty domain business class must route to empty business connection, never to episteme schema");

		// Subcase B: missing business dataAdapter fails explicitly rather than falling back to Episteme.
		var unconfigured = new BusinessConfig();
		unconfigured.setDataAdapter(null);
		unconfigured.setEpisteme(episteme("episteme_empty2"));
		DataAdapter unconfiguredAdapter = registry.create(unconfigured, Map.of("classDef", List.of(), "relationship_rule", Map.of()));

		String docRes = DslAdapterExecution.execute(unconfiguredAdapter, dslFor("episteme_document"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(docRes.contains("currentSchema=episteme_empty2"), docRes);

		// Business operations fail cleanly on missing business adapter — never fall back to Episteme schema.
		assertThrows(IllegalArgumentException.class, () -> unconfiguredAdapter.validateClassNameFormat("Customer"));
		assertThrows(IllegalArgumentException.class, () -> unconfiguredAdapter.validatePrimaryKeyName("id"));
		assertThrows(IllegalArgumentException.class, unconfiguredAdapter::supportsSandbox);
		assertThrows(IllegalArgumentException.class, () -> unconfiguredAdapter.validateOntoMap(Map.of()));
		assertThrows(IllegalArgumentException.class,
				() -> DslAdapterExecution.execute(unconfiguredAdapter, dslFor("Customer"), "s1", DslExecutionMode.RAW, new ArrayList<>()));
	}

	@Test
	void createEdgeTypeRejectsMissingOntomapOrUndefinedRelationAndRoutesDefinedEdges() {
		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, null, platformDb());
		var config = new BusinessConfig();
		config.setDataAdapter("postgresql");
		config.getDataAdapterConnections().put("postgresql", conn("jdbc:postgresql://biz-pg:5432/univ"));
		config.setEpisteme(episteme("episteme_edges1"));

		// Without jsonRule: fails with IllegalStateException (matching MultiDataSourceAdapter).
		DataAdapter withoutRule = registry.create(config, null);
		assertThrows(IllegalStateException.class, () -> withoutRule.createEdgeType("ns", "enrolled_in"));

		// With jsonRule: undefined relation fails explicitly; cross-boundary fails explicitly; defined edges route properly.
		Map<String, Object> rule = ruleWithEpistemeAndBusiness();
		@SuppressWarnings("unchecked")
		Map<String, Object> rels = new LinkedHashMap<>((Map<String, Object>) rule.get("relationship_rule"));
		rels.put("enrolled_in", Map.of("fromclass", "Course", "toclass", "Course"));
		rule.put("relationship_rule", rels);

		DataAdapter adapter = registry.create(config, rule);
		var missingErr = assertThrows(IllegalArgumentException.class, () -> adapter.createEdgeType("ns", "missing_edge"));
		assertTrue(missingErr.getMessage().contains("not defined in the ontomap"), missingErr.getMessage());
		var crossErr = assertThrows(IllegalArgumentException.class, () -> adapter.createEdgeType("ns", "episteme_business_ref_course"));
		assertTrue(crossErr.getMessage().contains("spans Episteme and business data sources"), crossErr.getMessage());

		adapter.createEdgeType("ns", "episteme_mention_doc");
		adapter.createEdgeType("ns", "enrolled_in");
		assertEquals(List.of(
				"jdbc:postgresql://platform-pg:5432/ontoplato_engine?currentSchema=episteme_edges1|episteme_mention_doc",
				"jdbc:postgresql://biz-pg:5432/univ|enrolled_in"),
				pg.createdEdgeTypes);
	}

	@Test
	void singleBusinessSourcePlusBuiltInLedgerDefaultsUnroutedClassesToBusinessWithoutSelectingSource() throws Exception {
		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, null, platformDb());

		var business = new DataSourceEntry();
		business.setId("business");
		business.setAdapterType("postgresql");
		business.setConnection(conn("jdbc:postgresql://biz-pg:5432/app"));

		var ledger = new DataSourceEntry();
		ledger.setId("ledger");
		ledger.setAdapterType("postgresql");
		ledger.setBuiltin(true);
		ledger.setReadOnly(true);
		ledger.setConnection(conn("jdbc:postgresql://ledger-pg:5432/ledger"));

		var ledgerRoute = new ClassRoute();
		ledgerRoute.setForOntoMap("workflow_run");
		ledgerRoute.setSourceId("ledger");

		var multi = new MultiDataSourceDefinition();
		multi.setDataSources(List.of(business, ledger));
		multi.setClasses(List.of(ledgerRoute));
		multi.setRelationships(List.of());

		var config = new BusinessConfig();
		config.setDataAdapter("multi");
		config.setMultiDataSource(multi);
		config.setEpisteme(episteme("episteme_multi1"));

		DataAdapter adapter = registry.create(config, ruleWithEpistemeAndBusiness());

		// New unrouted business class defaults to the sole non-builtin business source.
		adapter.validateClassNameFormat("Order");
		assertEquals(List.of("jdbc:postgresql://biz-pg:5432/app|Order"), pg.validatedClasses);
		String orderRes = DslAdapterExecution.execute(adapter, dslFor("Order"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(orderRes.contains("jdbc:postgresql://biz-pg:5432/app"), orderRes);

		// Explicitly routed ledger class still goes to ledger; Episteme class goes to Episteme schema.
		String ledgerRes = DslAdapterExecution.execute(adapter, dslFor("workflow_run"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(ledgerRes.contains("jdbc:postgresql://ledger-pg:5432/ledger"), ledgerRes);
		String docRes = DslAdapterExecution.execute(adapter, dslFor("episteme_document"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(docRes.contains("currentSchema=episteme_multi1"), docRes);

		// validateOntoMap ignores Episteme classes & episteme_business_* edges while validating business classes.
		assertTrue(adapter.validateOntoMap(ruleWithEpistemeAndBusiness()).isEmpty());
	}

	@Test
	void builtInOnlyOrMultipleBusinessSourcesWithoutDefaultSourceExplicitlyRejectUnroutedClass() {
		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, null, platformDb());

		// 0 business sources (only built-in ledger): unrouted class must NOT fall into ledger.
		var ledgerOnly = new DataSourceEntry();
		ledgerOnly.setId("ledger");
		ledgerOnly.setAdapterType("postgresql");
		ledgerOnly.setBuiltin(true);
		ledgerOnly.setReadOnly(true);
		ledgerOnly.setConnection(conn("jdbc:postgresql://ledger-pg:5432/ledger"));

		var ledgerOnlyDef = new MultiDataSourceDefinition();
		ledgerOnlyDef.setDataSources(List.of(ledgerOnly));
		ledgerOnlyDef.setClasses(List.of());
		ledgerOnlyDef.setRelationships(List.of());

		var ledgerOnlyConfig = new BusinessConfig();
		ledgerOnlyConfig.setDataAdapter("multi");
		ledgerOnlyConfig.setMultiDataSource(ledgerOnlyDef);
		ledgerOnlyConfig.setEpisteme(episteme("episteme_ledger_only"));

		DataAdapter ledgerOnlyAdapter = registry.create(ledgerOnlyConfig, Map.of("classDef", List.of(), "relationship_rule", Map.of()));
		assertThrows(IllegalArgumentException.class, () -> ledgerOnlyAdapter.validateClassNameFormat("Customer"));

		// 2 business sources (crm + erp) without default source: unrouted class must be rejected.
		var crm = new DataSourceEntry();
		crm.setId("crm");
		crm.setAdapterType("postgresql");
		crm.setConnection(conn("jdbc:postgresql://crm:5432/crm"));

		var erp = new DataSourceEntry();
		erp.setId("erp");
		erp.setAdapterType("postgresql");
		erp.setConnection(conn("jdbc:postgresql://erp:5432/erp"));

		var twoBizDef = new MultiDataSourceDefinition();
		twoBizDef.setDataSources(List.of(crm, erp, ledgerOnly));
		twoBizDef.setClasses(List.of());
		twoBizDef.setRelationships(List.of());

		var twoBizConfig = new BusinessConfig();
		twoBizConfig.setDataAdapter("multi");
		twoBizConfig.setMultiDataSource(twoBizDef);
		twoBizConfig.setEpisteme(episteme("episteme_two_biz"));

		DataAdapter twoBizAdapter = registry.create(twoBizConfig, Map.of("classDef", List.of(), "relationship_rule", Map.of()));
		var err = assertThrows(IllegalArgumentException.class, () -> twoBizAdapter.validateClassNameFormat("Order"));
		assertTrue(err.getMessage().contains("not routed to any data source"), err.getMessage());
	}

	@Test
	void dslAdapterExecutionPassesThroughEpistemeRoutingAndRewritesTextOnceAtLeaf() throws Exception {
		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, null, platformDb());
		var config = new BusinessConfig();
		config.setDataAdapter("postgresql");
		config.getDataAdapterConnections().put("postgresql", conn("jdbc:postgresql://biz-pg:5432/univ"));
		config.setEpisteme(episteme("episteme_text1"));

		DataAdapter adapter = registry.create(config, ruleWithEpistemeAndBusiness());
		String textDsl = JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(
				JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(
						JSONObject.of("objects", JSONArray.of(JSONObject.of(
								"class", "episteme_passage",
								"variable", "p",
								"conditions", JSONObject.of("text", JSONObject.of(
										"query", "pump",
										"fields", JSONArray.of("text"))))))))))))).toJSONString();

		DslAdapterExecution.execute(adapter, textDsl, "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertEquals(1, pg.lastExecutedDsls.size());
		String sent = pg.lastExecutedDsls.get(0);
		JSONObject sentConditions = JSONArray.parseArray(sent).getJSONObject(0)
				.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
				.getJSONArray("objects").getJSONObject(0).getJSONObject("conditions");
		assertFalse(sentConditions.containsKey("text"), "leaf rewrite should replace conditions.text with LIKE: " + sent);
		assertTrue(sent.contains("\"%pump%\""), sent);
	}

	@Test
	void platformJdbcPropsIsRequiredNonOptional() {
		assertThrows(NullPointerException.class, () -> new DataAdapterRegistry(new DataRagConfig(), (JdbcProps) null));
		assertThrows(NullPointerException.class,
				() -> new DataAdapterRegistry(new DataRagConfig(), java.nio.file.Path.of("nonexistent"), null));
		assertThrows(NullPointerException.class,
				() -> new DataAdapterRegistry(List.of(new RecordingProvider("postgresql")), new DataRagConfig(), null));
	}

	@Test
	void m3DomainInstallsEpistemeAndRoutesManagedClassesToPlatformPostgresWhileKeepingBusinessClassesOnM3() throws Exception {
		var m3 = new RecordingProvider("m3");
		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, m3, platformDb());

		var domainConfig = new BusinessConfig();
		domainConfig.setDataAdapter("m3");
		domainConfig.getDataAdapterConnections().put("m3", conn("http://m3-biz:8080"));

		var storedRule = new JSONObject(Map.of(
				"datasetdesc", "",
				"classlist", JSONArray.of("Device"),
				"classDef", JSONArray.of(JSONObject.of(
						"className", "Device",
						"attrs", JSONArray.of(JSONObject.of("name", "id", "type", "varchar", "enable", true, "primaryKey", true)))),
				"relationship_rule", new JSONObject()));
		var jsonRuleDao = mock(io.ontomato.dataengine.dao.JSONRuleDao.class);
		when(jsonRuleDao.query("m3-domain")).thenAnswer(call -> JSONObject.parseObject(storedRule.toJSONString()));
		org.mockito.Mockito.doAnswer(call -> {
			storedRule.clear();
			storedRule.putAll(JSONObject.parseObject(com.alibaba.fastjson2.JSON.toJSONString(call.getArgument(0))));
			return null;
		}).when(jsonRuleDao).save(any(), org.mockito.ArgumentMatchers.eq("m3-domain"));

		var configs = mock(io.ontomato.dataengine.service.BusinessConfigService.class);
		when(configs.get("m3-domain")).thenReturn(domainConfig);
		org.mockito.Mockito.doAnswer(call -> {
			domainConfig.setEpisteme(call.getArgument(0));
			return null;
		}).when(configs).setEpisteme(any(), org.mockito.ArgumentMatchers.eq("m3-domain"));

		var langService = mock(io.ontomato.dataengine.service.LangService.class);
		when(langService.get(any(), anyString())).thenAnswer(call -> call.getArgument(1));
		var adminService = new io.ontomato.dataengine.service.impl.AdminServiceImpl();
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "jsonRuleDao", jsonRuleDao);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "businessConfigService", configs);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "dataAdapterRegistry", registry);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "langService", langService);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "auditLogDao",
				mock(io.ontomato.dataengine.dao.AuditLogDao.class));

		// Installing Episteme on an M3 domain succeeds without mutating business dataAdapter.
		var schema = new io.ontomato.dataengine.episteme.EpistemeSchema(
				mock(org.springframework.jdbc.core.JdbcTemplate.class), adminService, configs);
		schema.install("m3-domain");
		assertEquals("m3", domainConfig.getDataAdapter());
		assertEquals(null, domainConfig.getMultiDataSource());
		String expectedSchema = io.ontomato.dataengine.episteme.EpistemeSchema.schema("m3-domain");
		assertEquals(expectedSchema, domainConfig.getEpisteme().getSchema());
		domainConfig.getEpisteme().setManagedClasses(new ArrayList<>(List.of("proposed_fact")));

		DataAdapter adapter = registry.create(domainConfig, adminService.getJSONRule("m3-domain"));
		assertInstanceOf(EpistemeRoutingAdapter.class, adapter);

		// Managed Episteme classes route to platform PostgreSQL schema; never touch M3.
		String docRes = DslAdapterExecution.execute(adapter, dslFor("episteme_document"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(docRes.contains("jdbc:postgresql://platform-pg:5432/ontoplato_engine?currentSchema=" + expectedSchema), docRes);
		String proposedRes = DslAdapterExecution.execute(adapter, dslFor("proposed_fact"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(proposedRes.contains("currentSchema=" + expectedSchema), proposedRes);
		assertTrue(m3.executedUrls.isEmpty(), "Episteme managed classes must not touch M3");

		// Business classes and primary-key validation route to M3; never touch platform PG.
		adapter.validateClassNameFormat("Device");
		adapter.validatePrimaryKeyName("id");
		String deviceRes = DslAdapterExecution.execute(adapter, dslFor("Device"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(deviceRes.contains("http://m3-biz:8080"), deviceRes);
		assertEquals(List.of("http://m3-biz:8080|Device"), m3.validatedClasses);
		assertEquals(List.of("http://m3-biz:8080|id"), m3.validatedPrimaryKeys);
		assertTrue(pg.validatedClasses.isEmpty());
		assertTrue(pg.validatedPrimaryKeys.isEmpty());

		// Cross-boundary single-step DSL between Episteme and M3 business class is still rejected.
		var crossError = assertThrows(DslContractViolationException.class,
				() -> DslAdapterExecution.execute(adapter, dslFor("episteme_mention", "Device"), "s1", DslExecutionMode.RAW, new ArrayList<>()));
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
				crossError.getViolations().get(0).getCode());
	}

	@Test
	void newDomainCreationSequenceInstallsEpistemeImmediatelyAndRoutesNewBusinessClassToBusinessDb() throws Exception {
		// Simulates PR #154 DomainSvcImpl.create order: initializeBusinessConfig -> empty ontology ->
		// immediate EpistemeSchema.install -> creating a new business class.
		var dataRagConfig = new DataRagConfig();
		dataRagConfig.setDataAdapter("postgresql");
		var domainConfig = BusinessConfig.from(dataRagConfig);
		domainConfig.setLang("en");

		var storedRule = new JSONObject(Map.of(
				"datasetdesc", "",
				"classlist", new JSONArray(),
				"classDef", new JSONArray(),
				"relationship_rule", new JSONObject()));
		var jsonRuleDao = mock(io.ontomato.dataengine.dao.JSONRuleDao.class);
		when(jsonRuleDao.query("new-domain")).thenAnswer(call -> JSONObject.parseObject(storedRule.toJSONString()));
		org.mockito.Mockito.doAnswer(call -> {
			storedRule.clear();
			storedRule.putAll(JSONObject.parseObject(com.alibaba.fastjson2.JSON.toJSONString(call.getArgument(0))));
			return null;
		}).when(jsonRuleDao).save(any(), org.mockito.ArgumentMatchers.eq("new-domain"));

		var configs = mock(io.ontomato.dataengine.service.BusinessConfigService.class);
		when(configs.get("new-domain")).thenReturn(domainConfig);
		org.mockito.Mockito.doAnswer(call -> {
			domainConfig.setEpisteme(call.getArgument(0));
			return null;
		}).when(configs).setEpisteme(any(), org.mockito.ArgumentMatchers.eq("new-domain"));

		var pg = new RecordingProvider("postgresql");
		var registry = registryWith(pg, null, platformDb());

		var langService = mock(io.ontomato.dataengine.service.LangService.class);
		when(langService.get(any(), anyString())).thenAnswer(call -> call.getArgument(1));
		var adminService = new io.ontomato.dataengine.service.impl.AdminServiceImpl();
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "jsonRuleDao", jsonRuleDao);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "businessConfigService", configs);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "dataAdapterRegistry", registry);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "langService", langService);
		org.springframework.test.util.ReflectionTestUtils.setField(adminService, "auditLogDao",
				mock(io.ontomato.dataengine.dao.AuditLogDao.class));

		// Step 1: Immediate Episteme install right after empty domain creation.
		var schema = new io.ontomato.dataengine.episteme.EpistemeSchema(
				mock(org.springframework.jdbc.core.JdbcTemplate.class), adminService, configs);
		schema.install("new-domain");
		assertEquals("postgresql", domainConfig.getDataAdapter());
		assertEquals(null, domainConfig.getMultiDataSource());
		assertEquals(io.ontomato.dataengine.episteme.EpistemeSchema.schema("new-domain"),
				domainConfig.getEpisteme().getSchema());

		// Step 2: Configure the domain's business DB and create a new business object type via OntologyModelServiceImpl.
		domainConfig.getDataAdapterConnections().put("postgresql", conn("jdbc:postgresql://biz-pg:5432/new_biz"));
		var modelService = new io.ontomato.dataengine.service.impl.OntologyModelServiceImpl();
		org.springframework.test.util.ReflectionTestUtils.setField(modelService, "adminService", adminService);
		org.springframework.test.util.ReflectionTestUtils.setField(modelService, "dataAdapterRegistry", registry);
		org.springframework.test.util.ReflectionTestUtils.setField(modelService, "businessConfigService", configs);
		org.springframework.test.util.ReflectionTestUtils.setField(modelService, "langService", langService);
		org.springframework.test.util.ReflectionTestUtils.setField(modelService, "auditLogDao",
				mock(io.ontomato.dataengine.dao.AuditLogDao.class));

		var user = mock(io.ontomato.dataengine.core.bean.User.class);
		when(user.getDomainId()).thenReturn("new-domain");
		when(user.getId()).thenReturn("u1");
		when(user.getUserName()).thenReturn("Admin");

		var created = modelService.createObjectType(
				new io.ontomato.dataengine.service.OntologyModelService.ObjectTypeCreate(
						"Customer", "id", "Customer", "Business customer"),
				user, "en");
		assertEquals("Customer", created.className());

		// Step 3: Both validation and runtime DSL execution route Customer to the business DB, never Episteme schema.
		assertEquals(List.of("jdbc:postgresql://biz-pg:5432/new_biz|Customer"), pg.validatedClasses);
		DataAdapter runtimeAdapter = registry.create(domainConfig, adminService.getJSONRule("new-domain"));
		String customerResult = DslAdapterExecution.execute(
				runtimeAdapter, dslFor("Customer"), "s1", DslExecutionMode.RAW, new ArrayList<>());
		assertTrue(customerResult.contains("jdbc:postgresql://biz-pg:5432/new_biz"), customerResult);
		assertFalse(customerResult.contains("currentSchema=" + io.ontomato.dataengine.episteme.EpistemeSchema.schema("new-domain")),
				customerResult);
	}
}
