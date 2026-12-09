package io.ontomato.dataengine.util;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONObject;

class DslUtilAdapterViewTest {

	private static final Map<String, Object> IMPLICIT_ID = Map.of(
			"name", "id", "showName", "id", "type", "varchar", "enable", true, "primaryKey", true);

	@Test
	void aClassWithoutADeclaredPrimaryKeyCarriesTheImplicitIdOnlyInTheAdapterView() {
		Map<String, Object> name = Map.of("name", "name", "type", "varchar");
		Map<String, Object> stored = JSONObject.of(
				"classDef", List.of(Map.of("className", "org", "attrs", List.of(name))),
				"relationship_rule", Map.of());
		String storedText = JSONObject.toJSONString(stored);

		Map<String, Object> view = DslUtil.adapterView(stored);

		assertEquals(List.of(name, IMPLICIT_ID), attrsOf(view, 0));
		assertEquals(IMPLICIT_ID, DslUtil.resolveAttribute(classDefOf(view, 0), "id"));
		assertSame(stored.get("relationship_rule"), view.get("relationship_rule"));
		assertEquals(storedText, JSONObject.toJSONString(stored));
	}

	@Test
	void declaredKeysAndADisabledIdAreHandedOverUnchanged() {
		Map<String, Object> declared = Map.of("className", "person", "attrs", List.of(
				Map.of("name", "code", "type", "varchar", "primaryKey", true)));
		Map<String, Object> declaredId = Map.of("className", "team", "attrs", List.of(
				Map.of("name", "id", "type", "int")));
		Map<String, Object> disabledId = Map.of("className", "site", "attrs", List.of(
				Map.of("name", "id", "type", "varchar", "enable", false)));

		Map<String, Object> view = DslUtil.adapterView(
				Map.of("classDef", List.of(declared, declaredId, disabledId)));

		assertSame(declared, classDefOf(view, 0));
		assertSame(declaredId, classDefOf(view, 1));
		assertSame(disabledId, classDefOf(view, 2));
	}

	@SuppressWarnings("unchecked")
	private static Map<String, Object> classDefOf(Map<String, Object> rule, int index) {
		return ((List<Map<String, Object>>) rule.get("classDef")).get(index);
	}

	@SuppressWarnings("unchecked")
	private static List<Map<String, Object>> attrsOf(Map<String, Object> rule, int index) {
		return (List<Map<String, Object>>) classDefOf(rule, index).get("attrs");
	}
}
