package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.bson.Document;
import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * Verifies MongoAdapter honors {@code conditions.text.fields} (never searching omitted/unauthorized
 * fields) and rejects unimplemented text options without a live MongoDB server.
 */
class MongoAdapterTextConditionTest {

	private static Document buildConditions(MongoAdapter adapter, JSONObject conditions) throws Exception {
		Method method = MongoAdapter.class.getDeclaredMethod("conditions",
				JSONObject.class, Map.class, Set.class, String.class, String.class);
		method.setAccessible(true);
		try {
			return (Document) method.invoke(adapter, conditions,
					Map.of("id", "varchar", "name", "varchar", "bio", "text", "age", "int"),
					Set.of("id", "name", "bio", "age"),
					"", "steps[0].graph.patterns[0].objects[0].conditions");
		} catch (InvocationTargetException e) {
			if (e.getCause() instanceof RuntimeException runtime) {
				throw runtime;
			}
			throw e;
		}
	}

	@Test
	void textConditionSearchesOnlyResolvedFieldsAndRejectsUnsupportedOptions() throws Exception {
		MongoAdapter adapter = new MongoAdapter(new DataAdapterConnection(), Map.of());
		assertTrue(adapter.handlesTextCondition());
		assertFalse(adapter.supportsTimeseriesCondition());

		Document filter = buildConditions(adapter, JSONObject.of("text", JSONObject.of(
				"fields", JSONArray.of("bio"), "query", "Alice", "operator", "match", "boost", 1.0)));
		String json = filter.toJson();
		assertTrue(json.contains("\"bio\""), json);
		assertFalse(json.contains("\"name\""), "excluded field must not appear in Mongo filter: " + json);

		for (JSONObject badText : List.of(
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "operator", "phrase"),
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "operator", "fuzzy"),
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "boost", 2.0),
				JSONObject.of("fields", JSONArray.of("bio"), "query", "Alice", "slop", 1),
				JSONObject.of("fields", new JSONArray(), "query", "Alice"))) {
			DslContractViolationException err = assertThrows(DslContractViolationException.class,
					() -> buildConditions(adapter, JSONObject.of("text", badText)));
			assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					err.getViolations().getFirst().getCode(), badText.toJSONString());
		}
	}
}
