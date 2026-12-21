package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.lang.reflect.Proxy;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

class TDengineSqlRenderingTest {

	private static Map<String, Object> jsonRule() {
		return Map.of(
				"classDef", List.of(Map.of(
						"className", "article",
						"attrs", List.of(
								Map.of("name", "id", "type", "varchar", "primaryKey", true, "enable", true),
								Map.of("name", "title", "type", "varchar", "enable", true),
								Map.of("name", "body", "type", "text", "enable", true),
								Map.of("name", "published_at", "type", "timestamp", "enable", true)))),
				"relationship_rule", Map.of());
	}

	private static TDengineAdapter capturingAdapter(List<String> sqls) {
		return new TDengineAdapter(new DataAdapterConnection(), jsonRule()) {
			@Override
			public Connection openConnection() {
				ResultSetMetaData meta = (ResultSetMetaData) Proxy.newProxyInstance(
						ResultSetMetaData.class.getClassLoader(),
						new Class<?>[] { ResultSetMetaData.class },
						(proxy, method, args) -> "getColumnCount".equals(method.getName()) ? 0 : null);
				ResultSet rows = (ResultSet) Proxy.newProxyInstance(
						ResultSet.class.getClassLoader(),
						new Class<?>[] { ResultSet.class },
						(proxy, method, args) -> switch (method.getName()) {
							case "getMetaData" -> meta;
							case "next" -> false;
							default -> null;
						});
				Statement statement = (Statement) Proxy.newProxyInstance(
						Statement.class.getClassLoader(),
						new Class<?>[] { Statement.class },
						(proxy, method, args) -> {
							if ("executeQuery".equals(method.getName())) {
								sqls.add((String) args[0]);
								return rows;
							}
							return null;
						});
				return (Connection) Proxy.newProxyInstance(
						Connection.class.getClassLoader(),
						new Class<?>[] { Connection.class },
						(proxy, method, args) -> "createStatement".equals(method.getName()) ? statement : null);
			}
		};
	}

	private static String dsl(JSONObject conditions) {
		JSONObject object = JSONObject.of(
				"idx", 0,
				"variable", "a",
				"class", "article",
				"conditions", conditions);
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
				"output", JSONObject.of(
						"to_user", true,
						"fields", JSONArray.of(
								JSONObject.of("variable", "a", "field", "id", "as", "id"),
								JSONObject.of("variable", "a", "field", "title", "as", "title")),
						"sort", JSONObject.of("fields", JSONArray.of(
								JSONObject.of("variable", "a", "field", "published_at", "order", "desc"))),
						"limit", JSONObject.of("offset", 2, "count", 5)));
		return JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)))).toJSONString();
	}

	@Test
	void rendersBacktickIdentifiersOrderingAndTdengineLimitOffsetSyntax() throws Exception {
		List<String> sqls = new ArrayList<>();
		TDengineAdapter adapter = capturingAdapter(sqls);

		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("properties", JSONObject.of(
						"field", "title", "operator", "=", "value", "a'b\\c"))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());

		assertEquals(1, sqls.size());
		String sql = sqls.get(0);
		assertTrue(sql.contains("select\n    `a`.`id` as `id`"), sql);
		assertTrue(sql.contains("from\n    `article` as `a`"), sql);
		assertTrue(sql.contains("`a`.`title` = 'a\\'b\\\\c'"), sql);
		assertTrue(sql.contains("order by\n    `a`.`published_at` desc"), sql);
		assertTrue(sql.endsWith("limit 5 offset 2"), sql);
	}

	@Test
	void propertyLikeAndEscapedLikeUseTdengineBackslashEscapes() throws Exception {
		List<String> sqls = new ArrayList<>();
		TDengineAdapter adapter = capturingAdapter(sqls);

		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("properties", JSONObject.of(
						"field", "body", "operator", "like", "value", "%needle%"))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());
		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("properties", JSONObject.of(
						"field", "body", "operator", "not like", "value", "%skip%"))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());
		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("properties", JSONObject.of(
						"field", "body", "operator", "like", "value", "%50!%%", "escape", "!"))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());

		assertEquals(3, sqls.size());
		assertTrue(sqls.get(0).contains("`a`.`body` like '%needle%'"), sqls.get(0));
		assertTrue(sqls.get(1).contains("`a`.`body` not like '%skip%'"), sqls.get(1));
		assertTrue(sqls.get(2).contains("`a`.`body` like '%50\\%%'"), sqls.get(2));
	}

	@Test
	void textConditionRewritesAcrossAuthorizedColumnsAndRejectsTimeseriesWithoutDroppingIt() throws Exception {
		List<String> sqls = new ArrayList<>();
		TDengineAdapter adapter = capturingAdapter(sqls);
		assertFalse(adapter.handlesTextCondition());
		assertFalse(adapter.supportsTimeseriesCondition());

		DslAdapterExecution.execute(adapter,
				dsl(JSONObject.of("text", JSONObject.of(
						"fields", JSONArray.of("title", "body"),
						"query", "target",
						"operator", "match",
						"boost", 1.0))),
				"s1", DslExecutionMode.RAW, new ArrayList<>());

		assertEquals(1, sqls.size());
		assertTrue(sqls.get(0).contains("`a`.`title` like '%target%'"), sqls.get(0));
		assertTrue(sqls.get(0).contains("`a`.`body` like '%target%'"), sqls.get(0));

		DslContractViolationException error = assertThrows(DslContractViolationException.class,
				() -> DslAdapterExecution.execute(adapter,
						dsl(JSONObject.of("timeseries", JSONObject.of(
								"properties", JSONObject.of("and", JSONArray.of(
										JSONObject.of("field", "metric")))))),
						"s1", DslExecutionMode.RAW, new ArrayList<>()));
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
				error.getViolations().getFirst().getCode());
	}
}
