package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.web.server.ResponseStatusException;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.ClassRoute;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.QuerySourceAnalysis;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * Covers Stage 1 ({@link QueryPermissions#resolveTextConditions} + {@link QuerySourceAnalysis}) and
 * Stage 2 ({@link DslAdapterExecution#execute}) including multi-source delegation.
 */
class DslAdapterExecutionTest {

	private static final List<Map<String, Object>> CLASS_DEFS = List.of(
			JSONObject.of("className", "person", "attrs", JSONArray.of(
					JSONObject.of("name", "id", "type", "varchar", "primaryKey", true, "enable", true),
					JSONObject.of("name", "name", "type", "varchar", "enable", true),
					JSONObject.of("name", "bio", "type", "text", "enable", true),
					JSONObject.of("name", "secret", "type", "varchar", "enable", true),
					JSONObject.of("name", "age", "type", "int", "enable", true),
					JSONObject.of("name", "disabled_col", "type", "varchar", "enable", false))),
			JSONObject.of("className", "vault", "attrs", JSONArray.of(
					JSONObject.of("name", "id", "type", "varchar", "primaryKey", true, "enable", true),
					JSONObject.of("name", "note", "type", "text", "enable", true))),
			JSONObject.of("className", "metric_only", "attrs", JSONArray.of(
					JSONObject.of("name", "id", "type", "int", "primaryKey", true, "enable", true),
					JSONObject.of("name", "score", "type", "double", "enable", true))));

	private static UserDataPermission restrictedPermission() {
		UserDataPermission permission = new UserDataPermission();
		FieldPermission person = new FieldPermission("person");
		person.getVisibleFields().addAll(List.of("id", "bio", "age", "disabled_col"));
		person.getGroupableColumns().add("secret");
		permission.addFieldPermission(person);
		FieldPermission metric = new FieldPermission("metric_only");
		metric.getVisibleFields().addAll(List.of("id", "score"));
		permission.addFieldPermission(metric);
		return permission;
	}

	private static JSONObject textDsl(String className, JSONObject text, JSONObject properties) {
		JSONObject conditions = new JSONObject();
		if (properties != null) {
			conditions.put("properties", properties);
		}
		if (text != null) {
			conditions.put("text", text);
		}
		JSONObject object = JSONObject.of("idx", 0, "variable", "p", "class", className, "conditions", conditions);
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
				"output", JSONObject.of("to_user", true,
						"fields", JSONArray.of(JSONObject.of("variable", "p", "field", "id", "as", "id"))));
		return JSONObject.of("problem", "", "answer", JSONObject.of("steps", JSONArray.of(step)));
	}

	private static JSONObject textBlock(JSONObject dsl) {
		return dsl.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
				.getJSONArray("objects").getJSONObject(0)
				.getJSONObject("conditions").getJSONObject("text");
	}

	@Test
	void emptyFieldsExpandsOnlyAuthorizedEnabledDetailVarcharAndTextColumns() {
		JSONObject dsl = textDsl("person", JSONObject.of("fields", new JSONArray(), "query", "hello"), null);
		UserDataPermission permission = restrictedPermission();

		QueryPermissions.resolveTextConditions(dsl, CLASS_DEFS, permission);

		assertEquals(List.of("id", "bio"), textBlock(dsl).getList("fields", String.class));
		JSONObject analysis = QuerySourceAnalysis.fromDsl(dsl, CLASS_DEFS);
		QueryPermissions.authorizeInputs(analysis, permission, CLASS_DEFS);
		List<String> attrNodes = analysis.getJSONArray("nodes").stream()
				.map(JSONObject::from)
				.filter(node -> "field".equals(node.getString("kind")))
				.map(node -> node.getString("attrName"))
				.toList();
		assertTrue(attrNodes.contains("id") && attrNodes.contains("bio"), attrNodes.toString());
		assertFalse(attrNodes.contains("name"), attrNodes.toString());
		assertFalse(attrNodes.contains("secret"), attrNodes.toString());
	}

	@Test
	void explicitUnauthorizedFieldReturns403EvenWhenNonTextAndAuthorizeInputsAlsoBlocksIt() {
		UserDataPermission permission = restrictedPermission();

		// Unauthorized varchar field -> 403
		JSONObject unauthorizedName = textDsl("person",
				JSONObject.of("fields", JSONArray.of("name"), "query", "hello"), null);
		ResponseStatusException nameRefusal = assertThrows(ResponseStatusException.class,
				() -> QueryPermissions.resolveTextConditions(unauthorizedName, CLASS_DEFS, permission));
		assertEquals(403, nameRefusal.getStatusCode().value());

		// Even if resolveTextConditions were bypassed, QuerySourceAnalysis + authorizeInputs catches it with 403.
		JSONObject directAnalysis = QuerySourceAnalysis.fromDsl(unauthorizedName, CLASS_DEFS);
		ResponseStatusException inputRefusal = assertThrows(ResponseStatusException.class,
				() -> QueryPermissions.authorizeInputs(directAnalysis, permission, CLASS_DEFS));
		assertEquals(403, inputRefusal.getStatusCode().value());

		// Unauthorized class -> 403
		JSONObject unauthorizedClass = textDsl("vault",
				JSONObject.of("fields", new JSONArray(), "query", "hello"), null);
		ResponseStatusException classRefusal = assertThrows(ResponseStatusException.class,
				() -> QueryPermissions.resolveTextConditions(unauthorizedClass, CLASS_DEFS, permission));
		assertEquals(403, classRefusal.getStatusCode().value());
	}

	@Test
	void explicitNonTextDisabledOrMissingFieldAndEmptySearchableFieldsFailExplicitly() {
		UserDataPermission permission = restrictedPermission();

		// Authorized int field -> INVALID_GRAMMAR
		JSONObject intField = textDsl("person", JSONObject.of("fields", JSONArray.of("age"), "query", "10"), null);
		DslContractViolationException intError = assertThrows(DslContractViolationException.class,
				() -> QueryPermissions.resolveTextConditions(intField, CLASS_DEFS, permission));
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, intError.getViolations().getFirst().getCode());

		// Disabled field -> INVALID_GRAMMAR
		JSONObject disabledField = textDsl("person",
				JSONObject.of("fields", JSONArray.of("disabled_col"), "query", "x"), null);
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR,
				assertThrows(DslContractViolationException.class,
						() -> QueryPermissions.resolveTextConditions(disabledField, CLASS_DEFS, permission))
						.getViolations().getFirst().getCode());

		// Class with no enabled varchar/text columns -> UNSUPPORTED_CONSTRUCT
		JSONObject noTextColumns = textDsl("metric_only",
				JSONObject.of("fields", new JSONArray(), "query", "x"), null);
		DslContractViolationException emptyError = assertThrows(DslContractViolationException.class,
				() -> QueryPermissions.resolveTextConditions(noTextColumns, CLASS_DEFS, permission));
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
				emptyError.getViolations().getFirst().getCode());
	}

	@Test
	void stage2RewritesTextToPropertyLikesPreservingExistingPropertiesAndNulls() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		ArgumentCaptor<String> sent = ArgumentCaptor.forClass(String.class);
		when(adapter.executeDsl(sent.capture(), any(), any(), any())).thenReturn("[{\"answer\":[]}]");

		JSONObject existingProps = JSONObject.of("field", "bio", "operator", "is not", "value", null);
		JSONObject dsl = textDsl("person",
				JSONObject.of("fields", JSONArray.of("id", "bio"), "query", "needle", "operator", "match", "boost", 1.0),
				existingProps);

		DslAdapterExecution.execute(adapter, JSONArray.of(dsl).toJSONString(
				com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue), "s1", DslExecutionMode.RAW,
				new ArrayList<>());

		JSONObject conditions = JSONArray.parseArray(sent.getValue()).getJSONObject(0)
				.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
				.getJSONArray("objects").getJSONObject(0).getJSONObject("conditions");
		assertFalse(conditions.containsKey("text"));
		JSONArray and = conditions.getJSONObject("properties").getJSONArray("and");
		assertEquals(2, and.size());
		assertTrue(and.getJSONObject(0).containsKey("value"));
		JSONArray or = and.getJSONObject(1).getJSONArray("or");
		assertEquals(2, or.size());
		assertEquals("%needle%", or.getJSONObject(0).getString("value"));
		assertEquals("bio", or.getJSONObject(1).getString("field"));
	}

	@Test
	void stage2RejectsUnsupportedTextOptionsAndTimeseriesBeforeAdapterRuns() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		for (JSONObject badText : List.of(
				JSONObject.of("fields", JSONArray.of("id"), "query", "a", "operator", "phrase"),
				JSONObject.of("fields", JSONArray.of("id"), "query", "a", "operator", "fuzzy"),
				JSONObject.of("fields", JSONArray.of("id"), "query", "a", "boost", 2.0),
				JSONObject.of("fields", JSONArray.of("id"), "query", "a", "boost", 0),
				JSONObject.of("fields", JSONArray.of("id"), "query", "a", "fuzziness", 1),
				JSONObject.of("fields", new JSONArray(), "query", "a"))) {
			JSONObject dsl = textDsl("person", badText, null);
			DslContractViolationException err = assertThrows(DslContractViolationException.class,
					() -> DslAdapterExecution.execute(adapter, JSONArray.of(dsl).toJSONString(),
							"s1", DslExecutionMode.RAW, new ArrayList<>()));
			assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					err.getViolations().getFirst().getCode(), badText.toJSONString());
		}

		JSONObject tsDsl = textDsl("person", null, null);
		tsDsl.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
				.getJSONArray("objects").getJSONObject(0).getJSONObject("conditions")
				.put("timeseries", JSONObject.of("properties", JSONObject.of("and", JSONArray.of(
						JSONObject.of("field", "reading")))));
		DslContractViolationException tsErr = assertThrows(DslContractViolationException.class,
				() -> DslAdapterExecution.execute(adapter, JSONArray.of(tsDsl).toJSONString(),
						"s1", DslExecutionMode.RAW, new ArrayList<>()));
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
				tsErr.getViolations().getFirst().getCode());
		verify(adapter, never()).executeDsl(anyString(), any(), any(), any());
	}

	@Test
	void multiDataSourceRoutesTextAndTimeseriesPerLeafDelegateWithoutDoubleExecution() throws Exception {
		DataAdapter pgDelegate = mock(DataAdapter.class);
		when(pgDelegate.handlesTextCondition()).thenReturn(false);
		when(pgDelegate.supportsTimeseriesCondition()).thenReturn(false);
		ArgumentCaptor<String> pgCaptor = ArgumentCaptor.forClass(String.class);
		when(pgDelegate.executeDsl(pgCaptor.capture(), any(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"p1\"}]}]");

		DataAdapter esDelegate = mock(DataAdapter.class);
		when(esDelegate.handlesTextCondition()).thenReturn(true);
		when(esDelegate.supportsTimeseriesCondition()).thenReturn(false);
		ArgumentCaptor<String> esCaptor = ArgumentCaptor.forClass(String.class);
		when(esDelegate.executeDsl(esCaptor.capture(), any(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"a1\"}]}]");

		DataAdapter m3Delegate = mock(DataAdapter.class);
		when(m3Delegate.handlesTextCondition()).thenReturn(false);
		when(m3Delegate.supportsTimeseriesCondition()).thenReturn(true);
		when(m3Delegate.executeDsl(anyString(), any(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"s1\"}]}]");

		List<DataAdapterProvider> providers = List.of(
				fixedProvider("postgresql", pgDelegate),
				fixedProvider("elasticsearch", esDelegate),
				fixedProvider("m3", m3Delegate));
		DataAdapterRegistry registry = new DataAdapterRegistry(providers, new DataRagConfig(), new io.ontomato.dataengine.core.db.jdbc.JdbcProps());

		MultiDataSourceDefinition def = new MultiDataSourceDefinition();
		def.getDataSources().add(sourceEntry("pg", "postgresql"));
		def.getDataSources().add(sourceEntry("es", "elasticsearch"));
		def.getDataSources().add(sourceEntry("m3", "m3"));
		def.getClasses().add(classRoute("person", "pg"));
		def.getClasses().add(classRoute("article", "es"));
		def.getClasses().add(classRoute("sensor", "m3"));
		BusinessConfig businessConfig = new BusinessConfig();
		businessConfig.setDataAdapter("multi");
		businessConfig.setMultiDataSource(def);
		MultiDataSourceAdapter multi = new MultiDataSourceAdapter(registry, businessConfig, new DataRagConfig(), null);

		// PG element: text rewritten to property like
		JSONObject pgQuery = textDsl("person", JSONObject.of("fields", JSONArray.of("id"), "query", "abc"), null);
		DslAdapterExecution.execute(multi, JSONArray.of(pgQuery).toJSONString(), "s1", DslExecutionMode.RAW,
				new ArrayList<>());
		verify(pgDelegate, times(1)).executeDsl(anyString(), any(), any(), any());
		assertFalse(pgCaptor.getValue().contains("\"text\""), pgCaptor.getValue());
		assertTrue(pgCaptor.getValue().contains("\"%abc%\""), pgCaptor.getValue());

		// ES element: text passed through intact with resolved fields
		JSONObject esQuery = textDsl("article", JSONObject.of("fields", JSONArray.of("body"), "query", "abc"), null);
		DslAdapterExecution.execute(multi, JSONArray.of(esQuery).toJSONString(), "s1", DslExecutionMode.RAW,
				new ArrayList<>());
		verify(esDelegate, times(1)).executeDsl(anyString(), any(), any(), any());
		assertTrue(esCaptor.getValue().contains("\"text\""), esCaptor.getValue());
		assertTrue(esCaptor.getValue().contains("\"body\""), esCaptor.getValue());

		// M3 element: timeseries allowed; PG element: timeseries rejected
		JSONObject m3Ts = textDsl("sensor", null, null);
		m3Ts.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
				.getJSONArray("objects").getJSONObject(0).getJSONObject("conditions")
				.put("timeseries", JSONObject.of("properties", JSONObject.of("and", JSONArray.of(
						JSONObject.of("field", "reading")))));
		DslAdapterExecution.execute(multi, JSONArray.of(m3Ts).toJSONString(), "s1", DslExecutionMode.RAW,
				new ArrayList<>());
		verify(m3Delegate, times(1)).executeDsl(anyString(), any(), any(), any());

		JSONObject pgTs = textDsl("person", null, null);
		pgTs.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
				.getJSONArray("objects").getJSONObject(0).getJSONObject("conditions")
				.put("timeseries", JSONObject.of("properties", JSONObject.of("and", JSONArray.of(
						JSONObject.of("field", "reading")))));
		assertThrows(DslContractViolationException.class,
				() -> DslAdapterExecution.execute(multi, JSONArray.of(pgTs).toJSONString(),
						"s1", DslExecutionMode.RAW, new ArrayList<>()));
	}

	private static DataAdapterProvider fixedProvider(String type, DataAdapter adapter) {
		return new DataAdapterProvider() {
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
				return List.of("url");
			}

			@Override
			public Map<String, String> connectionExamples() {
				return Map.of();
			}

			@Override
			public DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig,
					Map<String, Object> jsonRule) {
				return adapter;
			}
		};
	}

	private static DataSourceEntry sourceEntry(String id, String type) {
		DataSourceEntry entry = new DataSourceEntry();
		entry.setId(id);
		entry.setAdapterType(type);
		DataAdapterConnection conn = new DataAdapterConnection();
		conn.put("url", "jdbc:" + id);
		entry.setConnection(conn);
		return entry;
	}

	private static ClassRoute classRoute(String className, String sourceId) {
		ClassRoute route = new ClassRoute();
		route.setForOntoMap(className);
		route.setSourceId(sourceId);
		return route;
	}
}
