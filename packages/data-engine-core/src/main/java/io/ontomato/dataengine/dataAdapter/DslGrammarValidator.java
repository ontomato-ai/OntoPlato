package io.ontomato.dataengine.dataAdapter;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;

/**
 * The DSL-layer grammar gate: checks only what can be judged without a data source.
 *
 * <p>A contradiction such as a duplicate object index or a {@code timeseries} condition on a
 * non-bucket attribute is rejected here with
 * {@link DslContractViolationException.Code#INVALID_GRAMMAR} before any adapter is asked to render it.</p>
 *
 * <p>Anything a deployment <em>cannot</em> render stays an adapter-level concern
 * ({@link DslContractViolationException.Code#UNSUPPORTED_CONSTRUCT}): this gate never decides what a
 * data source supports, so the adapter-blind planner still only needs to retry with a supported shape.
 * Both codes share one failure channel, so ABC, the legacy pipeline and MCP all pass the same door.</p>
 */
public final class DslGrammarValidator {

	private static final String MULTIPLE_OBJECT_CALCULATION =
			"A step with two or more objects must not aggregate, group or deduplicate. "
			+ "Join the objects and save the detail rows to a temporary table in the first step, then read that table and calculate in the second step.";

	/** Resources a vector query returns when it names no {@code topK}. */
	public static final int VECTOR_TOP_K_DEFAULT = 20;

	/** The most resources one vector query may ask for. */
	public static final int VECTOR_TOP_K_MAX = 50;

	private DslGrammarValidator() {
	}

	private record Grain(String className, String keyField) {
	}

	private record FieldLineage(Set<Grain> repeatedAt, Set<Grain> identifies) {
		private static final FieldLineage EMPTY = new FieldLineage(Set.of(), Set.of());
	}

	/**
	 * The {@code topK} of a vector query item (a {@code conditions.vector} entry or an output field
	 * with {@code query}), or the default when absent. {@link #validate} has already rejected any
	 * value outside 1..{@value #VECTOR_TOP_K_MAX}.
	 */
	public static int vectorTopK(JSONObject item) {
		Integer topK = item.getInteger("topK");
		return topK == null ? VECTOR_TOP_K_DEFAULT : topK;
	}

	private static void checkTopK(JSONObject item, String path) {
		Object value = item == null ? null : item.get("topK");
		if (value == null) {
			return;
		}
		if (!(value instanceof Integer || value instanceof Long) || ((Number) value).longValue() < 1
				|| ((Number) value).longValue() > VECTOR_TOP_K_MAX) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.INVALID_GRAMMAR,
					path + ".topK",
					"topK of a vector query must be an integer from 1 to " + VECTOR_TOP_K_MAX + ", got " + value);
		}
	}

	/**
	 * Validate one normalized DSL against the domain's class definitions.
	 *
	 * @throws DslContractViolationException when the DSL contradicts itself (e.g. {@code timeseries}
	 *         on a non-bucket attribute)
	 */
	public static void validate(JSONObject dsl, List<Map<String, Object>> classDefs) {
		validate(dsl, classDefs, Map.of());
	}

	/**
	 * Validate a normalized DSL against its classes and relationship rules. The relationship-aware
	 * overload tracks fields projected from the unique end of a proven one-to-many foreign-key join,
	 * so a later temporary-table aggregate cannot count one source row once per matching row.
	 */
	public static void validate(JSONObject dsl, List<Map<String, Object>> classDefs,
			Map<String, ?> relationshipRules) {
		if (dsl == null || dsl.getJSONObject("answer") == null) {
			return;
		}
		JSONArray steps = dsl.getJSONObject("answer").getJSONArray("steps");
		if (steps == null) {
			return;
		}
		Map<String, Integer> temporaryTables = new HashMap<>();
		Map<String, Map<String, FieldLineage>> temporaryLineage = new HashMap<>();
		for (int s = 0; s < steps.size(); s++) {
			JSONObject step = steps.getJSONObject(s);
			checkOutputFields(step, s);
			checkOutputTopK(step, "steps[" + s + "].output.fields");
			checkStepObjects(step, s, classDefs, temporaryTables);
			Map<String, Set<Grain>> expandedVariables = expandedVariables(step, classDefs, relationshipRules);
			Map<String, FieldLineage> outputLineage = checkJoinGrain(step, s,
					temporaryLineage, expandedVariables);
			rememberTemporaryTable(step, s, temporaryTables);
			rememberTemporaryLineage(step, outputLineage, temporaryLineage);
		}
	}

	private static void rememberTemporaryLineage(JSONObject step, Map<String, FieldLineage> outputLineage,
			Map<String, Map<String, FieldLineage>> temporaryLineage) {
		JSONObject output = step == null ? null : step.getJSONObject("output");
		String table = output == null ? null : output.getString("save_table");
		if (table != null) temporaryLineage.put(table, outputLineage);
	}

	private static Map<String, FieldLineage> checkJoinGrain(JSONObject step, int stepIndex,
			Map<String, Map<String, FieldLineage>> temporaryLineage,
			Map<String, Set<Grain>> expandedVariables) {
		JSONObject output = step == null ? null : step.getJSONObject("output");
		if (output == null) return Map.of();
		Map<String, String> variables = stepVariables(step);
		Map<String, FieldLineage> result = new HashMap<>();
		JSONArray fields = output.getJSONArray("fields");
		if (fields == null) return result;
		JSONObject groupBy = output.getJSONObject("group_by");
		Set<Grain> groupGrains = groupingGrains(groupBy, variables,
				temporaryLineage, expandedVariables);
		Set<Grain> groupingIdentity = groupingIdentity(groupBy, variables,
				temporaryLineage, expandedVariables);
		for (int i = 0; i < fields.size(); i++) {
			JSONObject field = fields.getJSONObject(i);
			if (field == null) continue;
			String path = "steps[" + stepIndex + "].output.fields[" + i + "]";
			String function = field.getString("function");
			boolean distinct = Boolean.TRUE.equals(field.getBoolean("distinct"));
			FieldLineage source = fieldLineage(field, variables, temporaryLineage, expandedVariables);
			if (hasText(function) && isDuplicateSensitiveAggregate(function) && !distinct) {
				for (Grain grain : source.repeatedAt()) {
					if (!groupGrains.contains(grain) || !groupingIdentity.contains(grain)) {
						throw invalid(path + ".function", "Aggregate `" + function + "` reads a field from "
								+ grain.className() + ", the unique end of a one-to-many foreign-key join. "
								+ "The temporary table repeats that value for matching rows; aggregate it at its source grain "
								+ "before joining, or group by that class's key before aggregating.");
					}
				}
			}
			if (hasText(function) || distinct) {
				result.put(field.getString("as"), FieldLineage.EMPTY);
			} else if (field.getString("expr") != null) {
				FieldLineage expression = expressionLineage(field.getString("expr"), variables,
						temporaryLineage, expandedVariables);
				result.put(field.getString("as"), groupedLineage(expression, groupGrains, groupingIdentity));
			} else {
				result.put(field.getString("as"), groupedLineage(source, groupGrains, groupingIdentity));
			}
		}
		checkHavingGrain(groupBy, stepIndex, variables, temporaryLineage, expandedVariables,
				groupGrains, groupingIdentity);
		return result;
	}

	private static void checkHavingGrain(JSONObject groupBy, int stepIndex, Map<String, String> variables,
			Map<String, Map<String, FieldLineage>> temporaryLineage, Map<String, Set<Grain>> expandedVariables,
			Set<Grain> groupGrains, Set<Grain> groupingIdentity) {
		JSONArray having = groupBy == null ? null : groupBy.getJSONArray("having");
		if (having == null) return;
		for (int i = 0; i < having.size(); i++) {
			JSONObject condition = having.getJSONObject(i);
			if (condition == null) continue;
			String function = condition.getString("function");
			if (!hasText(function) || !isDuplicateSensitiveAggregate(function)
					|| Boolean.TRUE.equals(condition.getBoolean("distinct"))) continue;
			JSONObject field = JSONObject.of("variable", condition.getString("variable"),
					"field", condition.getString("field"));
			FieldLineage source = fieldLineage(field, variables, temporaryLineage, expandedVariables);
			for (Grain grain : source.repeatedAt()) {
				if (!groupGrains.contains(grain) || !groupingIdentity.contains(grain)) {
					throw invalid("steps[" + stepIndex + "].output.group_by.having[" + i + "].function",
							"Aggregate `" + function + "` in HAVING reads a field from " + grain.className()
									+ ", the unique end of a one-to-many foreign-key join. Group by that class's key "
									+ "before applying the aggregate.");
				}
			}
		}
	}

	private static FieldLineage groupedLineage(FieldLineage source, Set<Grain> groupGrains,
			Set<Grain> groupingIdentity) {
		if (source.repeatedAt().isEmpty()) return source;
		Set<Grain> repeated = new HashSet<>(source.repeatedAt());
		repeated.removeIf(grain -> groupGrains.contains(grain) && groupingIdentity.contains(grain));
		return new FieldLineage(Set.copyOf(repeated), source.identifies());
	}

	private static Set<Grain> groupingGrains(JSONObject groupBy, Map<String, String> variables,
			Map<String, Map<String, FieldLineage>> temporaryLineage, Map<String, Set<Grain>> expandedVariables) {
		Set<Grain> result = null;
		JSONArray fields = groupBy == null ? null : groupBy.getJSONArray("fields");
		if (fields == null || fields.isEmpty()) return Set.of();
		for (Object value : fields) {
			JSONObject field = JSONObject.from(value);
			Set<Grain> grains = fieldLineage(field, variables, temporaryLineage, expandedVariables).repeatedAt();
			if (result == null) result = new HashSet<>(grains);
			else result.retainAll(grains);
		}
		return result == null ? Set.of() : result;
	}

	private static Set<Grain> groupingIdentity(JSONObject groupBy, Map<String, String> variables,
			Map<String, Map<String, FieldLineage>> temporaryLineage, Map<String, Set<Grain>> expandedVariables) {
		Set<Grain> result = new HashSet<>();
		JSONArray fields = groupBy == null ? null : groupBy.getJSONArray("fields");
		if (fields == null) return result;
		for (Object value : fields) {
			JSONObject field = JSONObject.from(value);
			result.addAll(fieldLineage(field, variables, temporaryLineage, expandedVariables).identifies());
		}
		return result;
	}

	private static FieldLineage expressionLineage(String expression, Map<String, String> variables,
			Map<String, Map<String, FieldLineage>> temporaryLineage, Map<String, Set<Grain>> expandedVariables) {
		Set<Grain> repeated = new HashSet<>();
		Matcher matcher = EXPR_REFERENCE.matcher(expression == null ? "" : expression);
		while (matcher.find()) {
			String reference = matcher.group();
			int separator = reference.indexOf('.');
			repeated.addAll(fieldLineage(JSONObject.of("variable", reference.substring(0, separator),
					"field", reference.substring(separator + 1)), variables, temporaryLineage,
					expandedVariables).repeatedAt());
		}
		return repeated.isEmpty() ? FieldLineage.EMPTY : new FieldLineage(Set.copyOf(repeated), Set.of());
	}

	private static FieldLineage fieldLineage(JSONObject field, Map<String, String> variables,
			Map<String, Map<String, FieldLineage>> temporaryLineage, Map<String, Set<Grain>> expandedVariables) {
		if (field == null) return FieldLineage.EMPTY;
		String variable = field.getString("variable"), name = field.getString("field");
		if (variable == null || name == null) return FieldLineage.EMPTY;
		String className = variables.get(variable);
		if (className != null && temporaryLineage.containsKey(className))
			return temporaryLineage.get(className).getOrDefault(name, FieldLineage.EMPTY);
		Set<Grain> repeated = expandedVariables.getOrDefault(variable, Set.of());
		if (repeated.isEmpty()) return FieldLineage.EMPTY;
		Set<Grain> identifies = new HashSet<>();
		for (Grain grain : repeated) if (grain.keyField().equals(name)) identifies.add(grain);
		return new FieldLineage(repeated, Set.copyOf(identifies));
	}

	private static Map<String, String> stepVariables(JSONObject step) {
		Map<String, String> variables = new HashMap<>();
		JSONObject graph = stepGraph(step);
		JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
		if (patterns == null) return variables;
		for (Object patternValue : patterns) {
			JSONObject pattern = JSONObject.from(patternValue);
			JSONArray objects = pattern.getJSONArray("objects");
			if (objects == null) continue;
			for (Object objectValue : objects) {
				JSONObject object = JSONObject.from(objectValue);
				if (object.getString("variable") != null && object.getString("class") != null)
					variables.put(object.getString("variable"), object.getString("class"));
			}
		}
		return variables;
	}

	private static boolean isDuplicateSensitiveAggregate(String function) {
		return !Set.of("MIN", "MAX").contains(function.trim().toUpperCase(java.util.Locale.ROOT));
	}

	private static Map<String, Set<Grain>> expandedVariables(JSONObject step,
			List<Map<String, Object>> classDefs, Map<String, ?> relationshipRules) {
		Map<String, Set<Grain>> result = new HashMap<>();
		if (relationshipRules == null || relationshipRules.isEmpty()) return result;
		JSONObject graph = stepGraph(step);
		JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
		if (patterns == null) return result;
		for (Object patternValue : patterns) {
			JSONObject pattern = JSONObject.from(patternValue);
			JSONArray objects = pattern.getJSONArray("objects"), relations = pattern.getJSONArray("relationship");
			if (objects == null || relations == null) continue;
			Map<Integer, JSONObject> byIndex = new HashMap<>();
			for (Object objectValue : objects) {
				JSONObject object = JSONObject.from(objectValue);
				Integer index = object.getInteger("idx");
				if (index != null) byIndex.put(index, object);
			}
			for (Object relationValue : relations) {
				JSONObject edge = JSONObject.from(relationValue);
				if (!directRelationship(edge)) continue;
				JSONObject from = byIndex.get(edge.getInteger("from")), to = byIndex.get(edge.getInteger("to"));
				if (from == null || to == null) continue;
				JSONArray types = edge.getJSONArray("type");
				if (types == null) continue;
				for (Object typeValue : types) {
					String type = String.valueOf(typeValue);
					if ("*".equals(type)) {
						for (var entry : relationshipRules.entrySet())
							addUniqueEndpoint(entry.getKey(), entry.getValue(), from, to, classDefs, result);
					} else {
						addUniqueEndpoint(type, relationshipRules.get(type), from, to, classDefs, result);
					}
				}
			}
		}
		return result;
	}

	private static boolean directRelationship(JSONObject edge) {
		// Multi-hop traversals do not expose enough endpoint grain here to prove which scalar is repeated.
		Integer minHops = edge.getInteger("min_hops"), maxHops = edge.getInteger("max_hops");
		return (minHops == null || minHops <= 1) && maxHops != null && maxHops == 1;
	}

	private static void addUniqueEndpoint(String name, Object definition, JSONObject from, JSONObject to,
			List<Map<String, Object>> classDefs, Map<String, Set<Grain>> result) {
		if (!(definition instanceof Map<?, ?>)) return;
		OntologyRelation relation;
		try {
			relation = OntologyRelation.of(name, definition, "relationship_rule[" + name + "]");
		} catch (DslContractViolationException ignored) {
			return;
		}
		if (!OntologyRelation.KIND_FK.equals(relation.kind())) return;
		boolean fromUnique = primaryKeyField(classDefs, relation.fromClass(), relation.fromField());
		boolean toUnique = primaryKeyField(classDefs, relation.toClass(), relation.toField());
		if (fromUnique == toUnique) return;
		boolean forward = relation.fromClass().equals(from.getString("class"))
				&& relation.toClass().equals(to.getString("class"));
		boolean reverse = relation.fromClass().equals(to.getString("class"))
				&& relation.toClass().equals(from.getString("class"));
		if (!forward && !reverse) return;
		JSONObject uniqueObject = (forward == fromUnique) ? from : to;
		String uniqueClass = fromUnique ? relation.fromClass() : relation.toClass();
		String keyField = fromUnique ? relation.fromField() : relation.toField();
		String variable = uniqueObject.getString("variable");
		if (variable != null)
			result.computeIfAbsent(variable, ignored -> new HashSet<>()).add(new Grain(uniqueClass, keyField));
	}

	private static boolean primaryKeyField(List<Map<String, Object>> classDefs, String className, String fieldName) {
		if (classDefs == null) return false;
		for (Map<String, Object> definition : classDefs) {
			if (!className.equals(definition.get("className")) || !(definition.get("attrs") instanceof List<?> attrs)) continue;
			boolean hasDeclaredKey = false;
			for (Object value : attrs) {
				if (!(value instanceof Map<?, ?> attr)) continue;
				Object enabled = attr.get("enable");
				if (Boolean.FALSE.equals(enabled)) continue;
				Object key = attr.get("primaryKey");
				boolean primary = Boolean.TRUE.equals(key)
						|| key instanceof String text && "true".equalsIgnoreCase(text.trim());
				if (primary) {
					hasDeclaredKey = true;
					if (fieldName.equals(attr.get("name"))) return true;
				}
			}
			return !hasDeclaredKey && "id".equals(fieldName);
		}
		return false;
	}

	private static void checkStepObjects(JSONObject step, int s, List<Map<String, Object>> classDefs,
			Map<String, Integer> temporaryTables) {
		JSONObject graph = stepGraph(step);
		if (graph == null) {
			return;
		}
		if (graph.containsKey("relationship")) {
			throw invalid("steps[" + s + "].graph.relationship",
					"Move relationship to graph.patterns[i].relationship in the same pattern as the objects it connects");
		}
		JSONArray patterns = graph.getJSONArray("patterns");
		if (patterns == null) {
			return;
		}
		for (int p = 0; p < patterns.size(); p++) {
			JSONObject pattern = patterns.getJSONObject(p);
			JSONArray objects = pattern == null ? null : pattern.getJSONArray("objects");
			if (objects == null) {
				continue;
			}
			Set<Integer> indices = new HashSet<>();
			for (int o = 0; o < objects.size(); o++) {
				JSONObject object = objects.getJSONObject(o);
				if (object == null) {
					continue;
				}
				String objectPath = "steps[" + s + "].patterns[" + p + "].objects[" + o + "]";
				Integer idx = object.getInteger("idx");
				if (idx != null && !indices.add(idx)) {
					throw invalid(objectPath + ".idx", "Object index " + idx + " is already used in this pattern");
				}
				Object rawConditions = object.get("conditions");
				if (rawConditions != null && !(rawConditions instanceof Map<?, ?>)) {
					throw invalid(objectPath + ".conditions",
							"`conditions` must be an object with keys `properties`, `timeseries`, `text` or `vector`"
									+ (rawConditions instanceof List<?> ? ", not an array" : "")
									+ "; put field filters under `conditions.properties` using `{\"field\":...,\"operator\":...,\"value\":...}` or `{\"operator\":\"logic\",\"and\":[...]}`");
				}
				JSONObject conditions = rawConditions == null ? null : asJsonObject(rawConditions);
				checkTemporaryTableConditions(object, conditions, temporaryTables, objectPath + ".conditions");
				checkConditionKeys(conditions, objectPath + ".conditions");
				if (conditions != null) {
					checkPropertiesCondition(conditions.get("properties"), objectPath + ".conditions.properties");
					checkVectorCondition(conditions.get("vector"), objectPath + ".conditions.vector");
					checkTextCondition(conditions.get("text"), objectPath + ".conditions.text");
					checkTimeseriesCondition(conditions.get("timeseries"), objectPath + ".conditions.timeseries",
							object.getString("class"), classDefs);
				}
			}
			checkPatternConnectivity(objects.size(), indices, pattern.getJSONArray("relationship"),
					"steps[" + s + "].graph.patterns[" + p + "].relationship");
		}
	}

	private static void checkPatternConnectivity(int objectCount, Set<Integer> indices, JSONArray relationships,
			String path) {
		if (objectCount < 2) {
			return;
		}

		Map<Integer, List<Integer>> neighbors = new HashMap<>();
		if (relationships != null) {
			for (int i = 0; i < relationships.size(); i++) {
				JSONObject relationship = relationships.getJSONObject(i);
				Integer from = relationship.getInteger("from");
				Integer to = relationship.getInteger("to");
				if (indices.contains(from) && indices.contains(to)) {
					neighbors.computeIfAbsent(from, ignored -> new ArrayList<>()).add(to);
					neighbors.computeIfAbsent(to, ignored -> new ArrayList<>()).add(from);
				}
			}
		}

		var pending = new ArrayDeque<Integer>();
		var reached = new HashSet<Integer>();
		indices.stream().findFirst().ifPresent(pending::add);
		while (!pending.isEmpty()) {
			Integer current = pending.removeFirst();
			if (reached.add(current)) {
				pending.addAll(neighbors.getOrDefault(current, List.of()));
			}
		}
		if (reached.size() != objectCount) {
			throw invalid(path, "The relationship list must connect all objects in this pattern into one whole. "
					+ "Connect them using declared relationships or query them in separate DSL queries");
		}
	}

	private static JSONObject stepGraph(JSONObject step) {
		return step == null ? null : step.getJSONObject("graph");
	}

	static boolean hasMultipleObjects(JSONObject step) {
		JSONObject graph = stepGraph(step);
		JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
		if (patterns == null) {
			return false;
		}
		int objects = 0;
		for (int i = 0; i < patterns.size(); i++) {
			JSONObject pattern = patterns.getJSONObject(i);
			JSONArray entries = pattern == null ? null : pattern.getJSONArray("objects");
			if (entries != null) {
				objects += entries.size();
				if (objects >= 2) {
					return true;
				}
			}
		}
		return false;
	}

	/** Remember the temporary table a step saves, so later steps can recognize objects that read it. */
	private static void rememberTemporaryTable(JSONObject step, int s, Map<String, Integer> temporaryTables) {
		JSONObject output = step == null ? null : step.getJSONObject("output");
		String table = output == null ? null : output.getString("save_table");
		if (table != null) temporaryTables.put(table, s);
	}

	/**
	 * An object that reads a temporary table takes no conditions: the DSL rules put object filters in the step
	 * that saves the table (product owner, 2026-10-10). Adapters do not translate them, so accepting one would
	 * silently drop the filter.
	 */
	private static void checkTemporaryTableConditions(JSONObject object, JSONObject conditions,
			Map<String, Integer> temporaryTables, String path) {
		Integer saved = object == null ? null : temporaryTables.get(object.getString("class"));
		if (saved == null || conditions == null || conditions.values().stream().allMatch(DslGrammarValidator::emptyCondition)) {
			return;
		}
		throw invalid(path, "`" + object.getString("class") + "` is the temporary table saved by steps[" + saved
				+ "]; an object that reads a temporary table takes no conditions. Filter the objects in steps[" + saved
				+ "] before it saves the table");
	}

	private static boolean emptyCondition(Object value) {
		return value == null || value instanceof Map<?, ?> map && map.isEmpty() || value instanceof List<?> list && list.isEmpty();
	}

	/** An output field that queries a vector attribute may carry a valid {@code topK}. */
	private static void checkOutputTopK(JSONObject step, String path) {
		JSONObject output = step == null ? null : step.getJSONObject("output");
		JSONArray fields = output == null ? null : output.getJSONArray("fields");
		if (fields == null) {
			return;
		}
		for (int i = 0; i < fields.size(); i++) {
			Object field = fields.get(i);
			if (field instanceof Map<?, ?>) {
				checkTopK(asJsonObject(field), path + "[" + i + "]");
			}
		}
	}

	private static void checkGroupBy(Object rawGroupBy, String path) {
		if (!(rawGroupBy instanceof Map<?, ?>)) {
			throw invalid(path, "`group_by` must be an object with `fields` and optional `having` array");
		}
		JSONObject groupBy = asJsonObject(rawGroupBy);
		Object rawHaving = groupBy.get("having");
		if (rawHaving == null) {
			return;
		}
		if (!(rawHaving instanceof List<?> havingList)) {
			throw invalid(path + ".having",
					"`group_by.having` must be an array of filter objects, not "
							+ (rawHaving instanceof Map<?, ?> ? "an object" : "a primitive"));
		}
		for (int i = 0; i < havingList.size(); i++) {
			Object item = havingList.get(i);
			String itemPath = path + ".having[" + i + "]";
			if (!(item instanceof Map<?, ?>)) {
				throw invalid(itemPath, "having condition must be an object with `field` and `operator`");
			}
			JSONObject cond = asJsonObject(item);
			if (!(cond.get("field") instanceof String field) || field.isBlank()) {
				throw invalid(itemPath, "having condition requires a non-empty `field`");
			}
			if (!(cond.get("operator") instanceof String op) || op.isBlank()) {
				throw invalid(itemPath, "having condition on `" + field + "` requires a non-empty `operator`");
			}
		}
	}

	private static final Pattern EXPR_NUMBER = Pattern
			.compile("(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?");
	private static final Pattern EXPR_STRING = Pattern.compile("'(?:''|[^'])*'");
	private static final Pattern EXPR_REFERENCE = Pattern
			.compile("[\\p{L}_][\\p{L}\\p{N}_]*\\.[\\p{L}_][\\p{L}\\p{N}_]*");
	private static final Pattern EXPR_WORD = Pattern.compile("[\\p{L}_][\\p{L}\\p{N}_]*");

	/**
	 * Output fields are the projection contract: either {@code variable}+{@code field}, or
	 * {@code expr} arithmetic after a temporary table. A missing key used to reach the adapter and
	 * fail as an unlocated null dereference, so reject the shape here with the exact field path.
	 */
	private static void checkOutputFields(JSONObject step, int stepIndex) {
		JSONObject output = step == null ? null : step.getJSONObject("output");
		if (output == null) {
			return;
		}
		String outputPath = "steps[" + stepIndex + "].output";
		boolean multipleObjects = hasMultipleObjects(step);
		if (output.get("having") != null) {
			throw invalid(outputPath + ".having",
					"`having` belongs inside `output.group_by.having` as an array of filter objects, not directly on `output`");
		}
		Object rawGroupBy = output.get("group_by");
		if (rawGroupBy != null) {
			if (multipleObjects) {
				throw invalid(outputPath + ".group_by", MULTIPLE_OBJECT_CALCULATION);
			}
			checkGroupBy(rawGroupBy, outputPath + ".group_by");
		}
		JSONArray fields = output.getJSONArray("fields");
		if (fields == null) {
			return;
		}
		for (int i = 0; i < fields.size(); i++) {
			JSONObject field = fields.getJSONObject(i);
			String path = outputPath + ".fields[" + i + "]";
			if (field == null) {
				throw invalid(path, "output field must be an object");
			}
			String alias = field.getString("as");
			if (alias == null || alias.isBlank()) {
				throw invalid(path + ".as", "output field requires a nonblank `as` alias");
			}
			if (multipleObjects && hasText(field.getString("function"))) {
				throw invalid(path + ".function", MULTIPLE_OBJECT_CALCULATION);
			}
			if (multipleObjects && Boolean.TRUE.equals(field.getBoolean("distinct"))) {
				throw invalid(path + ".distinct", MULTIPLE_OBJECT_CALCULATION);
			}
			if (field.get("conditions") != null && !(field.get("conditions") instanceof List<?>)) {
				throw invalid(path + ".conditions",
						"output field `conditions` must be an array of metric condition objects");
			}
			String expr = field.getString("expr");
			boolean variable = hasText(field.getString("variable"));
			boolean sourceField = hasText(field.getString("field"));
			if (expr != null) {
				if (variable || sourceField || field.getString("function") != null
						|| field.getBoolean("distinct") != null) {
					throw invalid(path,
							"`expr` cannot be combined with `variable`, `field`, `function` or `distinct`");
				}
				if (stepIndex == 0) {
					throw invalid(path + ".expr",
							"`expr` is only supported after a temporary table; use `variable` and `field` in the first step");
				}
				validateExpression(expr, path + ".expr");
			} else if (!variable || !sourceField) {
				throw invalid(path, "output field `" + alias
						+ "` requires `variable` and `field`, or a supported `expr`");
			}
		}
	}

	private static boolean hasText(String value) {
		return value != null && !value.isBlank();
	}

	/**
	 * {@code expr} is arithmetic over numeric fields and literals. It is not a SQL escape hatch:
	 * functions, CASE expressions and comparisons are rejected here with the field path.
	 */
	private static void validateExpression(String expression, String path) {
		try {
			List<String> tokens = expressionTokens(expression);
			int[] position = { 0 };
			parseExpression(tokens, position);
			if (position[0] != tokens.size()) {
				throw new IllegalArgumentException("unexpected token");
			}
		} catch (RuntimeException invalid) {
			throw invalid(path,
					"`expr` only supports arithmetic like `t.amount / t.total`; for aggregation use `variable` + `field` with `function` instead of SQL like `SUM(CASE ...)`");
		}
	}

	private static List<String> expressionTokens(String expression) {
		List<String> tokens = new ArrayList<>();
		int index = 0;
		while (index < expression.length()) {
			char c = expression.charAt(index);
			if (Character.isWhitespace(c)) {
				index++;
				continue;
			}
			Matcher matcher = EXPR_STRING.matcher(expression);
			matcher.region(index, expression.length());
			if (matcher.lookingAt()) {
				tokens.add("value");
				index = matcher.end();
				continue;
			}
			matcher = EXPR_NUMBER.matcher(expression);
			matcher.region(index, expression.length());
			if (matcher.lookingAt()) {
				tokens.add("value");
				index = matcher.end();
				continue;
			}
			matcher = EXPR_REFERENCE.matcher(expression);
			matcher.region(index, expression.length());
			if (matcher.lookingAt()) {
				tokens.add("reference");
				index = matcher.end();
				continue;
			}
			matcher = EXPR_WORD.matcher(expression);
			matcher.region(index, expression.length());
			if (matcher.lookingAt()) {
				String word = matcher.group();
				if ("true".equalsIgnoreCase(word) || "false".equalsIgnoreCase(word)
						|| "null".equalsIgnoreCase(word)) {
					tokens.add("value");
					index = matcher.end();
					continue;
				}
				throw new IllegalArgumentException("unsupported identifier");
			}
			if ("+-*/()".indexOf(c) >= 0) {
				tokens.add(String.valueOf(c));
				index++;
				continue;
			}
			throw new IllegalArgumentException("unsupported character");
		}
		return tokens;
	}

	private static void parseExpression(List<String> tokens, int[] position) {
		parseTerm(tokens, position);
		while (position[0] < tokens.size()
				&& ("+".equals(tokens.get(position[0])) || "-".equals(tokens.get(position[0])))) {
			position[0]++;
			parseTerm(tokens, position);
		}
	}

	private static void parseTerm(List<String> tokens, int[] position) {
		parseFactor(tokens, position);
		while (position[0] < tokens.size()
				&& ("*".equals(tokens.get(position[0])) || "/".equals(tokens.get(position[0])))) {
			position[0]++;
			parseFactor(tokens, position);
		}
	}

	private static void parseFactor(List<String> tokens, int[] position) {
		while (position[0] < tokens.size()
				&& ("+".equals(tokens.get(position[0])) || "-".equals(tokens.get(position[0])))) {
			position[0]++;
		}
		if (position[0] >= tokens.size()) {
			throw new IllegalArgumentException("missing operand");
		}
		String token = tokens.get(position[0]);
		if ("(".equals(token)) {
			position[0]++;
			parseExpression(tokens, position);
			if (position[0] >= tokens.size() || !")".equals(tokens.get(position[0]))) {
				throw new IllegalArgumentException("missing closing parenthesis");
			}
			position[0]++;
			return;
		}
		if (!"value".equals(token) && !"reference".equals(token)) {
			throw new IllegalArgumentException("operand expected");
		}
		position[0]++;
	}

	private static final Set<String> CONDITION_KEYS = Set.of("properties", "timeseries", "text", "vector");
	private static final Set<String> TEXT_CONDITION_KEYS = Set.of("fields", "query", "operator", "boost");
	private static final Set<String> TEXT_OPERATORS = Set.of("match", "phrase", "fuzzy");
	private static final List<String> PROPERTY_LOGIC_KEYS = List.of("and", "or", "not");
	private static final List<String> VECTOR_LOGIC_KEYS = List.of("and", "or");

	/** Adapters read only these keys, so anything else used to be dropped silently and widen the result. */
	private static void checkConditionKeys(JSONObject conditions, String path) {
		if (conditions == null) {
			return;
		}
		for (String key : conditions.keySet()) {
			if (OntologyInterfaceRegistry.INTERFACE_ROW_PERMISSIONS.equals(key)) {
				continue;
			}
			if (!CONDITION_KEYS.contains(key)) {
				throw invalid(path + "." + key,
						"`conditions` only takes `properties`, `timeseries`, `text` or `vector`; put field filters under `conditions.properties`");
			}
		}
	}

	/**
	 * {@code conditions.properties} must be a single condition object or a logic tree, never an array:
	 * fastjson's {@code getJSONObject("properties")} returns null for an array and adapters used to
	 * drop the entire filter silently.
	 */
	private static void checkPropertiesCondition(Object rawProperties, String path) {
		if (rawProperties == null) {
			return;
		}
		if (!(rawProperties instanceof Map<?, ?> map)) {
			throw invalid(path,
					"`conditions.properties` must be a condition object"
							+ (rawProperties instanceof List<?> ? ", not an array" : "")
							+ "; use a single condition `{\"field\":...,\"operator\":...,\"value\":...}` or combine multiple conditions with `{\"operator\":\"logic\",\"and\":[...]}`");
		}
		if (map.isEmpty()) {
			return;
		}
		checkPropertyNode(map, path);
	}

	private static void checkPropertyNode(Object raw, String path) {
		if (!(raw instanceof Map<?, ?> map) || map.isEmpty()) {
			throw invalid(path,
					"property condition must be a non-empty object"
							+ (raw instanceof List<?> ? ", not an array" : "")
							+ "; use `{\"field\":...,\"operator\":...,\"value\":...}` or `{\"operator\":\"logic\",\"and\":[...]}`");
		}
		JSONObject node = asJsonObject(map);
		boolean isLogic = "logic".equals(node.get("operator"))
				|| node.containsKey("and") || node.containsKey("or") || node.containsKey("not");
		if (isLogic) {
			String logicKey = singleLogicKey(node, PROPERTY_LOGIC_KEYS, path, "property");
			List<?> children = requireLogicChildren(node, logicKey, path);
			for (int i = 0; i < children.size(); i++) {
				checkPropertyNode(children.get(i), path + "." + logicKey + "[" + i + "]");
			}
			return;
		}
		if (!(node.get("field") instanceof String field) || field.isBlank()) {
			throw invalid(path,
					"property condition requires a non-empty `field` and `operator`, or a logic group (`{\"operator\":\"logic\",\"and\":[...]}`)");
		}
		if (!(node.get("operator") instanceof String op) || op.isBlank()) {
			throw invalid(path, "property condition on `" + field + "` requires a non-empty `operator`");
		}
	}

	/** Validate {@code conditions.vector} structure and each entry's {@code field}, {@code query}, and {@code topK}. */
	private static void checkVectorCondition(Object rawVector, String path) {
		if (rawVector == null) {
			return;
		}
		if (!(rawVector instanceof Map<?, ?> vectorMap)) {
			throw invalid(path,
					"`conditions.vector` must be an object with `properties`"
							+ (rawVector instanceof List<?> ? ", not an array" : "")
							+ "; use `{\"properties\":{\"operator\":\"logic\",\"and\":[{\"field\":...,\"query\":...}]}}`");
		}
		if (vectorMap.isEmpty()) {
			return;
		}
		JSONObject vector = asJsonObject(vectorMap);
		for (String key : vector.keySet()) {
			if (!"properties".equals(key)) {
				throw invalid(path + "." + key,
						"`conditions.vector` only takes `properties`; put vector predicates under `conditions.vector.properties`");
			}
		}
		Object rawProps = vector.get("properties");
		if (rawProps == null) {
			return;
		}
		String propsPath = path + ".properties";
		if (!(rawProps instanceof Map<?, ?> propsMap)) {
			throw invalid(propsPath,
					"`conditions.vector.properties` must be a logic object"
							+ (rawProps instanceof List<?> ? ", not an array" : "")
							+ "; use `{\"operator\":\"logic\",\"and\":[{\"field\":...,\"query\":...}]}`");
		}
		if (propsMap.isEmpty()) {
			return;
		}
		JSONObject props = asJsonObject(propsMap);
		String logicKey = singleLogicKey(props, VECTOR_LOGIC_KEYS, propsPath, "vector");
		List<?> entries = requireLogicChildren(props, logicKey, propsPath);
		for (int i = 0; i < entries.size(); i++) {
			Object rawEntry = entries.get(i);
			String entryPath = propsPath + "." + logicKey + "[" + i + "]";
			if (!(rawEntry instanceof Map<?, ?>)) {
				throw invalid(entryPath, "vector condition entry must be an object with `field` and `query`");
			}
			JSONObject entry = asJsonObject(rawEntry);
			if (!(entry.get("field") instanceof String field) || field.isBlank()) {
				throw invalid(entryPath, "vector condition entry requires a non-empty `field`");
			}
			if (!(entry.get("query") instanceof String query) || query.isBlank()) {
				throw invalid(entryPath, "vector condition on `" + field + "` requires a non-empty `query`");
			}
			checkTopK(entry, entryPath);
		}
	}

	/** Validate {@code conditions.text} shape, allowed keys, and field/option types. */
	private static void checkTextCondition(Object rawText, String path) {
		if (rawText == null) {
			return;
		}
		if (!(rawText instanceof Map<?, ?> textMap)) {
			throw invalid(path,
					"`conditions.text` must be an object with `query`"
							+ (rawText instanceof List<?> ? ", not an array" : "")
							+ "; use `{\"query\":\"...\",\"fields\":[...],\"operator\":\"match\"}`");
		}
		if (textMap.isEmpty()) {
			return;
		}
		JSONObject text = asJsonObject(textMap);
		for (String key : text.keySet()) {
			if (!TEXT_CONDITION_KEYS.contains(key)) {
				throw invalid(path + "." + key,
						"`conditions.text` only takes `fields`, `query`, `operator` or `boost`");
			}
		}
		if (!(text.get("query") instanceof String query) || query.isBlank()) {
			throw invalid(path + ".query", "`conditions.text` requires a non-empty string `query`");
		}
		Object rawFields = text.get("fields");
		if (rawFields != null) {
			if (!(rawFields instanceof List<?> fields)) {
				throw invalid(path + ".fields", "`conditions.text.fields` must be an array of field names");
			}
			for (int i = 0; i < fields.size(); i++) {
				if (!(fields.get(i) instanceof String field) || field.isBlank()) {
					throw invalid(path + ".fields[" + i + "]",
							"`conditions.text.fields` entries must be non-empty strings");
				}
			}
		}
		Object rawOperator = text.get("operator");
		if (rawOperator != null) {
			if (!(rawOperator instanceof String op) || !TEXT_OPERATORS.contains(op)) {
				throw invalid(path + ".operator",
						"`conditions.text.operator` must be one of `match`, `phrase` or `fuzzy`");
			}
		}
		Object rawBoost = text.get("boost");
		if (rawBoost != null) {
			if (!(rawBoost instanceof Number num) || !Double.isFinite(num.doubleValue())) {
				throw invalid(path + ".boost", "`conditions.text.boost` must be a finite number");
			}
		}
	}

	/** Validate {@code conditions.timeseries} structure and check bucket attributes when class metadata is available. */
	private static void checkTimeseriesCondition(Object rawTimeseries, String path, String className,
			List<Map<String, Object>> classDefs) {
		if (rawTimeseries == null) {
			return;
		}
		if (!(rawTimeseries instanceof Map<?, ?> tsMap)) {
			throw invalid(path,
					"`conditions.timeseries` must be an object with `properties`"
							+ (rawTimeseries instanceof List<?> ? ", not an array" : "")
							+ "; use `{\"properties\":{\"operator\":\"logic\",\"and\":[...]}}`");
		}
		if (tsMap.isEmpty()) {
			return;
		}
		JSONObject timeseries = asJsonObject(tsMap);
		for (String key : timeseries.keySet()) {
			if (!"properties".equals(key)) {
				throw invalid(path + "." + key,
						"`conditions.timeseries` only takes `properties`; put timeseries blocks under `conditions.timeseries.properties`");
			}
		}
		Object rawProps = timeseries.get("properties");
		if (rawProps == null) {
			return;
		}
		String propsPath = path + ".properties";
		if (!(rawProps instanceof Map<?, ?> propsMap)) {
			throw invalid(propsPath,
					"`conditions.timeseries.properties` must be a logic object"
							+ (rawProps instanceof List<?> ? ", not an array" : "")
							+ "; use `{\"operator\":\"logic\",\"and\":[...]}`");
		}
		if (propsMap.isEmpty()) {
			return;
		}
		JSONObject props = asJsonObject(propsMap);
		String logicKey = singleLogicKey(props, PROPERTY_LOGIC_KEYS, propsPath, "timeseries");
		List<?> blocks = requireLogicChildren(props, logicKey, propsPath);
		for (int i = 0; i < blocks.size(); i++) {
			if (!(blocks.get(i) instanceof Map<?, ?>)) {
				throw invalid(propsPath + "." + logicKey + "[" + i + "]",
						"timeseries condition entry must be an object");
			}
		}
		// An unresolvable class is a different failure; do not disguise it as a grammar error.
		Map<String, Object> classDef = findClassDef(classDefs, className);
		if (classDef != null) {
			checkTimeseriesFields(props, path, className, classDef);
		}
	}

	private static String singleLogicKey(JSONObject node, List<String> allowedKeys, String path, String kind) {
		List<String> present = new ArrayList<>();
		for (String key : allowedKeys) {
			if (node.containsKey(key)) {
				present.add(key);
			}
		}
		if (present.isEmpty()) {
			throw invalid(path,
					kind + " logic condition requires one of " + allowedKeys + " with a non-empty array of conditions");
		}
		if (present.size() > 1) {
			throw invalid(path,
					kind + " logic condition may only use one of " + allowedKeys + " at a time; nest separate logic objects to combine them");
		}
		String logicKey = present.get(0);
		if (node.containsKey("operator") && !"logic".equals(node.get("operator"))) {
			throw invalid(path + ".operator", "logic condition `operator` must be `\"logic\"`");
		}
		for (String key : node.keySet()) {
			if (!"operator".equals(key) && !logicKey.equals(key)) {
				throw invalid(path + "." + key,
						"logic condition only takes `operator` and `" + logicKey + "`");
			}
		}
		return logicKey;
	}

	private static List<?> requireLogicChildren(JSONObject node, String logicKey, String path) {
		Object rawChildren = node.get(logicKey);
		if (!(rawChildren instanceof List<?> children) || children.isEmpty()) {
			throw invalid(path + "." + logicKey,
					"`" + logicKey + "` must be a non-empty array of condition objects");
		}
		if ("not".equals(logicKey) && children.size() != 1) {
			throw invalid(path + ".not",
					"not takes exactly one condition; combine several with and/or inside it");
		}
		return children;
	}

	private static JSONObject asJsonObject(Object raw) {
		return raw instanceof JSONObject json ? json : new JSONObject((Map<?, ?>) raw);
	}

	private static DslContractViolationException invalid(String path, String detail) {
		return new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR, path, detail);
	}

	/** Every field a {@code timeseries} block names must be a bucket-type attribute of its class. */
	private static void checkTimeseriesFields(JSONObject properties, String path, String className,
			Map<String, Object> classDef) {
		JSONArray blocks = logicList(properties);
		if (blocks == null) {
			return;
		}
		for (int i = 0; i < blocks.size(); i++) {
			JSONObject block = blocks.getJSONObject(i);
			String field = block == null ? null : block.getString("field");
			if (field == null) {
				continue;
			}
			String type = attrType(classDef, field);
			if (!"bucket".equals(type)) {
				throw new DslContractViolationException(
						DslContractViolationException.Code.INVALID_GRAMMAR,
						path + "." + field,
						"the timeseries condition uses `" + field + "` of class `" + className + "`, but that attribute is "
								+ (type == null ? "not defined" : "of type `" + type + "`") + ", not `bucket`");
			}
		}
	}

	/**
	 * The one condition a {@code not} negates. {@code not} takes exactly one condition (combine several with
	 * {@code and}/{@code or} inside it); any other arity has no defined meaning and is rejected.
	 */
	public static JSONObject negated(JSONObject condition) {
		JSONArray negated = condition.getJSONArray("not");
		if (negated.size() != 1 || negated.getJSONObject(0) == null) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.INVALID_GRAMMAR,
					"conditions.properties",
					"not takes exactly one condition; combine several with and/or inside it");
		}
		return negated.getJSONObject(0);
	}

	/** The {@code and}/{@code or}/{@code not} list of a timeseries properties block, or null when absent. */
	private static JSONArray logicList(JSONObject properties) {
		if (properties == null) {
			return null;
		}
		for (String key : new String[] { "and", "or", "not" }) {
			JSONArray list = properties.getJSONArray(key);
			if (list != null) {
				return list;
			}
		}
		return null;
	}

	private static Map<String, Object> findClassDef(List<Map<String, Object>> classDefs, String className) {
		if (classDefs == null || className == null) {
			return null;
		}
		for (Map<String, Object> classDef : classDefs) {
			if (className.equals(classDef.get("className"))) {
				return classDef;
			}
		}
		// The DSL may carry the class name with or without the leading separator.
		String alt = className.startsWith("/") ? className.substring(1) : "/" + className;
		for (Map<String, Object> classDef : classDefs) {
			if (alt.equals(classDef.get("className"))) {
				return classDef;
			}
		}
		return null;
	}

	private static String attrType(Map<String, Object> classDef, String field) {
		List<Map<String, Object>> attrs = (List<Map<String, Object>>) classDef.get("attrs");
		if (attrs == null) {
			return null;
		}
		for (Map<String, Object> attr : attrs) {
			if (field.equals(attr.get("name"))) {
				return (String) attr.get("type");
			}
		}
		return null;
	}
}
