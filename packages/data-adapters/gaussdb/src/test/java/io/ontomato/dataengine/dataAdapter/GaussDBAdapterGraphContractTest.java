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

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

class GaussDBAdapterGraphContractTest {

	private final GaussDBAdapter adapter = new GaussDBAdapter(null, jsonRule());

	@Test
	void multipleRelationshipTypesAreRejected() {
		assertViolation(JSONArray.of("performed_by", "acts_on"), 1, 1);
	}

	@Test
	void wildcardRelationshipTypeIsRejected() {
		assertViolation(JSONArray.of("*"), 1, 1);
	}

	@Test
	void multiHopRangeIsRejected() {
		assertViolation(JSONArray.of("performed_by"), 1, 2);
	}

	@Test
	void propertyLikeAndTextRewriteSupportTextColumnsAndRejectTimeseries() throws Exception {
		List<String> sqls = new ArrayList<>();
		GaussDBAdapter capturing = new GaussDBAdapter(null, jsonRule()) {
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
								sqls.add((String) args[0]);
								return ps;
							}
							return null;
						});
			}
		};
		assertFalse(capturing.handlesTextCondition());
		assertFalse(capturing.supportsTimeseriesCondition());

		DslAdapterExecution.execute(capturing,
				singlePersonDsl(JSONObject.of("properties",
						JSONObject.of("field", "bio", "operator", "like", "value", "%needle%"))),
				"gauss", DslExecutionMode.RAW, new ArrayList<>());
		DslAdapterExecution.execute(capturing,
				singlePersonDsl(JSONObject.of("properties",
						JSONObject.of("field", "bio", "operator", "like", "value", "%50!%%", "escape", "!"))),
				"gauss", DslExecutionMode.RAW, new ArrayList<>());
		DslAdapterExecution.execute(capturing,
				singlePersonDsl(JSONObject.of("text",
						JSONObject.of("fields", JSONArray.of("id", "bio"), "query", "target"))),
				"gauss", DslExecutionMode.RAW, new ArrayList<>());

		assertEquals(3, sqls.size());
		assertTrue(sqls.get(0).contains("\"s\".\"bio\" like '%needle%'"), sqls.get(0));
		assertTrue(sqls.get(1).contains("\"s\".\"bio\" like '%50!%%' escape '!'"), sqls.get(1));
		assertTrue(sqls.get(2).contains("\"s\".\"id\" like '%target%'")
				&& sqls.get(2).contains("\"s\".\"bio\" like '%target%'"), sqls.get(2));

		assertThrows(DslContractViolationException.class,
				() -> DslAdapterExecution.execute(capturing,
						singlePersonDsl(JSONObject.of("timeseries", JSONObject.of("properties",
								JSONObject.of("and", JSONArray.of(JSONObject.of("field", "m")))))),
						"gauss", DslExecutionMode.RAW, new ArrayList<>()));
	}

	private String singlePersonDsl(JSONObject conditions) {
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(
						JSONObject.of("class", "person", "variable", "s", "idx", 0, "conditions", conditions))))),
				"output", JSONObject.of("to_user", true, "fields", JSONArray.of(
						JSONObject.of("variable", "s", "field", "id", "as", "id"))));
		return JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)))).toJSONString();
	}

	private void assertViolation(JSONArray types, int minHops, int maxHops) {
		DslContractViolationException error = assertThrows(DslContractViolationException.class,
				() -> adapter.executeDsl(JSONArray.of(dsl(types, minHops, maxHops)).toJSONString(),
						"gauss-contract", DslExecutionMode.RAW, new ArrayList<>()));
		assertTrue(error.getViolations().stream().anyMatch(
				v -> v.getCode() == DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT
						&& v.getDslPath() != null
						&& !v.getDslPath().isBlank()), error.getMessage());
	}

	private JSONObject dsl(JSONArray types, int minHops, int maxHops) {
		JSONObject relationship = JSONObject.of(
				"from", 0,
				"to", 1,
				"type", types,
				"min_hops", minHops,
				"max_hops", maxHops);
		JSONObject pattern = JSONObject.of(
				"objects", JSONArray.of(
						JSONObject.of("class", "person", "variable", "s", "idx", 0),
						JSONObject.of("class", "org", "variable", "t", "idx", 1)),
				"relationship", JSONArray.of(relationship));
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(pattern)),
				"output", JSONObject.of("fields", new JSONArray()));
		return JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)));
	}

	private JSONObject jsonRule() {
		JSONObject person = JSONObject.of(
				"className", "person",
				"attrs", JSONArray.of(
						JSONObject.of("name", "id", "type", "varchar", "primaryKey", true),
						JSONObject.of("name", "bio", "type", "text")));
		JSONObject org = JSONObject.of(
				"className", "org",
				"attrs", JSONArray.of(JSONObject.of("name", "id", "type", "varchar", "primaryKey", true)));
		JSONObject relationship = JSONObject.of(
				"fromclass", "person",
				"toclass", "org",
				"fromField", "org_id",
				"toField", "id");
		return JSONObject.of(
				"classDef", JSONArray.of(person, org),
				"relationship_rule", JSONObject.of("performed_by", relationship));
	}
}
