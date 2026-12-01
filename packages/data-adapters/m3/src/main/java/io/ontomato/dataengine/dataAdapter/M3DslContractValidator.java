package io.ontomato.dataengine.dataAdapter;

import java.util.List;
import java.util.Map;
import java.util.Set;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * The M3 adapter's share of the DSL execution contract: a shape this deployment cannot honor is
 * rejected here, with a located violation, instead of being forwarded to the DSL script and coming
 * back as an opaque database error that names neither the field nor the operator.
 *
 * <p>M3 is where the DSL comes from, so its renderer is not limited the way a SQL adapter's is. Every
 * operator the DSL defines was verified against the real server on varchar, int, date and timestamp
 * ({@code = != > >= < <= like not like in between is is not}), so there is no (operator, field type)
 * restriction to enforce. Two shapes are still rejected:</p>
 * <ul>
 *   <li>an operator outside the DSL's own set (e.g. {@code regexp}) — the server answers with a SQL
 *       syntax error;</li>
 *   <li>a leaf condition keyed by something other than {@code field}/{@code operator} (e.g.
 *       {@code {"name": {...}}}), which the DSL script renders as {@code WHERE "p". null}.</li>
 * </ul>
 *
 * <p>A {@code timeseries} condition is deliberately left alone: M3 renders it, and the construct's
 * bucket precondition is the central {@link DslGrammarValidator}'s call, not a deployment's.</p>
 */
final class M3DslContractValidator {

	/** The operators the DSL defines and a real M3 server was verified to render. */
	private static final Set<String> RENDERABLE_OPERATORS = Set.of(
			"=", "!=", ">", ">=", "<", "<=", "like", "not like", "in", "between", "is", "is not");

	/** The DSL's logical connectors: a node carrying one of these is a group, not a leaf condition. */
	private static final String[] LOGIC_KEYS = {"and", "or", "not"};

	private M3DslContractValidator() {
	}

	/** Validate every object condition of every step of one DSL question. */
	static void validate(JSONObject dsl, List<Map<String, Object>> classDefs) {
		JSONObject answer = dsl == null ? null : dsl.getJSONObject("answer");
		JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
		if (steps == null) {
			return;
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
				String patternPath = "steps[" + s + "].patterns[" + p + "]";
				JSONArray objects = pattern == null ? null : pattern.getJSONArray("objects");
				if (objects != null) {
					for (int o = 0; o < objects.size(); o++) {
						JSONObject object = objects.getJSONObject(o);
						JSONObject conditions = object == null ? null : object.getJSONObject("conditions");
						JSONObject properties = conditions == null ? null : conditions.getJSONObject("properties");
						String path = patternPath + ".objects[" + o + "].conditions.properties";
						check(properties, path, object == null ? null : object.getString("class"), classDefs);
					}
				}
				checkTraversal(pattern, patternPath);
			}
		}
	}

	/**
	 * A graph lookup is declared single-hop: M3 answers zero rows for an unbounded traversal
	 * ({@code *1..-1}), and this deployment does not claim multi-hop semantics. A lookup that asks for more
	 * than one hop is therefore rejected with a locator instead of being silently narrowed to one hop.
	 */
	private static void checkTraversal(JSONObject pattern, String patternPath) {
		if (pattern == null) {
			return;
		}
		for (String key : new String[] {"relationship", "relationships"}) {
			JSONArray relationships = pattern.getJSONArray(key);
			if (relationships == null) {
				continue;
			}
			for (int r = 0; r < relationships.size(); r++) {
				JSONObject relationship = relationships.getJSONObject(r);
				if (relationship == null) {
					continue;
				}
				Integer minHops = relationship.getInteger("min_hops");
				Integer maxHops = relationship.getInteger("max_hops");
				if ((minHops != null && minHops > 1) || (maxHops != null && maxHops > 1)) {
					throw new DslContractViolationException(
							DslContractViolationException.Code.UNSUPPORTED_JOIN_ARITY,
							patternPath + "." + key + "[" + r + "]",
							"traversal hops " + minHops + ".." + maxHops + " on '"
									+ relationship.getJSONArray("type") + "'; " + M3Adapter.class.getSimpleName()
									+ " supports single-hop relations only");
				}
			}
		}
	}

	/** Walk one properties node: a logic group recurses, a leaf must name a renderable field and operator. */
	private static void check(JSONObject condition, String path, String className,
			List<Map<String, Object>> classDefs) {
		if (condition == null) {
			return;
		}
		for (String key : LOGIC_KEYS) {
			JSONArray children = condition.getJSONArray(key);
			if (children == null) {
				continue;
			}
			for (int i = 0; i < children.size(); i++) {
				check(children.getJSONObject(i), path + "." + key + "[" + i + "]", className, classDefs);
			}
			return;
		}
		String field = condition.getString("field");
		String operator = condition.getString("operator");
		if (field == null || operator == null) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.INVALID_GRAMMAR, path,
					"a condition must be keyed by `field` and `operator`; " + condition.toJSONString()
							+ " is rendered by the DSL script as `\"p\". null`");
		}
		if (!RENDERABLE_OPERATORS.contains(operator)) {
			String type = attrType(classDefs, className, field);
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_OPERATOR_FOR_TYPE, path + "." + field,
					"operator '" + operator + "' on field '" + field + "'"
							+ (type == null ? "" : " of type '" + type + "'")
							+ " is not supported by " + M3Adapter.class.getSimpleName()
							+ "; the DSL defines " + RENDERABLE_OPERATORS);
		}
	}

	/** The declared type of {@code field} on {@code className}, or null when the class or attribute is unknown. */
	private static String attrType(List<Map<String, Object>> classDefs, String className, String field) {
		if (classDefs == null || className == null) {
			return null;
		}
		for (Map<String, Object> classDef : classDefs) {
			if (!className.equals(classDef.get("className"))) {
				continue;
			}
			Object attrs = classDef.get("attrs");
			if (!(attrs instanceof List)) {
				return null;
			}
			for (Object attr : (List<?>)attrs) {
				if (!(attr instanceof Map)) {
					continue;
				}
				Map<?, ?> attrDef = (Map<?, ?>)attr;
				if (field.equals(attrDef.get("name"))) {
					return (String)attrDef.get("type");
				}
			}
		}
		return null;
	}
}
