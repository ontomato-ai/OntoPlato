package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DataBatchResult;
import io.ontomato.dataengine.dataAdapter.SchemaMaterializationResult;
import io.ontomato.dataengine.dataAdapter.SchemaMigration;
import io.ontomato.dataengine.dataAdapter.UnsupportedDataAdapterOperationException;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionTemplate;

class OntologyDataServiceTest {

	private static final String DOMAIN = "d1";
	private static final String RULE = """
			{
			  "classlist":["Device"],
			  "classDef":[
			    {"className":"Device","attrs":[
			      {"name":"id","type":"varchar","enable":true,"primaryKey":true},
			      {"name":"site_id","type":"varchar","enable":true,"primaryKey":false},
			      {"name":"size","type":"varchar","enable":true,"primaryKey":false}
			    ]}
			  ],
			  "relationship_rule":{
			    "device_holds_site":{"type":"fk","fromclass":"Device","toclass":"Device","fromField":"site_id","toField":"id"}
			  },
			  "interfaceImplementations":[
			    {"interface":"DeviceContract","className":"Device","attributes":{"site":"site_id"}}
			  ]
			}
			""";

	private final AdminService admin = mock(AdminService.class);
	private final BusinessConfigService configs = mock(BusinessConfigService.class);
	private final DataAdapterRegistry registry = mock(DataAdapterRegistry.class);
	private final JSONRuleDao jsonRuleDao = mock(JSONRuleDao.class);
	private final CoreAssetProductReferences products = mock(CoreAssetProductReferences.class);
	private final AuditLogDao audits = mock(AuditLogDao.class);
	private final TransactionTemplate transactions = mock(TransactionTemplate.class);
	private final DataAdapter adapter = mock(DataAdapter.class);
	private final User user = mock(User.class);
	private final OntologyDataService service = new OntologyDataService();
	private JSONObject rule;
	private BusinessConfig config;

	@BeforeEach
	void wire() {
		rule = JSON.parseObject(RULE);
		config = new BusinessConfig();
		config.setDataAdapter("postgresql");
		when(admin.getJSONRule(DOMAIN)).thenReturn(rule);
		when(configs.get(DOMAIN)).thenReturn(config);
		when(registry.create(eq(config), any())).thenReturn(adapter);
		when(user.getDomainId()).thenReturn(DOMAIN);
		when(user.getId()).thenReturn("u1");
		when(user.getUserName()).thenReturn("Tester");
		when(transactions.execute(any())).thenAnswer(invocation -> {
			@SuppressWarnings("unchecked")
			TransactionCallback<Object> callback = invocation.getArgument(0);
			return callback.doInTransaction(mock(TransactionStatus.class));
		});
		ReflectionTestUtils.setField(service, "adminService", admin);
		ReflectionTestUtils.setField(service, "businessConfigService", configs);
		ReflectionTestUtils.setField(service, "dataAdapterRegistry", registry);
		ReflectionTestUtils.setField(service, "jsonRuleDao", jsonRuleDao);
		ReflectionTestUtils.setField(service, "productReferences", products);
		ReflectionTestUtils.setField(service, "auditLogDao", audits);
		ReflectionTestUtils.setField(service, "transactions", transactions);
	}

	@Test
	void materializeDelegatesToTheBoundAdapterAndAudits() {
		var expected = new SchemaMaterializationResult("postgresql", List.of("device"), List.of(),
				List.of(new SchemaMaterializationResult.ColumnAddition("device", "size", "varchar")),
				List.of(), List.of());
		when(adapter.materialize(rule, List.of("Device"), List.of())).thenReturn(expected);

		var result = service.materializeObjectType(DOMAIN, "Device", user);

		assertEquals(expected, result);
		verify(audits).save(any(), eq(DOMAIN));
	}

	@Test
	void migrationUpdatesTheModelAndInvokesTheAdapterWithThePreMigrationSnapshot() {
		when(adapter.migrate(eq(rule), any())).thenReturn(new SchemaMigration.Result(
				"postgresql", List.of(new SchemaMigration.Applied(
						SchemaMigration.Operation.renameColumn("Device", "site_id", "site_ref"),
						"device", "renamed column"))));

		var result = service.migrate(DOMAIN, List.of(
				SchemaMigration.Operation.renameColumn("Device", "site_id", "site_ref")), user);

		assertEquals(1, result.applied().size());
		@SuppressWarnings("unchecked")
		ArgumentCaptor<Map<String, Object>> written = ArgumentCaptor.forClass(Map.class);
		verify(admin).writeJSONRule(written.capture(), eq(DOMAIN));
		var attrs = (List<Map<String, Object>>) ((List<Map<String, Object>>) written.getValue().get("classDef"))
				.getFirst().get("attrs");
		assertEquals("site_ref", attrs.get(1).get("name"));
		var relationship = (Map<String, Object>) ((Map<String, Object>) written.getValue()
				.get("relationship_rule")).get("device_holds_site");
		assertEquals("site_ref", relationship.get("fromField"));
		var implementation = (Map<String, Object>) ((List<Map<String, Object>>) written.getValue()
				.get("interfaceImplementations")).getFirst();
		assertEquals("site_ref", ((Map<String, Object>) implementation.get("attributes")).get("site"));
	}

	@Test
	void renameRefusesAReferencedObjectTypeBeforeAnyWrite() {
		when(products.isReferenced(DOMAIN, Asset.OBJECT_TYPE, "Device")).thenReturn(true);

		var refused = assertThrows(OntologyModelException.class, () -> service.migrate(DOMAIN,
				List.of(SchemaMigration.Operation.renameTable("Device", "Client")), user));

		assertEquals(409, refused.status());
		assertEquals("OBJECT_TYPE_IN_USE", refused.code());
	}

	@Test
	void tableRenameUpdatesClassListRelationshipsAndInterfaceReferences() {
		rule.put("interfaceDefs", JSON.parseArray("""
				[{"name":"DeviceContract","attrs":[],"relationships":[
				  {"name":"holds","target":{"kind":"class","name":"Device"}}
				]}]
				"""));
		when(adapter.migrate(eq(rule), any())).thenReturn(new SchemaMigration.Result(
				"postgresql", List.of(new SchemaMigration.Applied(
						SchemaMigration.Operation.renameTable("Device", "Asset"),
						"device", "renamed table"))));

		service.migrate(DOMAIN, List.of(SchemaMigration.Operation.renameTable("Device", "Asset")), user);

		@SuppressWarnings("unchecked")
		ArgumentCaptor<Map<String, Object>> written = ArgumentCaptor.forClass(Map.class);
		verify(admin).writeJSONRule(written.capture(), eq(DOMAIN));
		assertEquals("Asset", ((List<?>) written.getValue().get("classlist")).getFirst());
		var relationship = (Map<String, Object>) ((Map<String, Object>) written.getValue()
				.get("relationship_rule")).get("device_holds_site");
		assertEquals("Asset", relationship.get("fromclass"));
		assertEquals("Asset", relationship.get("toclass"));
		var interfaceDef = (Map<String, Object>) ((List<?>) written.getValue().get("interfaceDefs")).getFirst();
		var interfaceRelationship = (Map<String, Object>) ((List<?>) interfaceDef.get("relationships")).getFirst();
		assertEquals("Asset", ((Map<String, Object>) interfaceRelationship.get("target")).get("name"));
		var implementation = (Map<String, Object>) ((List<?>) written.getValue()
				.get("interfaceImplementations")).getFirst();
		assertEquals("Asset", implementation.get("className"));
	}

	@Test
	void typeMigrationUpdatesTheAttributeButKeepsPrimaryKeysVarchar() {
		when(adapter.migrate(eq(rule), any())).thenReturn(new SchemaMigration.Result(
				"postgresql", List.of(new SchemaMigration.Applied(
						SchemaMigration.Operation.changeType("Device", "size", "int"),
						"device", "changed column"))));
		service.migrate(DOMAIN, List.of(
				SchemaMigration.Operation.changeType("Device", "size", "int")), user);
		@SuppressWarnings("unchecked")
		ArgumentCaptor<Map<String, Object>> written = ArgumentCaptor.forClass(Map.class);
		verify(admin).writeJSONRule(written.capture(), eq(DOMAIN));
		var attrs = (List<Map<String, Object>>) ((List<Map<String, Object>>) written.getValue().get("classDef"))
				.getFirst().get("attrs");
		assertEquals("int", attrs.get(2).get("type"));

		var refused = assertThrows(OntologyModelException.class, () -> service.migrate(DOMAIN,
				List.of(SchemaMigration.Operation.changeType("Device", "id", "int")), user));
		assertEquals(422, refused.status());
	}

	@Test
	void migrationAcceptsOneExplicitOperationPerRequest() {
		var refused = assertThrows(OntologyModelException.class, () -> service.migrate(DOMAIN, List.of(
				SchemaMigration.Operation.renameColumn("Device", "site_id", "site_ref"),
				SchemaMigration.Operation.changeType("Device", "size", "int")), user));

		assertEquals(422, refused.status());
		assertEquals("INVALID_DATA_OPERATION", refused.code());
	}

	@Test
	void bulkUpsertUsesTheDataIngestionPathAndReturnsTheAdapterReceipt() {
		when(jsonRuleDao.adapterView(DOMAIN)).thenReturn(rule);
		when(adapter.batchUpsertObjects(eq(""), any(), any()))
				.thenReturn(new DataBatchResult("postgresql", "upsert", 2, 3));

		var result = service.upsertObjectsForService(DOMAIN, "Device",
				List.of(Map.of("id", "d1"), Map.of("id", "d2")));

		assertEquals(2, result.requested());
		assertEquals(3, result.affected());
		verify(audits).save(any(), eq(DOMAIN));
	}

	@Test
	void unsupportedAdapterCapabilityBecomesStructured422() {
		when(jsonRuleDao.adapterView(DOMAIN)).thenReturn(rule);
		when(adapter.batchUpsertObjects(eq(""), any(), any()))
				.thenThrow(new UnsupportedDataAdapterOperationException("test", "batch object upsert"));

		var refused = assertThrows(OntologyModelException.class, () -> service.upsertObjectsForService(
				DOMAIN, "Device", List.of(Map.of("id", "d1"))));

		assertEquals(422, refused.status());
		assertEquals("DATA_ADAPTER_CAPABILITY_UNSUPPORTED", refused.code());
	}
}
