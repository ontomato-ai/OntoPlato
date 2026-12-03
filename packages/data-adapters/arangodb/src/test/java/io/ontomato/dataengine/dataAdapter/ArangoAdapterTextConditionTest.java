package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * Verifies ArangoAdapter honors {@code conditions.text.fields} (never searching omitted/unauthorized
 * fields) and rejects unimplemented text options without a live ArangoDB server.
 */
class ArangoAdapterTextConditionTest {

	private static final Map<String, Object> RULE = Map.of("classDef", List.of(Map.of(
			"className", "person",
			"attrs", List.of(
					Map.of("name", "id", "type", "varchar", "primaryKey", true, "enable", true),
					Map.of("name", "name", "type", "varchar", "enable", true),
					Map.of("name", "bio", "type", "text", "enable", true)))),
			"relationship_rule", Map.of());

	private static String translateAql(ArangoAdapter adapter, JSONObject text) throws Exception {
		JSONObject dsl = JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(JSONObject.of(
						"idx", 0, "variable", "p", "class", "person",
						"conditions", JSONObject.of("text", text)))))),
				"output", JSONObject.of("to_user", true, "fields", JSONArray.of(
						JSONObject.of("variable", "p", "field", "id", "as", "id")))))));
		Method toAql = ArangoAdapter.class.getDeclaredMethod("toAql",
				JSONObject.class, Map.class, DslRowLimit.Tracker.class);
		toAql.setAccessible(true);
		try {
			Object aqlQuery = toAql.invoke(adapter, dsl, RULE, new DslRowLimit.Tracker());
			Field aqlField = aqlQuery.getClass().getDeclaredField("text");
			aqlField.setAccessible(true);
			return (String) aqlField.get(aqlQuery);
		} catch (InvocationTargetException e) {
			if (e.getCause() instanceof RuntimeException runtime) {
				throw runtime;
			}
			throw e;
		}
	}

	@Test
	void textConditionSearchesOnlyResolvedFieldsAndRejectsUnsupportedOptions() throws Exception {
		ArangoAdapter adapter = new ArangoAdapter(new DataAdapterConnection(), RULE);
		assertTrue(adapter.handlesTextCondition());
		assertFalse(adapter.supportsTimeseriesCondition());

		String aql = translateAql(adapter, JSONObject.of(
				"fields", JSONArray.of("bio"), "query", "Alice", "operator", "match", "boost", 1.0));
		assertTrue(aql.contains("p.bio"), aql);
		assertFalse(aql.contains("p.name"), "excluded field must not appear in AQL: " + aql);

		for (JSONObject badText : List.of(
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "operator", "phrase"),
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "operator", "fuzzy"),
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "boost", 2.0),
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "slop", 1),
				JSONObject.of("fields", new JSONArray(), "query", "Alice"))) {
			DslContractViolationException err = assertThrows(DslContractViolationException.class,
					() -> translateAql(adapter, badText));
			assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					err.getViolations().getFirst().getCode(), badText.toJSONString());
		}
	}
}
