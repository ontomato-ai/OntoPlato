package io.ontomato.dataengine.util;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DslContractViolationException;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * The L1 gate sits on the one shared entry, so a contradictory DSL is rejected before any adapter is
 * asked to render it — the same door ABC, the legacy pipeline and MCP all pass through.
 */
class HttpRequestUtilGrammarTest {

	private static final Map<String, Object> SENSOR = Map.of("className", "/Sensor", "attrs", List.of(
			Map.of("name", "id", "type", "varchar", "primaryKey", true),
			Map.of("name", "name", "type", "varchar"),
			Map.of("name", "reading", "type", "bucket")));

	private static String timeseriesDsl(String field) {
		return """
				[{"problem":"","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"variable":"s","class":"/Sensor",
				  "conditions":{"timeseries":{"properties":{"and":[{"field":"%s",
				    "conditions":[{"metric":"name","value":"load"}]}]}}}}]}]},
				  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}]""".formatted(field);
	}

	private DslExecutionResult[] run(DataAdapter adapter, String dsl) {
		return run(adapter, dsl, Map.of("classDef", List.of(SENSOR)));
	}

	private DslExecutionResult[] run(DataAdapter adapter, String dsl, Map<String, Object> jsonRule) {
		DataRagConfig dataRagConfig = new DataRagConfig();
		dataRagConfig.setCardBaseUrl("http://card");
		return HttpRequestUtil.executeDsl(dataRagConfig, adapter, dsl, "s1", true, jsonRule,
				mock(VectorResourceDao.class), mock(UserDataPermission.class), DslExecutionMode.OPTIMIZED, "d1");
	}

	@Test
	void oneToManyParentAggregationIsRejectedBeforeTheAdapterRuns() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		List<Map<String, Object>> classes = List.of(
				Map.of("className", "/Parent", "attrs", List.of(
						Map.of("name", "id", "type", "varchar", "primaryKey", true),
						Map.of("name", "amount", "type", "decimal"))),
				Map.of("className", "/Child", "attrs", List.of(
						Map.of("name", "id", "type", "varchar", "primaryKey", true),
						Map.of("name", "parent_id", "type", "varchar"),
						Map.of("name", "value", "type", "decimal"))));
		Map<String, Object> jsonRule = Map.of("classDef", classes, "relationship_rule", Map.of(
				"parent_has_child", Map.of("type", "fk", "fromclass", "/Parent", "toclass", "/Child",
						"fromField", "id", "toField", "parent_id")));
		String dsl = """
				[{"answer":{"steps":[
				  {"graph":{"patterns":[{"objects":[
				    {"idx":0,"variable":"parent","class":"/Parent"},
				    {"idx":1,"variable":"child","class":"/Child"}],
				    "relationship":[{"from":0,"to":1,"type":["parent_has_child"],"min_hops":1,"max_hops":1}]}]},
			   "output":{"to_user":false,"save_table":"joined","fields":[
				     {"variable":"parent","field":"amount","as":"parent_amount"},
				     {"variable":"child","field":"value","as":"child_value"}]}},
			  {"graph":{"patterns":[{"objects":[{"idx":0,"variable":"joined","class":"joined"}]}]},
			   "output":{"to_user":true,"fields":[{"variable":"joined","field":"parent_amount","function":"sum","as":"total"}]}}]}}]
				""";

		var result = run(adapter, dsl, jsonRule)[1];

		assertTrue(result.failed());
		var error = assertInstanceOf(DslContractViolationException.class, result.failure().cause());
		assertEquals("steps[1].output.fields[0].function", error.getViolations().getFirst().getDslPath());
		var nodeError = org.junit.jupiter.api.Assertions.assertThrows(DslContractViolationException.class,
				() -> HttpRequestUtil.getNodeIds(adapter, dsl, jsonRule,
						mock(VectorResourceDao.class), mock(UserDataPermission.class), "d1"));
		assertEquals("steps[1].output.fields[0].function", nodeError.getViolations().getFirst().getDslPath());
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());
	}

	@Test
	void timeseriesOnANonBucketFieldIsRejectedBeforeTheAdapterRuns() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);

		DslExecutionResult[] results = run(adapter, timeseriesDsl("name"));

		assertTrue(results[1].failed());
		String message = results[1].failure().cause().getMessage();
		assertTrue(message.contains("conditions.timeseries"), message);
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());
	}

	@Test
	void sqlExpressionInAnOutputFieldIsRejectedBeforeTheAdapterRuns() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		String dsl = """
				[{"answer":{"steps":[
				 {"graph":{"patterns":[{"objects":[{"idx":0,"variable":"p","class":"/person"}]}],"pattern_logic":"and"},
				  "output":{"fields":[{"as":"person_id","variable":"p","field":"id"},{"as":"person_status","variable":"p","field":"status"}],"to_user":false,"save_table":"/person_all"}},
				 {"graph":{"patterns":[{"objects":[{"class":"/person_all","variable":"t"}]}],"pattern_logic":"and"},
				  "output":{"fields":[{"as":"all_person_count","variable":"t","field":"person_id","function":"count","distinct":true},
				   {"as":"active_person_count","expr":"SUM(CASE WHEN t.person_status = 'active' THEN 1 ELSE 0 END)"}],"to_user":true}}]}}]""";

		DslExecutionResult[] results = run(adapter, dsl);

		assertTrue(results[1].failed());
		String message = results[1].failure().cause().getMessage();
		assertTrue(message.contains("steps[1].output.fields[1].expr"), message);
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());
	}

	@Test
	void graphLevelRelationshipIsRejectedBeforeTheAdapterRuns() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		when(adapter.executeDsl(anyString(), anyString(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"S1\"}]}]");
		String dsl = """
				[{"answer":{"steps":[{"graph":{"patterns":[{"objects":[
				  {"idx":0,"variable":"s","class":"/Sensor"},
				  {"idx":1,"variable":"t","class":"/Sensor"}]}],
				  "relationship":[{"from":0,"to":1,"type":["connected_to"]}]},
				  "output":{"fields":[{"variable":"t","field":"id","as":"id"}]}}]}}]
				""";

		DslExecutionResult result = run(adapter, dsl)[1];

		assertTrue(result.failed(), "the misplaced relationship must not be silently ignored");
		var error = assertInstanceOf(DslContractViolationException.class, result.failure().cause());
		var violation = error.getViolations().getFirst();
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, violation.getCode());
		assertEquals("steps[0].graph.relationship", violation.getDslPath());
		assertTrue(violation.getDetail().contains("graph.patterns[i].relationship"));
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());
	}

	@ParameterizedTest
	@ValueSource(strings = {"", ",\"relationship\":[{\"from\":7,\"to\":3,\"type\":[\"connected_to\"]}]"})
	void disconnectedObjectsInOnePatternAreRejectedBeforeTheAdapterRuns(String relationships) throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		when(adapter.executeDsl(anyString(), anyString(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"S1\"}]}]");

		var result = run(adapter, threeObjectPattern(relationships))[1];

		assertTrue(result.failed(), "the objects must form one connected pattern");
		var error = assertInstanceOf(DslContractViolationException.class, result.failure().cause());
		var violation = error.getViolations().getFirst();
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, violation.getCode());
		assertEquals("steps[0].graph.patterns[0].relationship", violation.getDslPath());
		assertTrue(violation.getDetail().contains("separate DSL queries"));
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());
	}

	@Test
	void objectsConnectedThroughAnotherObjectReachTheAdapter() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		when(adapter.executeDsl(anyString(), anyString(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"S1\"}]}]");

		var result = run(adapter, threeObjectPattern("""
				,"relationship":[{"from":7,"to":3,"type":["connected_to"]},
				                 {"from":0,"to":3,"type":["connected_to"]}]
				"""))[1];

		assertFalse(result.failed());
		verify(adapter).executeDsl(anyString(), anyString(), any(), any());
	}

	@Test
	void arrayConditionsPropertiesIsRejectedBeforeTheAdapterRunsInExecuteDslAndGetNodeIds() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		String dsl = """
				[{"problem":"","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor",
				  "conditions":{"properties":[{"field":"name","operator":"=","value":"alpha"}]}}]}]},
				  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}]""";

		DslExecutionResult result = run(adapter, dsl)[1];
		assertTrue(result.failed());
		var error = assertInstanceOf(DslContractViolationException.class, result.failure().cause());
		assertEquals("steps[0].patterns[0].objects[0].conditions.properties", error.getViolations().getFirst().getDslPath());
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());

		DslContractViolationException nodeError = org.junit.jupiter.api.Assertions.assertThrows(
				DslContractViolationException.class,
				() -> HttpRequestUtil.getNodeIds(adapter, dsl, Map.of("classDef", List.of(SENSOR)),
						mock(VectorResourceDao.class), mock(UserDataPermission.class), "d1"));
		assertEquals("steps[0].patterns[0].objects[0].conditions.properties", nodeError.getViolations().getFirst().getDslPath());
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());
	}

	private static String threeObjectPattern(String relationships) {
		return """
				[{"answer":{"steps":[{"graph":{"patterns":[{"objects":[
				  {"idx":0,"variable":"s","class":"/Sensor"},
				  {"idx":3,"variable":"t","class":"/Sensor"},
				  {"idx":7,"variable":"u","class":"/Sensor"}]%s}]},
				  "output":{"fields":[{"variable":"u","field":"id","as":"id"}]}}]}}]
				""".formatted(relationships);
	}

	@Test
	void timeseriesOnABucketFieldReachesTheAdapterWhenSupported() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);
		when(adapter.supportsTimeseriesCondition()).thenReturn(true);
		when(adapter.executeDsl(anyString(), anyString(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"S1\"}],\"mqls\":[]}]");

		DslExecutionResult[] results = run(adapter, timeseriesDsl("reading"));

		assertFalse(results[1].failed());
		assertEquals("S1",
				results[1].data().getJSONArray("data").getJSONObject(0).getJSONArray("answer")
						.getJSONObject(0).getString("id"));
	}

	@Test
	void timeseriesOnABucketFieldIsRejectedWhenAdapterDoesNotSupportTimeseries() throws Exception {
		DataAdapter adapter = mock(DataAdapter.class);

		DslExecutionResult[] results = run(adapter, timeseriesDsl("reading"));

		assertTrue(results[1].failed());
		var error = assertInstanceOf(DslContractViolationException.class, results[1].failure().cause());
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT, error.getViolations().getFirst().getCode());
		assertTrue(error.getViolations().getFirst().getDslPath().contains("conditions.timeseries"));
		verify(adapter, never()).executeDsl(anyString(), anyString(), any(), any());
	}

	@Test
	void textConditionRewritesForDefaultAdapterAndPassesThroughForSelfHandlingAdapter() throws Exception {
		String dsl = """
				[{"problem":"","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor",
				  "conditions":{"text":{"fields":["id","name"],"query":"alpha","operator":"match","boost":1.0}}}]}]},
				  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}]""";

		DataAdapter rewriteAdapter = mock(DataAdapter.class);
		var rewrittenCaptor = org.mockito.ArgumentCaptor.forClass(String.class);
		when(rewriteAdapter.executeDsl(rewrittenCaptor.capture(), anyString(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"S1\"}],\"mqls\":[]}]");
		DslExecutionResult rewriteResult = run(rewriteAdapter, dsl)[1];
		assertFalse(rewriteResult.failed());
		var rewrittenConditions = com.alibaba.fastjson2.JSONArray.parseArray(rewrittenCaptor.getValue())
				.getJSONObject(0).getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0).getJSONArray("objects")
				.getJSONObject(0).getJSONObject("conditions");
		assertFalse(rewrittenConditions.containsKey("text"));
		var or = rewrittenConditions.getJSONObject("properties").getJSONArray("or");
		assertEquals(2, or.size());
		assertEquals("%alpha%", or.getJSONObject(0).getString("value"));

		DataAdapter nativeAdapter = mock(DataAdapter.class);
		when(nativeAdapter.handlesTextCondition()).thenReturn(true);
		var nativeCaptor = org.mockito.ArgumentCaptor.forClass(String.class);
		when(nativeAdapter.executeDsl(nativeCaptor.capture(), anyString(), any(), any()))
				.thenReturn("[{\"answer\":[{\"id\":\"S1\"}],\"mqls\":[]}]");
		DslExecutionResult nativeResult = run(nativeAdapter, dsl)[1];
		assertFalse(nativeResult.failed());
		var nativeConditions = com.alibaba.fastjson2.JSONArray.parseArray(nativeCaptor.getValue())
				.getJSONObject(0).getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0).getJSONArray("objects")
				.getJSONObject(0).getJSONObject("conditions");
		assertEquals("alpha", nativeConditions.getJSONObject("text").getString("query"));
		assertEquals(List.of("id", "name"), nativeConditions.getJSONObject("text").getList("fields", String.class));
	}
}
