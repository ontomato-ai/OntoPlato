package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.BiFunction;
import java.util.stream.Stream;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

class LocalSqlDslChecksTest {
	private static final Map<String, Object> ONTOLOGY = Map.of("classDef", List.of(Map.of(
			"className", "item", "attrs", List.of(
					Map.of("name", "name", "type", "varchar"),
					Map.of("name", "summary", "type", "text", "enable", true),
					Map.of("name", "archived", "type", "text", "enable", false),
					Map.of("name", "amount", "type", "int")))), "relationship_rule", Map.of());

	private record Source(String name, BiFunction<DataAdapterConnection, Map<String, Object>, DataAdapter> factory) {
		DataAdapter adapter() {
			return spy(factory.apply(new DataAdapterConnection(), ONTOLOGY));
		}

		@Override
		public String toString() {
			return name;
		}
	}

	private static final Source POSTGRESQL = new Source("PostgreAdapter", PostgreAdapter::new);
	private static final Source DUCKDB = new Source("DuckDBAdapter", DuckDBAdapter::new);
	private static final List<Source> OTHER_SOURCES = List.of(
			new Source("GaussDBAdapter", GaussDBAdapter::new), new Source("MysqlAdapter", MysqlAdapter::new),
			new Source("SqlServerAdapter", SqlServerAdapter::new), new Source("DmAdapter", DmAdapter::new),
			new Source("OracleAdapter", OracleAdapter::new), new Source("Db2Adapter", Db2Adapter::new));

	private static Stream<Source> sources() {
		return Stream.concat(Stream.of(POSTGRESQL, DUCKDB), OTHER_SOURCES.stream());
	}

	private static Stream<Arguments> discardedOutputClauses() {
		return sources().flatMap(source -> Stream.of(
				Arguments.of(source, "group_by", JSONObject.of("fields", grouping("i").getJSONArray("fields")), "group_by"),
				Arguments.of(source, "group_by", grouping("i"), "group_by.having"),
				Arguments.of(source, "sort", sort("i"), "sort"),
				Arguments.of(source, "limit", JSONObject.of("count", 5), "limit")));
	}

	@ParameterizedTest(name = "{0} rejects {3}")
	@MethodSource("discardedOutputClauses")
	void rejectsOutputClauseDiscardedByTheSecondStep(Source source, String key, JSONObject value, String path)
			throws Exception {
		JSONArray steps = JSONArray.of(step("item", "i", "temp_item"), step("temp_item", "t", null));
		steps.getJSONObject(0).getJSONObject("output").put(key, value);
		assertRejected(source, steps, "steps[0].output." + path);
	}

	@ParameterizedTest(name = "{0} preserves single-step output")
	@MethodSource("sources")
	void acceptsClausesOnTheOnlyStep(Source source) throws Exception {
		JSONObject step = step("item", "i", null);
		setOutputClauses(step, "i");
		assertSuccessfulQuery(source, JSONArray.of(step));
	}

	@ParameterizedTest(name = "{0} preserves two-step output")
	@MethodSource("sources")
	void acceptsClausesOnTheTerminalStep(Source source) throws Exception {
		JSONObject first = step("item", "i", "temp_item");
		first.getJSONObject("output").put("group_by", JSONObject.of("fields", new JSONArray()));
		first.getJSONObject("output").put("sort", JSONObject.of("fields", new JSONArray()));
		JSONObject second = step("temp_item", "t", null);
		setOutputClauses(second, "t");
		assertSuccessfulQuery(source, JSONArray.of(first, second));
	}

	private static void assertRejected(Source source, JSONArray steps, String path) throws Exception {
		DataAdapter adapter = source.adapter();
		doThrow(new AssertionError("Rejected DSL reached JDBC")).when(adapter).openConnection();
		List<String> generated = new ArrayList<>();
		var error = assertThrows(DslContractViolationException.class,
				() -> adapter.executeDsl(dsl(steps), "test", DslExecutionMode.RAW, generated));
		var violation = error.getViolations().getFirst();
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT, violation.getCode());
		assertEquals(path, violation.getDslPath());
		assertTrue(violation.getDetail().contains(source.name()));
		assertTrue(generated.isEmpty());
	}

	private static void assertSuccessfulQuery(Source source, JSONArray steps) throws Exception {
		DataAdapter adapter = source.adapter();
		Connection connection = mock(Connection.class);
		PreparedStatement statement = mock(PreparedStatement.class);
		ResultSet result = mock(ResultSet.class);
		ResultSetMetaData meta = mock(ResultSetMetaData.class);
		doReturn(connection).when(adapter).openConnection();
		when(connection.prepareStatement(anyString())).thenReturn(statement);
		when(statement.executeQuery()).thenReturn(result);
		when(result.getMetaData()).thenReturn(meta);
		when(meta.getColumnCount()).thenReturn(1);
		when(meta.getColumnLabel(1)).thenReturn("name");
		when(result.next()).thenReturn(true, false);
		when(result.getObject(1)).thenReturn("red apple");

		List<String> generated = new ArrayList<>();
		String response = adapter.executeDsl(dsl(steps), "test", DslExecutionMode.OPTIMIZED, generated);
		JSONObject answer = JSONArray.parseArray(response).getJSONObject(0);
		assertEquals("red apple", answer.getJSONArray("answer").getJSONObject(0).getString("name"));
		assertEquals(generated, answer.getJSONArray("mqls"));
	}

	private static String dsl(JSONArray steps) {
		return JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", steps))).toJSONString();
	}

	private static JSONObject step(String className, String variable, String saveTable) {
		JSONObject object = JSONObject.of("idx", 0, "class", className, "variable", variable);
		JSONObject output = JSONObject.of("fields", JSONArray.of(JSONObject.of(
				"variable", variable, "field", "name", "as", "name")), "to_user", saveTable == null);
		if (saveTable != null) {
			output.put("save_table", saveTable);
		}
		return JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(
				JSONObject.of("objects", JSONArray.of(object)))), "output", output);
	}

	private static void setOutputClauses(JSONObject step, String variable) {
		JSONObject output = step.getJSONObject("output");
		output.put("group_by", grouping(variable));
		output.put("sort", sort(variable));
		output.put("limit", JSONObject.of("count", 5));
	}

	private static JSONObject grouping(String variable) {
		JSONObject groupBy = JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", variable, "field", "name")));
		groupBy.put("having", JSONArray.of(JSONObject.of(
				"variable", variable, "field", "name", "function", "count", "operator", ">", "value", 0)));
		return groupBy;
	}

	private static JSONObject sort(String variable) {
		return JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", variable, "field", "name", "order", "asc")));
	}
}
