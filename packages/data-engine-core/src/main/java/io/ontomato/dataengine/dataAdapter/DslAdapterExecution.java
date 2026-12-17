package io.ontomato.dataengine.dataAdapter;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;

/**
 * Single convergence point for executing a DSL against a concrete {@link DataAdapter}.
 *
 * <p>Enforces adapter-declared capabilities once per leaf adapter before {@link DataAdapter#executeDsl}:
 * rejects {@code conditions.timeseries} when {@link DataAdapter#supportsTimeseriesCondition()} is
 * {@code false}, and rewrites {@code conditions.text} into an {@code or} of {@code like} property
 * conditions over its resolved {@code fields} when {@link DataAdapter#handlesTextCondition()} is
 * {@code false}. A {@link MultiDataSourceAdapter} defers this check until it routes each DSL element
 * to its leaf delegate, so every element is checked and rewritten at most once.</p>
 */
public final class DslAdapterExecution {

	private static final Set<String> TEXT_KEYS = Set.of("fields", "query", "operator", "boost");

	private DslAdapterExecution() {
	}

	/**
	 * Enforce adapter capabilities, rewrite {@code conditions.text} when the adapter does not handle
	 * it natively, and delegate to {@link DataAdapter#executeDsl}.
	 */
	public static String execute(DataAdapter adapter, String queryJson, String sessionId,
			DslExecutionMode mode, List<String> generatedMqls) throws Exception {
		return execute(adapter, queryJson, sessionId, mode, generatedMqls, null);
	}

	/**
	 * Enforce adapter capabilities, resolve any single authorized upstream credential only at the
	 * concrete leaf adapter after routing, and delegate to {@link DataAdapter#executeDsl}.
	 */
	public static String execute(DataAdapter adapter, String queryJson, String sessionId,
			DslExecutionMode mode, List<String> generatedMqls, AdapterQueryContext queryContext) throws Exception {
		if (adapter instanceof MultiDataSourceAdapter multi) {
			return multi.executeDsl(queryJson, sessionId, mode, generatedMqls, queryContext);
		}
		if (adapter instanceof EpistemeRoutingAdapter episteme) {
			return episteme.executeDsl(queryJson, sessionId, mode, generatedMqls, queryContext);
		}
		String prepared = prepare(adapter, queryJson);
		if (queryContext == null) {
			return adapter.executeDsl(prepared, sessionId, mode, generatedMqls);
		}
		DataAdapterExecutionContext leafContext = queryContext.resolveForLeaf(adapter);
		return adapter.executeDsl(prepared, sessionId, mode, generatedMqls, leafContext);
	}

	/**
	 * Prepare a serialized DSL array for a single leaf {@link DataAdapter} without running it.
	 */
	public static String prepare(DataAdapter adapter, String queryJson) {
		if (queryJson == null || queryJson.isBlank()) {
			return queryJson;
		}
		JSONArray elements = JSON.parseArray(queryJson);
		if (elements == null || elements.isEmpty()) {
			return queryJson;
		}
		boolean mutated = false;
		for (int e = 0; e < elements.size(); e++) {
			JSONObject element = elements.getJSONObject(e);
			if (element == null) {
				continue;
			}
			JSONObject answer = element.getJSONObject("answer");
			JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
			if (steps == null) {
				continue;
			}
			for (int s = 0; s < steps.size(); s++) {
				JSONObject step = steps.getJSONObject(s);
				JSONObject graph = step == null ? null : step.getJSONObject("graph");
				JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
				if (patterns == null) {
					continue;
				}
				for (int p = 0; p < patterns.size(); p++) {
					JSONObject pattern = patterns.getJSONObject(p);
					JSONArray objects = pattern == null ? null : pattern.getJSONArray("objects");
					if (objects == null) {
						continue;
					}
					for (int o = 0; o < objects.size(); o++) {
						JSONObject object = objects.getJSONObject(o);
						JSONObject conditions = object == null ? null : object.getJSONObject("conditions");
						if (conditions == null || conditions.isEmpty()) {
							continue;
						}
						String condPath = "steps[" + s + "].patterns[" + p + "].objects[" + o + "].conditions";
						if (hasPresentCondition(conditions.get("timeseries")) && !adapter.supportsTimeseriesCondition()) {
							throw new DslContractViolationException(
									DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
									condPath + ".timeseries",
									"the timeseries condition is not implemented by " + adapter.getClass().getSimpleName());
						}
						Object rawText = conditions.get("text");
						if (rawText == null) {
							continue;
						}
						if (rawText instanceof Map<?, ?> textMap && textMap.isEmpty()) {
							conditions.remove("text");
							mutated = true;
							continue;
						}
						if (!adapter.handlesTextCondition()) {
							rewriteTextToLike(conditions, rawText, condPath + ".text", adapter.getClass().getSimpleName());
							mutated = true;
						}
					}
				}
			}
		}
		return mutated ? elements.toJSONString(Feature.WriteMapNullValue) : queryJson;
	}

	/**
	 * Validate {@code conditions.text} options and return its deduplicated non-empty {@code fields}.
	 *
	 * <p>Only {@code operator: "match"} (or omitted) and {@code boost: 1.0} (or omitted) are accepted;
	 * any unknown key, unsupported operator, non-default boost, or missing resolved fields fails with
	 * a located {@link DslContractViolationException}.</p>
	 */
	public static List<String> requireSupportedTextFields(Object rawText, String path, String adapterName) {
		if (!(rawText instanceof Map<?, ?> textMap)) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.INVALID_GRAMMAR,
					path,
					"`conditions.text` must be an object with `query` and `fields`");
		}
		for (Object rawKey : textMap.keySet()) {
			String key = String.valueOf(rawKey);
			if (!TEXT_KEYS.contains(key)) {
				throw new DslContractViolationException(
						DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
						path + "." + key,
						"text condition option '" + key + "' is not supported by " + adapterName);
			}
		}
		Object rawQuery = textMap.get("query");
		if (!(rawQuery instanceof String query) || query.isBlank()) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.INVALID_GRAMMAR,
					path + ".query",
					"`conditions.text` requires a non-empty string `query`");
		}
		Object rawOperator = textMap.get("operator");
		if (rawOperator != null && !"match".equals(rawOperator)) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					path + ".operator",
					"text operator '" + rawOperator + "' is not supported by " + adapterName
							+ "; only 'match' is supported");
		}
		Object rawBoost = textMap.get("boost");
		if (rawBoost != null) {
			if (!(rawBoost instanceof Number num) || !Double.isFinite(num.doubleValue())
					|| Double.compare(num.doubleValue(), 1.0d) != 0) {
				throw new DslContractViolationException(
						DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
						path + ".boost",
						"text boost '" + rawBoost + "' is not supported by " + adapterName
								+ "; only 1.0 is supported");
			}
		}
		Object rawFields = textMap.get("fields");
		if (rawFields == null) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					path + ".fields",
					"the text query requires at least one resolved varchar or text field");
		}
		if (!(rawFields instanceof List<?> fieldList)) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.INVALID_GRAMMAR,
					path + ".fields",
					"`conditions.text.fields` must be an array of field names");
		}
		Set<String> resolved = new LinkedHashSet<>();
		for (int i = 0; i < fieldList.size(); i++) {
			Object item = fieldList.get(i);
			if (!(item instanceof String field) || field.isBlank()) {
				throw new DslContractViolationException(
						DslContractViolationException.Code.INVALID_GRAMMAR,
						path + ".fields[" + i + "]",
						"`conditions.text.fields` entries must be non-empty strings");
			}
			resolved.add(field);
		}
		if (resolved.isEmpty()) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					path + ".fields",
					"the text query requires at least one resolved varchar or text field");
		}
		return new ArrayList<>(resolved);
	}

	private static void rewriteTextToLike(JSONObject conditions, Object rawText, String path, String adapterName) {
		List<String> fields = requireSupportedTextFields(rawText, path, adapterName);
		String trimmed = ((Map<?, ?>) rawText).get("query").toString().trim();
		String pattern = (!trimmed.startsWith("%") && !trimmed.endsWith("%")) ? "%" + trimmed + "%" : trimmed;

		JSONObject textPredicate;
		if (fields.size() == 1) {
			textPredicate = JSONObject.of("field", fields.get(0), "operator", "like", "value", pattern);
		} else {
			JSONArray clauses = new JSONArray();
			for (String field : fields) {
				clauses.add(JSONObject.of("field", field, "operator", "like", "value", pattern));
			}
			textPredicate = JSONObject.of("operator", "logic", "or", clauses);
		}

		JSONObject existingProperties = conditions.getJSONObject("properties");
		if (existingProperties == null || existingProperties.isEmpty()) {
			conditions.put("properties", textPredicate);
		} else {
			conditions.put("properties",
					JSONObject.of("operator", "logic", "and", JSONArray.of(existingProperties, textPredicate)));
		}
		conditions.remove("text");
	}

	private static boolean hasPresentCondition(Object raw) {
		if (raw == null) {
			return false;
		}
		return !(raw instanceof Map<?, ?> map && map.isEmpty());
	}
}
