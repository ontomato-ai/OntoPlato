package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.lang.reflect.Proxy;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * Verifies SQL Server text-column {@code like}, {@code conditions.text} rewrite via
 * {@link DslAdapterExecution}, and {@code conditions.timeseries} rejection without a live container.
 */
class SqlServerTextConditionTest {

	private static Map<String, Object> jsonRule() {
		return Map.of("classDef", List.of(Map.of(
				"className", "article",
				"attrs", List.of(
						Map.of("name", "id", "type", "varchar", "primaryKey", true, "enable", true),
						Map.of("name", "title", "type", "varchar", "enable", true),
						Map.of("name", "body", "type", "text", "enable", true)))),
				"relationship_rule", Map.of());
	}

	private static SqlServerAdapter capturingAdapter(List<String> executedSqls) {
		return new SqlServerAdapter(new DataAdapterConnection(), jsonRule()) {
			@Override
			public Connection openConnection() {
				ResultSetMetaData meta = (ResultSetMetaData) Proxy.newProxyInstance(
						ResultSetMetaData.class.getClassLoader(),
						new Class<?>[] { ResultSetMetaData.class },
						(proxy, method, args) -> "getColumnCount".equals(method.getName()) ? 0 : null);
				ResultSet rs = (ResultSet) Proxy.newProxyInstance(
						ResultSet.class.getClassLoader(),
						new Class<?>[] { ResultSet.class },
						(proxy, method, args) -> switch (method.getName()) {
							case "getMetaData" -> meta;
							case "next" -> false;
							default -> null;
						});
				PreparedStatement ps = (PreparedStatement) Proxy.newProxyInstance(
						PreparedStatement.class.getClassLoader(),
						new Class<?>[] { PreparedStatement.class },
						(proxy, method, args) -> "executeQuery".equals(method.getName()) ? rs : null);
				return (Connection) Proxy.newProxyInstance(
						Connection.class.getClassLoader(),
						new Class<?>[] { Connection.class },
						(proxy, method, args) -> {
							if ("prepareStatement".equals(method.getName())) {
								executedSqls.add((String) args[0]);
								return ps;
							}
							return null;
						});
			}
		};
	}

	private static String dsl(JSONObject conditions) {
		JSONObject object = JSONObject.of("idx", 0, "variable", "a", "class", "article", "conditions", conditions);
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
				"output", JSONObject.of("to_user", true,
						"fields", JSONArray.of(
								JSONObject.of("variable", "a", "field", "id", "as", "id"),
								JSONObject.of("variable", "a", "field", "title", "as", "title"))));
		return JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)))).toJSONString();
	}

	@Test
	void propertyLikeAndTextRewriteSupportTextColumns() throws Exception {
		List<String> sqls = new ArrayList<>();
		SqlServerAdapter adapter = capturingAdapter(sqls);
		assertFalse(adapter.handlesTextCondition());
		assertFalse(adapter.supportsTimeseriesCondition());

		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("properties", JSONObject.of("field", "body", "operator", "like", "value", "%needle%"))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());
		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("properties", JSONObject.of("field", "body", "operator", "like", "value", "%50!%%", "escape", "!"))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());
		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("text", JSONObject.of("fields", JSONArray.of("title", "body"), "query", "target"))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());

		assertEquals(3, sqls.size());
		assertTrue(sqls.get(0).contains("[a].[body] like '%needle%'"), sqls.get(0));
		assertTrue(sqls.get(1).contains("[a].[body] like '%50!%%' escape '!'"), sqls.get(1));
		assertTrue(sqls.get(2).contains("[a].[title] like '%target%'")
				&& sqls.get(2).contains("[a].[body] like '%target%'"), sqls.get(2));

		assertThrows(DslContractViolationException.class,
				() -> DslAdapterExecution.execute(adapter,
						dsl(JSONObject.of("timeseries", JSONObject.of("properties", JSONObject.of("and",
								JSONArray.of(JSONObject.of("field", "m")))))),
						"s1", DslExecutionMode.RAW, new ArrayList<>()));
	}
}
