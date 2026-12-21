package io.ontomato.dataengine.dataAdapter;

import java.sql.Connection;
import java.sql.SQLException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.neo4j.driver.AuthTokens;
import org.neo4j.driver.Driver;
import org.neo4j.driver.GraphDatabase;
import org.neo4j.driver.Record;
import org.neo4j.driver.Result;
import org.neo4j.driver.Session;
import org.neo4j.driver.Value;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.util.ErrorText;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslUtil;
import io.ontomato.dataengine.util.HttpRequestUtil;

import lombok.extern.slf4j.Slf4j;

/**
 * Neo4j adapter over the Bolt driver — the graph-native form.
 *
 * <p>Neo4j is a non-JDBC data source: {@link #openConnection()} throws, and {@link #testConnection()}
 * runs a Bolt probe instead of the JDBC tester. Classes map to node labels, objects to nodes, and
 * <b>relationships to real Neo4j relationships</b>: the graph DSL's edges become {@code -[:rel]->}
 * traversals, never a key field. A relationship definition therefore needs no {@code fromField}/
 * {@code toField} — those are the non-graph adapters' way of expressing an edge as a key field.</p>
 *
 * <p>The read path translates one graph DSL to one Cypher query. A graph pattern (several objects
 * with relationship edges, including a star sharing a center object) becomes a comma-separated set
 * of directed path fragments; a relationship fragment carries its types and hop range, so an
 * any-type or variable-length traversal is native. A two-step DSL is chained with {@code WITH}:
 * the first step (select the subgraph, filter, project the fields) flattens into named columns, and
 * the second step groups/aggregates/sorts over them.</p>
 */
@Slf4j
public class Neo4jAdapter extends SandboxDataAdapter {

	/** An unbounded hop range (max_hops = -1) is capped here so a traversal cannot run away. */
	private static final int MAX_HOPS = 10;

	/** Rows a single query may materialize before it is refused, so a large read cannot OOM the engine. */
	private static final long DEFAULT_MAX_MATERIALIZE = 100_000L;

	private final DataAdapterConnection connection;
	private final Map<String, Object> jsonRule;

	public Neo4jAdapter(DataAdapterConnection connection, Map<String, Object> jsonRule) {
		this.connection = connection;
		this.jsonRule = jsonRule;
	}

	@Override
	public boolean supportsInterfaceReads() {
		return true;
	}

	private Driver driver() {
		return GraphDatabase.driver(connection.get("url"), AuthTokens.basic(connection.get("user"), connection.get("password")));
	}

	/** Every operation runs in a fresh driver+session, closed on exit, so no connection pool outlives the adapter. */
	private <T> T withSession(SessionFn<T> fn) throws Exception {
		try (Driver driver = driver()) {
			try (Session session = driver.session()) {
				return fn.apply(session);
			}
		}
	}

	@FunctionalInterface
	private interface SessionFn<T> {
		T apply(Session session) throws Exception;
	}

	@Override
	public Connection openConnection() throws SQLException {
		throw new UnsupportedOperationException("Neo4j is not a JDBC data source");
	}

	@Override
	public boolean handlesTextCondition() {
		return true;
	}

	/** Probes the Bolt connection and reports the installed labels as the source's "tables". */
	@Override
	public JSONObject testConnection() throws Exception {
		long startNanos = System.nanoTime();
		return withSession(session -> {
			Result ping = session.run("RETURN 1 AS ok");
			ping.consume();
			JSONArray tables = new JSONArray();
			Result labels = session.run("CALL db.labels()");
			while (labels.hasNext()) {
				Value label = labels.next().get("label");
				if (!label.isNull()) {
					tables.add(JSONObject.of("name", label.asString(), "type", "TABLE"));
				}
			}
			JSONObject report = new JSONObject();
			report.put("kind", "catalog");
			report.put("databaseProduct", "Neo4j");
			report.put("databaseVersion", "");
			report.put("driverName", "Neo4j Bolt");
			report.put("driverVersion", "");
			report.put("catalog", null);
			report.put("schema", null);
			report.put("tables", tables);
			report.put("elapsedMs", (System.nanoTime() - startNanos) / 1_000_000);
			return report;
		});
	}

	@Override
	public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) throws Exception {
		JSONArray dsls = JSONArray.parseArray(queryJson);
		DslRowLimit.Tracker rowLimit = new DslRowLimit.Tracker();
		CypherQuery cypher = toCypher(dsls.getJSONObject(0), jsonRule, rowLimit);
		generatedMqls.add(cypher.text);
		log.debug("[{}] Converted Neo4j cypher: {}", sessionId, cypher.text);
		JSONArray data = queryCypher(cypher);
		boolean truncated = rowLimit.defaulted() && data.size() > rowLimit.effectiveLimit();
		if (truncated) {
			data.remove(rowLimit.effectiveLimit()); // drop the truncation probe row
		}
		JSONArray answers = new JSONArray();
		JSONObject answer = new JSONObject();
		answer.put("answer", data);
		answer.put("mqls", generatedMqls);
		if (truncated) {
			answer.put(DslRowLimit.TRUNCATED, true);
			answer.put(DslRowLimit.ROW_LIMIT, rowLimit.effectiveLimit());
			answer.put(DslRowLimit.TRUNCATION_HINT, DslRowLimit.truncationHint(rowLimit.effectiveLimit()));
			log.warn("[" + sessionId + "] DSL result truncated at the default row limit of "
					+ rowLimit.effectiveLimit());
		}
		answers.add(answer);
		return JSON.toJSONString(answers, Feature.WriteMapNullValue);
	}

	/** A Cypher statement and its parameters; parameter names are p0, p1, ... in generation order. */
	private static final class CypherQuery {
		String text;
		final Map<String, Object> params = new HashMap<>();
		final Map<String, String> variableClasses = new HashMap<>();
		int counter = 0;

		String next() {
			return "p" + counter++;
		}
	}

	/**
	 * Translate one graph DSL to a Cypher query. Only the first pattern of a step is used, like the
	 * relational adapters. A two-step DSL chains the first step's projection into a {@code WITH} that
	 * the second step consumes.
	 */
	private CypherQuery toCypher(JSONObject dsl, Map<String, Object> jsonRule, DslRowLimit.Tracker rowLimit) throws Exception {
		try {
			@SuppressWarnings("unchecked")
			List<Map<String, Object>> classDefs = (List<Map<String, Object>>) jsonRule.get("classDef");
			Map<String, Map<String, String>> classAttrTypeMap = new HashMap<>();
			Map<String, Set<String>> classEnableAttrsMap = new HashMap<>();
			for (Map<String, Object> classDef : classDefs) {
				Map<String, String> attrTypeMap = new HashMap<>();
				Set<String> enableAttrs = new HashSet<>();
				@SuppressWarnings("unchecked")
				List<Map<String, Object>> attrDefs = (List<Map<String, Object>>) classDef.get("attrs");
				for (Map<String, Object> attrDef : attrDefs) {
					attrTypeMap.put((String) attrDef.get("name"), (String) attrDef.get("type"));
					if (attrDef.get("enable") == null || (Boolean) attrDef.get("enable")) {
						enableAttrs.add((String) attrDef.get("name"));
					}
				}
				classAttrTypeMap.put((String) classDef.get("className"), attrTypeMap);
				classEnableAttrsMap.put((String) classDef.get("className"), enableAttrs);
			}
			for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(jsonRule)) {
				Map<String, Object> logical = OntologyInterfaceRegistry.logicalClass(definition);
				Map<String, String> attrTypeMap = new HashMap<>();
				Set<String> enableAttrs = new LinkedHashSet<>();
				for (Object value : (List<?>) logical.get("attrs")) {
					Map<?, ?> attr = (Map<?, ?>) value;
					attrTypeMap.put(attr.get("name").toString(), attr.get("type").toString());
					enableAttrs.add(attr.get("name").toString());
				}
				classAttrTypeMap.put(logical.get("className").toString(), attrTypeMap);
				classEnableAttrsMap.put(logical.get("className").toString(), enableAttrs);
			}

			JSONArray steps = dsl.getJSONObject("answer").getJSONArray("steps");
			CypherQuery query = new CypherQuery();
			JSONObject firstStep = steps.getJSONObject(0);
			boolean firstInterface = referencesInterface(firstStep);
			String step0 = firstInterface
					? buildInterfaceMatch(firstStep, classAttrTypeMap, classEnableAttrsMap, query)
					: buildMatchWhere(firstStep, classAttrTypeMap, classEnableAttrsMap, query);
			JSONObject firstOutput = firstInterface
					? interfaceVisibleOutput(firstStep.getJSONObject("output"), query)
					: firstStep.getJSONObject("output");
			if (steps.size() == 1) {
				query.text = buildOutput(step0, firstOutput, query, true, false, null, rowLimit);
				return query;
			}
			// Two-step: the first step flattens into a WITH; the second step computes over those columns.
			String flattened = buildOutput(step0, firstOutput, query, false, false, null, rowLimit);
			JSONObject secondStep = steps.getJSONObject(1);
			String tmpVariable = secondStep.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
					.getJSONArray("objects").getJSONObject(0).getString("variable");
			query.text = buildOutput(flattened, secondStep.getJSONObject("output"), query, true, true, tmpVariable, rowLimit);
			return query;
		} catch (DslContractViolationException e) {
			// located + actionable: let it through unchanged
			log.warn(e.getMessage());
			throw e;
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			throw new Exception("Failed to convert DSL to Cypher");
		}
	}

	/**
	 * Build the {@code MATCH ... WHERE ...} of one step. The pattern's objects and relationships become
	 * comma-separated directed path fragments (a star is several fragments sharing the center variable),
	 * labels declared on a variable's first appearance, and every object's own conditions become WHERE.
	 */
	private String buildMatchWhere(JSONObject step, Map<String, Map<String, String>> classAttrTypeMap,
			Map<String, Set<String>> classEnableAttrsMap, CypherQuery query) {
		JSONObject pattern = step.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0);
		JSONArray objects = pattern.getJSONArray("objects");
		Map<Integer, String[]> idxMap = new HashMap<>();
		for (int i = 0; i < objects.size(); i++) {
			JSONObject object = objects.getJSONObject(i);
			idxMap.put(object.getInteger("idx"), new String[] { object.getString("class"), object.getString("variable") });
		}

		Set<String> declared = new HashSet<>();
		List<String> fragments = new ArrayList<>();
		JSONArray relationships = pattern.getJSONArray("relationship");
		if (relationships != null) {
			for (int i = 0; i < relationships.size(); i++) {
				JSONObject relationship = relationships.getJSONObject(i);
				String[] from = idxMap.get(relationship.getInteger("from"));
				String[] to = idxMap.get(relationship.getInteger("to"));
				if (from == null || to == null) {
					continue;
				}
				fragments.add(nodePattern(from[1], from[0], declared) + relationshipSpec(relationship)
						+ nodePattern(to[1], to[0], declared));
			}
		}
		for (int i = 0; i < objects.size(); i++) {
			JSONObject object = objects.getJSONObject(i);
			String variable = object.getString("variable");
			fragments.add(nodePattern(variable, object.getString("class"), declared));
		}

		List<String> whereParts = new ArrayList<>();
		for (int i = 0; i < objects.size(); i++) {
			JSONObject object = objects.getJSONObject(i);
			String className = object.getString("class");
			String variable = object.getString("variable");
			String objWhere = buildConditions(object.getJSONObject("conditions"), variable,
					classAttrTypeMap.get(className), classEnableAttrsMap.get(className), query);
			if (!objWhere.isEmpty()) {
				whereParts.add(objWhere);
			}
		}

		StringBuilder match = new StringBuilder("match ").append(String.join(", ", fragments));
		if (!whereParts.isEmpty()) {
			match.append("\nwhere ").append(String.join("\nand ", whereParts));
		}
		return match.toString();
	}

	private record CypherInterfaceRelation(
			int fromIdx,
			int toIdx,
			OntologyRelation relation,
			boolean interfaceMapped,
			JSONObject relationship) {
	}

	private boolean referencesInterface(JSONObject step) {
		JSONObject graph = step == null ? null : step.getJSONObject("graph");
		JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
		if (patterns == null) return false;
		for (Object patternValue : patterns) {
			JSONArray objects = JSONObject.from(patternValue).getJSONArray("objects");
			if (objects == null) continue;
			for (Object objectValue : objects) {
				JSONObject object = JSONObject.from(objectValue);
				if (object != null
						&& OntologyInterfaceRegistry.isInterface(jsonRule, object.getString("class"))) {
					return true;
				}
			}
		}
		return false;
	}

	/**
	 * Compile each compatible concrete implementation combination as a Cypher CALL branch.
	 * {@code UNION ALL} happens inside Neo4j, after which the common output/group/sort/limit
	 * clauses run once over the union. No Interface rows are merged in Java.
	 */
	private String buildInterfaceMatch(
			JSONObject step,
			Map<String, Map<String, String>> classAttrTypeMap,
			Map<String, Set<String>> classEnableAttrsMap,
			CypherQuery query) {
		JSONObject pattern = step.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0);
		JSONArray objects = pattern.getJSONArray("objects");
		JSONArray relationships = pattern.getJSONArray("relationship");

		Map<Integer, JSONObject> byIdx = new LinkedHashMap<>();
		Map<Integer, String> originalClasses = new HashMap<>();
		for (int i = 0; i < objects.size(); i++) {
			JSONObject object = objects.getJSONObject(i);
			Integer idx = object.getInteger("idx") == null ? i : object.getInteger("idx");
			if (byIdx.put(idx, object) != null) {
				throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
						"steps[0].graph.patterns[0].objects", "duplicate object index " + idx);
			}
			String className = object.getString("class");
			if (className == null || className.isBlank()) {
				throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
						"steps[0].graph.patterns[0].objects", "an object has no class");
			}
			originalClasses.put(idx, className);
		}

		List<Map<Integer, String>> assignments = cypherInterfaceAssignments(byIdx, originalClasses);
		if (assignments.isEmpty()) {
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"objects", "an Interface object has no readable implementation");
		}

		List<String> branches = new ArrayList<>();
		for (Map<Integer, String> assignment : assignments) {
			List<CypherInterfaceRelation> plans = new ArrayList<>();
			boolean compatible = true;
			if (relationships != null) {
				for (int i = 0; i < relationships.size(); i++) {
					CypherInterfaceRelation plan = resolveCypherInterfaceRelation(
							relationships.getJSONObject(i), originalClasses, assignment);
					if (plan == null) {
						compatible = false;
						break;
					}
					plans.add(plan);
				}
			}
			if (compatible) {
				branches.add(buildCypherInterfaceBranch(
						objects, byIdx, originalClasses, assignment, plans,
						classAttrTypeMap, classEnableAttrsMap, query));
			}
		}
		if (branches.isEmpty()) {
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"relationship", "no concrete implementation combination satisfies the Interface relationships");
		}

		StringBuilder cypher = new StringBuilder("call {\n");
		for (int i = 0; i < branches.size(); i++) {
			if (i > 0) cypher.append("\nunion all\n");
			cypher.append(branches.get(i));
		}
		cypher.append("\n}\nwith ");
		List<String> variables = new ArrayList<>();
		for (Map.Entry<Integer, JSONObject> entry : byIdx.entrySet()) {
			String variable = entry.getValue().getString("variable");
			variables.add(variable);
			query.variableClasses.put(variable, originalClasses.get(entry.getKey()));
		}
		cypher.append(String.join(", ", variables));

		List<String> outerConditions = new ArrayList<>();
		for (Map.Entry<Integer, JSONObject> entry : byIdx.entrySet()) {
			JSONObject object = entry.getValue();
			String originalClass = originalClasses.get(entry.getKey());
			String condition = buildConditions(
					object.getJSONObject("conditions"),
					object.getString("variable"),
					classAttrTypeMap.get(originalClass),
					classEnableAttrsMap.get(originalClass),
					query);
			if (!condition.isEmpty()) outerConditions.add(condition);
		}
		if (!outerConditions.isEmpty()) {
			cypher.append("\nwhere ").append(String.join("\nand ", outerConditions));
		}
		return cypher.toString();
	}

	private JSONObject interfaceVisibleOutput(JSONObject output, CypherQuery query) {
		JSONObject copy = JSONObject.parseObject(output.toJSONString());
		Set<String> grouped = new LinkedHashSet<>();
		JSONObject groupBy = copy.getJSONObject("group_by");
		if (groupBy != null && groupBy.getJSONArray("fields") != null) {
			for (Object value : groupBy.getJSONArray("fields")) {
				JSONObject field = (JSONObject) value;
				grouped.add(field.getString("variable") + "\0" + field.getString("field"));
			}
		}
		JSONArray fields = copy.getJSONArray("fields");
		for (int i = 0; i < fields.size(); i++) {
			JSONObject field = fields.getJSONObject(i);
			String variable = field.getString("variable");
			String fieldName = field.getString("field");
			String original = query.variableClasses.get(variable);
			if ((field.getString("function") == null || field.getString("function").isBlank())
					&& !grouped.contains(variable + "\0" + fieldName)
					&& !fieldName.startsWith("__ontomato_")
					&& SqlInterfaceReadCompiler.isInterfaceAttribute(
							jsonRule, original, fieldName)) {
				field.put("field", OntologyInterfaceRegistry.INTERFACE_DETAIL_PREFIX + fieldName);
			}
		}
		return copy;
	}

	private List<Map<Integer, String>> cypherInterfaceAssignments(
			Map<Integer, JSONObject> byIdx, Map<Integer, String> originalClasses) {
		List<Map<Integer, String>> assignments = new ArrayList<>();
		assignments.add(new LinkedHashMap<>());
		for (Integer idx : byIdx.keySet()) {
			String original = originalClasses.get(idx);
			List<String> choices = new ArrayList<>();
			if (OntologyInterfaceRegistry.isInterface(jsonRule, original)) {
				for (Map<String, Object> implementation :
						OntologyInterfaceRegistry.implementations(jsonRule, original)) {
					Object className = implementation.get("className");
					if (className != null) choices.add(className.toString());
				}
			} else {
				choices.add(original);
			}
			if (choices.isEmpty()) return List.of();
			List<Map<Integer, String>> next = new ArrayList<>();
			for (Map<Integer, String> current : assignments) {
				for (String choice : choices) {
					if ((long) next.size() >= 1024L) {
						throw new DslContractViolationException(
								DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
								"objects", "Interface implementation combinations exceed 1024");
					}
					Map<Integer, String> copy = new LinkedHashMap<>(current);
					copy.put(idx, choice);
					next.add(copy);
				}
			}
			assignments = next;
		}
		return assignments;
	}

	private CypherInterfaceRelation resolveCypherInterfaceRelation(
			JSONObject relationship,
			Map<Integer, String> originalClasses,
			Map<Integer, String> assignment) {
		int fromIdx = relationship.getIntValue("from");
		int toIdx = relationship.getIntValue("to");
		if (!originalClasses.containsKey(fromIdx) || !originalClasses.containsKey(toIdx)) {
			throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
					"relationship", "relationship endpoint names no object");
		}
		String fromOriginal = originalClasses.get(fromIdx);
		String toOriginal = originalClasses.get(toIdx);
		boolean fromInterface = OntologyInterfaceRegistry.isInterface(jsonRule, fromOriginal);
		boolean toInterface = OntologyInterfaceRegistry.isInterface(jsonRule, toOriginal);
		if (!fromInterface && !toInterface) {
			return new CypherInterfaceRelation(fromIdx, toIdx, null, false, relationship);
		}

		JSONArray types = relationship.getJSONArray("type");
		if (types == null || types.size() != 1) {
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"relationship.type",
					"Neo4j Interface relationship traversal requires one declared Interface relationship");
		}
		String contractName = types.getString(0).trim();
		Map<String, Object> fromDefinition = fromInterface
				? OntologyInterfaceRegistry.definition(jsonRule, fromOriginal) : null;
		Map<String, Object> toDefinition = toInterface
				? OntologyInterfaceRegistry.definition(jsonRule, toOriginal) : null;
		boolean declaredOnFrom =
				OntologyInterfaceRegistry.relationshipContract(fromDefinition, contractName) != null;
		boolean declaredOnTo =
				OntologyInterfaceRegistry.relationshipContract(toDefinition, contractName) != null;
		if (declaredOnFrom && declaredOnTo) {
			throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
					"relationship.type",
					"Interface relationship [" + contractName + "] is declared on both endpoints");
		}
		if (!declaredOnFrom && !declaredOnTo) {
			throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
					"relationship.type",
					"Unknown Interface relationship [" + contractName + "] on "
							+ (fromInterface && toInterface
									? fromOriginal + " / " + toOriginal
									: (fromInterface ? fromOriginal : toOriginal)));
		}
		boolean reverse = declaredOnTo;
		int interfaceIdx = reverse ? toIdx : fromIdx;
		int otherIdx = reverse ? fromIdx : toIdx;
		String interfaceName = originalClasses.get(interfaceIdx);
		Map<String, Object> implementation = OntologyInterfaceRegistry.implementation(
				jsonRule, interfaceName, assignment.get(interfaceIdx));
		Map<String, Object> mapping =
				OntologyInterfaceRegistry.relationshipMapping(implementation, contractName);
		if (mapping == null) return null;
		if (!java.util.Objects.equals(assignment.get(otherIdx), mapping.get("targetClass"))) return null;
		String physicalName = mapping.get("relation") == null ? null : mapping.get("relation").toString();
		if (physicalName == null || physicalName.isBlank()) return null;
		Object raw = jsonRule.get("relationship_rule") instanceof Map<?, ?> relations
				? relations.get(physicalName) : null;
		if (raw == null) {
			throw new IllegalStateException("Mapped Interface relationship is missing: " + physicalName);
		}
		OntologyRelation relation =
				OntologyRelation.of(physicalName, raw, "relationship_rule[" + physicalName + "]");
		if (!OntologyRelation.KIND_GRAPH.equals(relation.kind())) {
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"relationship[" + physicalName + "]",
					"Neo4j Interface relationships must map to graph relationships");
		}
		return new CypherInterfaceRelation(fromIdx, toIdx, relation, true, relationship);
	}

	private String buildCypherInterfaceBranch(
			JSONArray objects,
			Map<Integer, JSONObject> byIdx,
			Map<Integer, String> originalClasses,
			Map<Integer, String> assignment,
			List<CypherInterfaceRelation> plans,
			Map<String, Map<String, String>> classAttrTypeMap,
			Map<String, Set<String>> classEnableAttrsMap,
			CypherQuery query) {
		Set<String> declared = new HashSet<>();
		List<String> fragments = new ArrayList<>();
		for (CypherInterfaceRelation plan : plans) {
			if (plan.interfaceMapped()) {
				String physicalName = plan.relation().name();
				String spec = physicalRelationshipSpec(plan.relationship(), physicalName);
				String fromVariable = byIdx.get(plan.fromIdx()).getString("variable");
				String toVariable = byIdx.get(plan.toIdx()).getString("variable");
				String fromConcrete = assignment.get(plan.fromIdx());
				String toConcrete = assignment.get(plan.toIdx());
				boolean physicalForward = plan.relation().fromClass().equals(fromConcrete)
						&& plan.relation().toClass().equals(toConcrete);
				if (physicalForward) {
					fragments.add(nodePattern(fromVariable, fromConcrete, declared)
							+ spec + nodePattern(toVariable, toConcrete, declared));
				} else {
					fragments.add(nodePattern(toVariable, toConcrete, declared)
							+ spec + nodePattern(fromVariable, fromConcrete, declared));
				}
			} else {
				String fromVariable = byIdx.get(plan.fromIdx()).getString("variable");
				String toVariable = byIdx.get(plan.toIdx()).getString("variable");
				fragments.add(nodePattern(fromVariable, assignment.get(plan.fromIdx()), declared)
						+ relationshipSpec(plan.relationship())
						+ nodePattern(toVariable, assignment.get(plan.toIdx()), declared));
			}
		}
		for (Map.Entry<Integer, JSONObject> entry : byIdx.entrySet()) {
			fragments.add(nodePattern(
					entry.getValue().getString("variable"),
					assignment.get(entry.getKey()),
					declared));
		}

		List<String> rowConditions = new ArrayList<>();
		for (Map.Entry<Integer, JSONObject> entry : byIdx.entrySet()) {
			String originalClass = originalClasses.get(entry.getKey());
			if (!OntologyInterfaceRegistry.isInterface(jsonRule, originalClass)) continue;
			String concreteClass = assignment.get(entry.getKey());
			JSONObject branchRules =
					SqlInterfaceReadCompiler.rowPermissions(entry.getValue());
			JSONObject branchRule = branchRules == null ? null : branchRules.getJSONObject(concreteClass);
			if (branchRule != null) {
				rowConditions.add(buildConditionTree(
						branchRule,
						entry.getValue().getString("variable"),
						classAttrTypeMap.get(concreteClass),
						query));
			}
		}

		StringBuilder branch = new StringBuilder("  match ")
				.append(String.join(", ", fragments));
		if (!rowConditions.isEmpty()) {
			branch.append("\n  where ").append(String.join("\n  and ", rowConditions));
		}
		branch.append("\n  return ");
		List<String> maps = new ArrayList<>();
		for (Map.Entry<Integer, JSONObject> entry : byIdx.entrySet()) {
			String variable = entry.getValue().getString("variable");
			String original = originalClasses.get(entry.getKey());
			String concrete = assignment.get(entry.getKey());
			maps.add(cypherNodeMap(variable, original, concrete, query) + " as `" + variable + "`");
		}
		branch.append(String.join(", ", maps));
		return branch.toString();
	}

	private String physicalRelationshipSpec(JSONObject relationship, String physicalName) {
		int min = relationship == null || relationship.getInteger("min_hops") == null
				? 1 : relationship.getInteger("min_hops");
		Integer rawMax = relationship == null ? null : relationship.getInteger("max_hops");
		int max = rawMax == null || rawMax < 0 ? MAX_HOPS : rawMax;
		boolean singleHop = min == 1 && max == 1;
		return "-[:" + "`" + physicalName.replace("`", "``") + "`"
				+ (singleHop ? "" : "*" + min + ".." + max) + "]->";
	}

	private String cypherNodeMap(
			String variable,
			String originalClass,
			String concreteClass,
			CypherQuery query) {
		List<String> fields = new ArrayList<>();
		if (OntologyInterfaceRegistry.isInterface(jsonRule, originalClass)) {
			fields.add("__ontomato_interface: " + parameter(query, originalClass));
		}
		fields.add("__ontomato_class: " + parameter(query, concreteClass));
		Map<String, Object> concreteDef = classDef(jsonRule, concreteClass);
		fields.add("__ontomato_key: " + variable + "." + DslUtil.getPrimaryKey(concreteDef));
		if (OntologyInterfaceRegistry.isInterface(jsonRule, originalClass)) {
			Map<String, Object> definition =
					OntologyInterfaceRegistry.definition(jsonRule, originalClass);
			Map<String, Object> implementation = OntologyInterfaceRegistry.implementation(
					jsonRule, originalClass, concreteClass);
			@SuppressWarnings("unchecked")
			Map<String, Object> mappings = implementation.get("attributes") instanceof Map<?, ?> map
					? (Map<String, Object>) map : Map.of();
			boolean hasDetailMetadata = implementation.containsKey(
					OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES);
			Set<String> detailAttributes = implementation.get(
					OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES) instanceof List<?> values
					? new LinkedHashSet<>(values.stream().map(Object::toString).toList())
					: Set.of();
			for (Object attrValue : (List<?>) definition.getOrDefault("attrs", List.of())) {
				Map<?, ?> attr = (Map<?, ?>) attrValue;
				String attrName = attr.get("name").toString();
				Object mapped = mappings.get(attrName);
				String expression = mapped == null ? "null" : variable + "." + mapped;
				fields.add(attrName + ": " + expression);
				boolean detailVisible = !hasDetailMetadata || detailAttributes.contains(attrName);
				fields.add(OntologyInterfaceRegistry.INTERFACE_DETAIL_PREFIX + attrName + ": "
						+ (detailVisible ? expression : "null"));
			}
		} else {
			Map<String, Object> classDef = classDef(jsonRule, concreteClass);
			Set<String> attrs = enabledAttrs(classDef);
			for (String attr : attrs) {
				fields.add(attr + ": " + variable + "." + attr);
			}
		}
		return "{" + String.join(", ", fields) + "}";
	}

	@SuppressWarnings("unchecked")
	private static Map<String, Object> classDef(Map<String, Object> rule, String className) {
		for (Map<String, Object> definition : (List<Map<String, Object>>) rule.get("classDef")) {
			if (className.equals(definition.get("className"))) return definition;
		}
		throw new IllegalStateException("Unknown ontology class: " + className);
	}

	private static Set<String> enabledAttrs(Map<String, Object> classDef) {
		Set<String> names = new LinkedHashSet<>();
		for (Object value : (List<?>) classDef.getOrDefault("attrs", List.of())) {
			Map<?, ?> attr = (Map<?, ?>) value;
			if (attr.get("enable") == null || Boolean.TRUE.equals(attr.get("enable"))) {
				names.add(attr.get("name").toString());
			}
		}
		return names;
	}

	private static String parameter(CypherQuery query, String value) {
		String name = query.next();
		query.params.put(name, value);
		return "$" + name;
	}

	/** A node pattern, labelled on the variable's first appearance in this MATCH and bare afterwards. */
	private String nodePattern(String variable, String label, Set<String> declared) {
		return declared.add(variable) ? "(" + variable + ":`" + label + "`)" : "(" + variable + ")";
	}

	/**
	 * A directed relationship fragment. {@code type:["*"]} means any type; several types are a union;
	 * {@code max_hops:-1} is an unbounded range capped at {@link #MAX_HOPS}.
	 */
	private String relationshipSpec(JSONObject relationship) {
		JSONArray types = relationship.getJSONArray("type");
		List<String> typeList = new ArrayList<>();
		if (types != null) {
			for (int i = 0; i < types.size(); i++) {
				String type = types.getString(i);
				if (type != null && !type.isBlank()) {
					typeList.add(type.trim());
				}
			}
		}
		boolean anyType = typeList.isEmpty() || typeList.contains("*");
		int min = relationship.getInteger("min_hops") == null ? 1 : relationship.getInteger("min_hops");
		Integer maxHops = relationship.getInteger("max_hops");
		int max = maxHops == null || maxHops < 0 ? MAX_HOPS : maxHops;
		boolean singleHop = min == 1 && max == 1;

		String typePart = anyType ? "" : ":" + String.join("|", typeList.stream().map(type -> "`" + type + "`").toList());
		String hopPart = singleHop && !anyType ? "" : "*" + min + ".." + max;
		return "-[" + typePart + hopPart + "]->";
	}

	/** Append the terminal projection of one step: RETURN (or WITH for an intermediate), plus order/limit when terminal. */
	private String buildOutput(String prefix, JSONObject output, CypherQuery query, boolean terminal,
			boolean fromAliases, String tmpVariable, DslRowLimit.Tracker rowLimit) {
		ReturnPlan plan = buildReturn(output, fromAliases, tmpVariable);
		StringBuilder body = new StringBuilder(prefix);
		JSONObject groupBy = output.getJSONObject("group_by");
		boolean hasHaving = groupBy != null && groupBy.getJSONArray("having") != null && !groupBy.getJSONArray("having").isEmpty();
		if (hasHaving) {
			body.append("\nwith ").append(plan.clause);
			body.append(buildHaving(groupBy.getJSONArray("having"), query, plan.aggAlias));
			body.append("\nreturn ").append(String.join(", ", plan.aliases));
		} else {
			body.append("\n").append(terminal ? "return " : "with ").append(plan.clause);
		}
		if (terminal) {
			String orderBy = buildOrderBy(output);
			if (orderBy != null) {
				body.append("\n").append(orderBy);
			}
			String limit = buildLimit(output, rowLimit);
			if (limit != null) {
				body.append("\n").append(limit);
			}
		}
		return body.toString();
	}

	/** Translate one object's conditions block to a Cypher predicate fragment, or "" when absent. */
	private String buildConditions(JSONObject conditions, String alias, Map<String, String> attrTypeMap,
			Set<String> enableAttrs, CypherQuery query) {
		if (conditions == null) {
			return "";
		}
		StringBuilder where = new StringBuilder();
		if (conditions.getJSONObject("properties") != null) {
			String props = buildConditionTree(conditions.getJSONObject("properties"), alias, attrTypeMap, query);
			if (!props.isEmpty()) {
				where.append(props);
			}
		}
		Object rawText = conditions.get("text");
		if (rawText != null && !(rawText instanceof Map<?, ?> textMap && textMap.isEmpty())) {
			List<String> fields = DslAdapterExecution.requireSupportedTextFields(
					rawText, "conditions.text", getClass().getSimpleName());
			String param = query.next();
			query.params.put(param, ((Map<?, ?>) rawText).get("query").toString().trim());
			List<String> parts = new ArrayList<>();
			for (String attr : fields) {
				if (enableAttrs == null || !enableAttrs.contains(attr)) {
					throw new DslContractViolationException(
							DslContractViolationException.Code.INVALID_GRAMMAR,
							"conditions.text.fields",
							"unknown or disabled text condition field '" + attr + "'");
				}
				String type = attrTypeMap == null ? null : attrTypeMap.get(attr);
				if (!"varchar".equals(type) && !"text".equals(type)) {
					throw new DslContractViolationException(
							DslContractViolationException.Code.INVALID_GRAMMAR,
							"conditions.text.fields",
							"text condition field '" + attr + "' has type '" + type + "', expected varchar or text");
				}
				parts.add(alias + "." + attr + " contains $" + param);
			}
			if (!where.isEmpty()) {
				where.append(" and ");
			}
			where.append("(").append(String.join(" or ", parts)).append(")");
		}
		return where.toString();
	}

	/** Recursively build a Cypher predicate for an and/or/not nested condition tree. */
	private String buildConditionTree(JSONObject condition, String alias, Map<String, String> attrTypeMap, CypherQuery query) {
		JSONArray ands = condition.getJSONArray("and");
		if (ands != null && !ands.isEmpty()) {
			List<String> parts = new ArrayList<>();
			for (int i = 0; i < ands.size(); i++) {
				parts.add(buildConditionTree(ands.getJSONObject(i), alias, attrTypeMap, query));
			}
			return "(" + String.join(" and ", parts) + ")";
		}
		JSONArray ors = condition.getJSONArray("or");
		if (ors != null && !ors.isEmpty()) {
			List<String> parts = new ArrayList<>();
			for (int i = 0; i < ors.size(); i++) {
				parts.add(buildConditionTree(ors.getJSONObject(i), alias, attrTypeMap, query));
			}
			return "(" + String.join(" or ", parts) + ")";
		}
		JSONArray nots = condition.getJSONArray("not");
		if (nots != null && !nots.isEmpty()) {
			return "(not " + buildConditionTree(DslGrammarValidator.negated(condition), alias, attrTypeMap, query) + ")";
		}
		return buildLeafCondition(condition, alias, attrTypeMap, query);
	}

	private String buildLeafCondition(JSONObject condition, String alias, Map<String, String> attrTypeMap, CypherQuery query) {
		String field = condition.getString("field");
		String operator = condition.getString("operator");
		if (field == null || operator == null
				|| !(operator.equals("=") || operator.equals("!=") || operator.equals(">") || operator.equals(">=")
						|| operator.equals("<") || operator.equals("<=") || operator.equals("between")
						|| operator.equals("in") || operator.equals("like") || operator.equals("not like")
						|| operator.equals("is") || operator.equals("is not"))) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_OPERATOR_FOR_TYPE,
					"conditions.properties",
					"operator '" + operator + "' on field '" + field + "' is not supported by "
							+ getClass().getSimpleName());
		}
		String type = attrTypeMap.get(field);
		String col = alias + "." + field;
		if ("is".equals(operator)) {
			return col + " is null";
		}
		if ("is not".equals(operator)) {
			return col + " is not null";
		}
		if ("between".equals(operator)) {
			JSONArray value = condition.getJSONArray("value");
			String low = query.next();
			String high = query.next();
			query.params.put(low, value.get(0));
			query.params.put(high, value.get(1));
			return "(" + col + " >= $" + low + " and " + col + " <= $" + high + ")";
		}
		if ("in".equals(operator)) {
			JSONArray value = condition.getJSONArray("value");
			String param = query.next();
			List<Object> list = new ArrayList<>();
			for (int i = 0; i < value.size(); i++) {
				list.add(value.get(i));
			}
			query.params.put(param, list);
			return col + " in $" + param;
		}
		if ("like".equals(operator) && LikePattern.escaped(condition)) {
			String param = query.next();
			query.params.put(param, LikePattern.of(condition, true)
					.render(".*", ".", c -> java.util.regex.Pattern.quote(String.valueOf(c))));
			return col + " =~ $" + param;
		}
		if ("like".equals(operator) || "not like".equals(operator)) {
			String value = (String) condition.get("value");
			// The read path wraps a bare value in %..% like the SQL adapters do; the write path does not.
			if (!value.startsWith("%") && !value.endsWith("%")) {
				value = "%" + value + "%";
			}
			String param = query.next();
			query.params.put(param, likeToRegex(value));
			String predicate = col + " =~ $" + param;
			return "not like".equals(operator) ? "not " + predicate : predicate;
		}
		String param = query.next();
		query.params.put(param, condition.get("value"));
		String cypherOperator = "!=".equals(operator) ? "<>" : operator;
		return col + " " + cypherOperator + " $" + param;
	}

	/**
	 * Neo4j has no SQL {@code like}; translate its pattern to a regex for {@code =~}:
	 * {@code %} becomes {@code .*}, {@code _} becomes {@code .}, and regex metacharacters are escaped.
	 */
	private String likeToRegex(String pattern) {
		StringBuilder regex = new StringBuilder();
		for (char c : pattern.toCharArray()) {
			if (c == '%') {
				regex.append(".*");
			} else if (c == '_') {
				regex.append('.');
			} else if (".+*?()[]{}|\\^$".indexOf(c) >= 0) {
				regex.append('\\').append(c);
			} else {
				regex.append(c);
			}
		}
		return regex.toString();
	}

	/** The return projection of one step: its expression clause, its aliases, and aggregate alias lookups for HAVING. */
	private static final class ReturnPlan {
		String clause;
		final List<String> aliases = new ArrayList<>();
		final Map<String, String> aggAlias = new HashMap<>();
	}

	/**
	 * Build one step's projection. {@code fromAliases} is set for a second step, whose fields reference
	 * the first step's aliases (its "variable" is the intermediate table, not a Cypher variable).
	 */
	private ReturnPlan buildReturn(JSONObject output, boolean fromAliases, String tmpVariable) {
		ReturnPlan plan = new ReturnPlan();
		JSONArray fields = output.getJSONArray("fields");
		StringBuilder returnExprs = new StringBuilder();
		boolean plainDistinct = false;
		for (int i = 0; i < fields.size(); i++) {
			JSONObject field = fields.getJSONObject(i);
			String variable = field.getString("variable");
			String fieldName = field.getString("field");
			String as = field.getString("as");
			String function = field.getString("function");
			String expr = field.getString("expr");
			boolean distinct = Boolean.TRUE.equals(field.getBoolean("distinct"));
			boolean aggregate = function != null && !function.isBlank();

			String projection;
			if (expr != null && !expr.isBlank()) {
				projection = tmpVariable == null ? expr : expr.replace(tmpVariable + ".", "");
			} else {
				String ref = fromAliases ? fieldName : variable + "." + fieldName;
				projection = aggregate ? function + "(" + (distinct ? "distinct " : "") + ref + ")" : ref;
				plainDistinct |= !aggregate && distinct;
			}
			if (aggregate && as != null && !as.isBlank()) {
				plan.aggAlias.put(function + "\u0000" + fieldName, as);
			}
			returnExprs.append(projection);
			if (as != null && !as.isBlank()) {
				returnExprs.append(" as `").append(as).append("`");
				plan.aliases.add("`" + as + "`");
			}
			if (i < fields.size() - 1) {
				returnExprs.append(", ");
			}
		}
		plan.clause = (plainDistinct ? "distinct " : "") + returnExprs;
		return plan;
	}

	private String buildHaving(JSONArray having, CypherQuery query, Map<String, String> aggAlias) {
		StringBuilder where = new StringBuilder();
		for (int i = 0; i < having.size(); i++) {
			JSONObject cond = having.getJSONObject(i);
			String field = cond.getString("field");
			String function = cond.getString("function");
			String alias;
			if (function != null && !function.isBlank()) {
				alias = aggAlias.getOrDefault(function + "\u0000" + field, function + "_" + field);
			} else {
				alias = field;
			}
			String operator = cond.getString("operator");
			String cypherOperator = "!=".equals(operator) ? "<>" : operator;
			String param = query.next();
			query.params.put(param, cond.get("value"));
			where.append("\nwhere `").append(alias).append("` ").append(cypherOperator).append(" $").append(param);
		}
		return where.toString();
	}

	private String buildOrderBy(JSONObject output) {
		JSONObject sort = output.getJSONObject("sort");
		if (sort == null || sort.getJSONArray("fields") == null || sort.getJSONArray("fields").isEmpty()) {
			return null;
		}
		StringBuilder orderBy = new StringBuilder("order by ");
		JSONArray fields = sort.getJSONArray("fields");
		JSONArray projected = output.getJSONArray("fields");
		for (int i = 0; i < fields.size(); i++) {
			JSONObject order = fields.getJSONObject(i);
			String field = order.getString("field");
			orderBy.append("`").append(projectedAlias(field, projected)).append("`")
					.append("desc".equals(order.getString("order")) ? " desc" : "");
			if (i < fields.size() - 1) {
				orderBy.append(", ");
			}
		}
		return orderBy.toString();
	}

	private String projectedAlias(String field, JSONArray projected) {
		if (projected == null) return field;
		for (Object value : projected) {
			JSONObject projection = (JSONObject) value;
			if (field.equals(projection.getString("as"))) return field;
		}
		for (Object value : projected) {
			JSONObject projection = (JSONObject) value;
			if (field.equals(projection.getString("field"))) {
				String alias = projection.getString("as");
				return alias == null || alias.isBlank() ? field : alias;
			}
		}
		return field;
	}

	private String buildLimit(JSONObject output, DslRowLimit.Tracker rowLimit) {
		JSONObject limit = output.getJSONObject("limit");
		if (limit == null || limit.getInteger("count") == null) {
			// An omitted limit means the engine default, never an unbounded read. One extra row is the
			// truncation probe that executeDsl turns into a `truncated` marker.
			int cap = DslRowLimit.defaultRowLimit();
			rowLimit.terminalLimit(cap, true);
			return "limit " + (cap + 1);
		}
		Integer offset = limit.getInteger("offset");
		if (offset == null) {
			offset = 0;
		}
		rowLimit.terminalLimit(limit.getInteger("count"), false);
		return "skip " + offset + " limit " + limit.getInteger("count");
	}


	private JSONArray queryCypher(CypherQuery cypher) throws Exception {
		log.debug(cypher.text);
		long maxMaterialize = Long.getLong("ontomato.neo4j.maxMaterialize", DEFAULT_MAX_MATERIALIZE);
		return withSession(session -> {
			Result result = session.run(cypher.text, cypher.params);
			JSONArray rows = new JSONArray();
			while (result.hasNext()) {
				if (rows.size() >= maxMaterialize) {
					throw new IllegalStateException("Neo4j result exceeds the maxMaterialize budget of " + maxMaterialize
							+ " rows; add an explicit output.limit or aggregate before relying on it");
				}
				Record record = result.next();
				JSONObject row = new JSONObject();
				for (String key : record.keys()) {
					row.put(key, toJsonValue(record.get(key)));
				}
				rows.add(row);
			}
			return rows;
		});
	}

	private Object toJsonValue(Value value) {
		if (value.isNull()) {
			return null;
		}
		switch (value.type().name()) {
			case "INTEGER":
				return value.asLong();
			case "FLOAT":
				return value.asDouble();
			case "STRING":
				return value.asString();
			case "BOOLEAN":
				return value.asBoolean();
			case "LIST":
				return value.asList(Neo4jAdapter::toJsonValueStatic);
			case "MAP":
				JSONObject map = new JSONObject();
				value.asMap().forEach((k, v) -> map.put(k, toJsonValueStatic(v)));
				return map;
			default:
				return value.asObject().toString();
		}
	}

	private static Object toJsonValueStatic(Object value) {
		if (value == null) {
			return null;
		}
		if (value instanceof Value v) {
			return v.asObject();
		}
		return value;
	}

	@Override
	public String getSampleDataFileName(String sampleDataDirName, String className) {
		return "conf/" + sampleDataDirName + "/" + className + ".json";
	}

	@Override
	public String querySampleDataByClassName(String className, List<String> attrs) {
		try {
			StringBuilder select = new StringBuilder();
			for (int i = 0; i < attrs.size(); i++) {
				select.append("n.").append(attrs.get(i));
				if (i < attrs.size() - 1) {
					select.append(", ");
				}
			}
			CypherQuery cypher = new CypherQuery();
			cypher.text = "match (n:`" + className + "`) return " + select + " limit 1";
			JSONArray data = queryCypher(cypher);
			if (data.size() > 0) {
				JSONObject datum = data.getJSONObject(0);
				Set<String> keys = datum.keySet();
				for (String key : keys) {
					Object value = datum.get(key);
					if (value instanceof String str && str.length() > 100) {
						datum.put(key, str.substring(0, 100) + "...");
					}
				}
				return datum.toString();
			}
			return className + " class has no data";
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			return "Failed to get sample data for class [" + className + "]";
		}
	}

	@Override
	public void validatePrimaryKeyName(String attrName) throws Exception {
	}

	@Override
	public String sandboxClassName(String sandboxId, String className) {
		if (sandboxTarget != null) return sandboxTarget.classTable(className);
		return sandboxId + className;
	}

	@Override
	public String sandboxObjectId(String sandboxId, String objectId) {
		return objectId;
	}

    @Override public JSONObject createRecordedClass(String namespace,Map<String,Object> definition) {
      createClass(namespace,definition);
      return JSONObject.of("kind","label","name",sandboxClassName(namespace,(String)definition.get("className")));
    }
    @Override
    public JSONObject sandboxClassArtifact(String namespace, String name) {
      return JSONObject.of("kind", "label", "name", sandboxClassName(namespace, name));
    }

    @Override
    public JSONObject sandboxEdgeArtifact(String name) {
      return null;
    }

    @Override public void dropRecordedResource(JSONObject resource) {
      try {
        var query=new CypherQuery();String label=query.next();query.params.put(label,resource.getString("name"));
        query.text="MATCH (n) WHERE $"+label+" IN labels(n) DETACH DELETE n";executeWrite(query);
      } catch(Exception failure) { throw new IllegalStateException("Cannot drop recorded label: "+resource,failure); }
    }

    @Override
    public SandboxCapability probeSandboxPermission(String deployTag) {
      return SandboxCapability.probe(deployTag, name -> {
        var query = new CypherQuery();
        query.text = "CREATE (:" + name + ")";
        executeWrite(query);
      }, name -> dropRecordedResource(JSONObject.of("kind", "label", "name", name)));
    }

    @Override
    public List<JSONObject> listSandboxArtifacts(String deploymentPrefix) {
      try {
        return withSession(session -> session.run(
            "CALL db.labels() YIELD label WHERE label STARTS WITH $prefix RETURN label",
            Map.of("prefix", deploymentPrefix)).list(row ->
                JSONObject.of("kind", "label", "name", row.get("label").asString())));
      } catch (Exception failure) {
        throw new IllegalStateException("Cannot list sandbox labels: " + failure.getMessage(), failure);
      }
    }

    @Override
    public boolean supportsSandbox() { return true; }

	@Override
	public void createNamespace(String namespace) {
	}

	@Override
	public void truncateNamespace(String namespace) {
		try {
			CypherQuery cypher = new CypherQuery();
			String param = cypher.next();
			cypher.params.put(param, namespace);
			cypher.text = "match (n) where any(label in labels(n) where label starts with $" + param
					+ ") detach delete n";
			executeWrite(cypher);
		} catch (Exception e) {
			throw new IllegalStateException("Sandbox structure operation failed", e);
		}
	}

	@Override
	public void dropNamespace(String namespace) {
		truncateNamespace(namespace);
	}

	@Override
	public void createClass(String namespace, Map<String, Object> classDef) {
		// Neo4j creates labels on first use; no schema object to create.
	}


	@Override
	public void createEdgeType(String namespace, String edgeName) {
		// Relationship types materialize on first use; nothing to create.
	}

	@Override
	public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception {
		boolean inSandbox = inSandbox(namespace);
		String fullClassName = inSandbox ? sandboxClassName(namespace, (String) classDef.get("className")) : (String) classDef.get("className");

		List<String> fields = new ArrayList<>();
		Map<String, String> attrTypeMap = new HashMap<>();
		String pk = DslUtil.getPrimaryKey(classDef);
		if (classDef.get("attrs") != null) {
			@SuppressWarnings("unchecked")
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>) classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean) attrDef.get("enable")) {
					String type = (String) attrDef.get("type");
					fields.add((String) attrDef.get("name"));
					attrTypeMap.put((String) attrDef.get("name"), type);
				}
			}
		}

		CypherQuery cypher = new CypherQuery();
		String rowsParam = cypher.next();
		cypher.text = "unwind $" + rowsParam + " as row create (n:`" + fullClassName + "`) set n = row";
		List<Map<String, Object>> rows = new ArrayList<>();
		for (int i = 0; i < objs.size(); i++) {
			JSONObject obj = objs.getJSONObject(i);
			if (obj.get(pk) == null || "".equals(obj.getString(pk).trim())) {
				throw new Exception("The insert statement must contain the primary key [" + pk + "] field");
			}
			Map<String, Object> row = new HashMap<>();
			for (String field : fields) {
				Object value = normalizeValue(attrTypeMap.get(field), obj.get(field));
				// Neo4j properties cannot be null; omitting a field reads back as absent (null).
				if (value != null) {
					row.put(field, value);
				}
			}
			rows.add(row);
		}
		cypher.params.put(rowsParam, rows);
		executeWrite(cypher);
	}

	/**
	 * A vector attribute is stored as a text property holding the JSON array string
	 * {@code [{"path":"...","text":"..."},...]}; serialize a non-string value before writing.
	 */
	static Object normalizeValue(String type, Object value) {
		if ("vector".equals(type) && value != null && !(value instanceof String)) {
			return JSON.toJSONString(value);
		}
		return value;
	}

	private boolean inSandbox(String sandboxId) {
		return sandboxId != null && !"".equals(sandboxId.trim());
	}

	@Override
	public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where)
			throws Exception {
		boolean inSandbox = inSandbox(namespace);
		String fullClassName = inSandbox ? sandboxClassName(namespace, (String) classDef.get("className")) : (String) classDef.get("className");

		Map<String, String> attrTypeMap = new HashMap<>();
		Set<String> attrNames = new HashSet<>();
		String pk = DslUtil.getPrimaryKey(classDef);
		if (classDef.get("attrs") != null) {
			@SuppressWarnings("unchecked")
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>) classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean) attrDef.get("enable")) {
					String type = (String) attrDef.get("type");
					attrNames.add((String) attrDef.get("name"));
					attrTypeMap.put((String) attrDef.get("name"), type);
				}
			}
		}

		CypherQuery cypher = new CypherQuery();
		StringBuilder set = new StringBuilder();
		for (String key : setValues.keySet()) {
			if (key.equals(pk)) {
				throw new Exception("Updating the primary key [" + pk + "] field is not allowed");
			}
			if (!attrNames.contains(key)) {
				throw new Exception("Field [" + key + "] does not exist");
			}
			String param = cypher.next();
			cypher.params.put(param, normalizeValue(attrTypeMap.get(key), setValues.get(key)));
			if (!set.isEmpty()) {
				set.append(", ");
			}
			set.append("n.").append(key).append(" = $").append(param);
		}

		cypher.text = "match (n:`" + fullClassName + "`)";
		String whereFragment = buildWhere(where, attrTypeMap, cypher);
		if (!whereFragment.isEmpty()) {
			cypher.text += "\nwhere " + whereFragment;
		}
		cypher.text += "\nset " + set;
		executeWrite(cypher);
	}

	@Override
	public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception {
		boolean inSandbox = inSandbox(namespace);
		String fullClassName = inSandbox ? sandboxClassName(namespace, (String) classDef.get("className")) : (String) classDef.get("className");

		Map<String, String> attrTypeMap = new HashMap<>();
		if (classDef.get("attrs") != null) {
			@SuppressWarnings("unchecked")
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>) classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean) attrDef.get("enable")) {
					String type = (String) attrDef.get("type");
					attrTypeMap.put((String) attrDef.get("name"), type);
				}
			}
		}

		CypherQuery cypher = new CypherQuery();
		cypher.text = "match (n:`" + fullClassName + "`)";
		String whereFragment = buildWhere(where, attrTypeMap, cypher);
		if (!whereFragment.isEmpty()) {
			cypher.text += "\nwhere " + whereFragment;
		}
		cypher.text += "\ndetach delete n";
		executeWrite(cypher);
	}

	private String buildWhere(JSONObject condition, Map<String, String> attrTypeMap, CypherQuery cypher) {
		if (condition == null) {
			return "";
		}
		io.ontomato.dataengine.util.WriteWhereValidator.validate(condition, attrTypeMap::containsKey);
		return buildWhereTree(condition, attrTypeMap, cypher, "n");
	}

	private String buildWhereTree(JSONObject condition, Map<String, String> attrTypeMap, CypherQuery cypher, String alias) {
		JSONArray ands = condition.getJSONArray("and");
		if (ands != null && !ands.isEmpty()) {
			List<String> parts = new ArrayList<>();
			for (int i = 0; i < ands.size(); i++) {
				parts.add(buildWhereTree(ands.getJSONObject(i), attrTypeMap, cypher, alias));
			}
			return "(" + String.join(" and ", parts) + ")";
		}
		JSONArray ors = condition.getJSONArray("or");
		if (ors != null && !ors.isEmpty()) {
			List<String> parts = new ArrayList<>();
			for (int i = 0; i < ors.size(); i++) {
				parts.add(buildWhereTree(ors.getJSONObject(i), attrTypeMap, cypher, alias));
			}
			return "(" + String.join(" or ", parts) + ")";
		}
		return buildWhereLeaf(condition, attrTypeMap, cypher, alias);
	}

	private String buildWhereLeaf(JSONObject condition, Map<String, String> attrTypeMap, CypherQuery cypher, String alias) {
		String field = condition.getString("field");
		String operator = condition.getString("operator");
		String type = attrTypeMap.get(field);
		String col = alias + "." + field;
		if ("is".equals(operator)) {
			return col + " is null";
		}
		if ("is not".equals(operator)) {
			return col + " is not null";
		}
		if ("between".equals(operator)) {
			JSONArray value = condition.getJSONArray("value");
			String low = cypher.next();
			String high = cypher.next();
			cypher.params.put(low, value.get(0));
			cypher.params.put(high, value.get(1));
			return "(" + col + " >= $" + low + " and " + col + " <= $" + high + ")";
		}
		if ("in".equals(operator)) {
			JSONArray value = condition.getJSONArray("value");
			String param = cypher.next();
			List<Object> list = new ArrayList<>();
			for (int i = 0; i < value.size(); i++) {
				list.add(value.get(i));
			}
			cypher.params.put(param, list);
			return col + " in $" + param;
		}
		if ("like".equals(operator) || "not like".equals(operator)) {
			String value = (String) condition.get("value");
			String param = cypher.next();
			cypher.params.put(param, likeToRegex(value));
			String predicate = col + " =~ $" + param;
			return "not like".equals(operator) ? "not " + predicate : predicate;
		}
		String param = cypher.next();
		cypher.params.put(param, condition.get("value"));
		String cypherOperator = "!=".equals(operator) ? "<>" : operator;
		return col + " " + cypherOperator + " $" + param;
	}

	/** One relationship definition; the edge is a real Neo4j relationship of this type between the two classes. */
	private record RelationshipDef(String type, String fromClass, String toClass) {
	}

	private RelationshipDef relationshipDef(String relationName, String sourceClassName, String targetClassName) throws Exception {
		@SuppressWarnings("unchecked")
		Map<String, Object> relationshipRule = jsonRule == null ? null : (Map<String, Object>) jsonRule.get("relationship_rule");
		@SuppressWarnings("unchecked")
		Map<String, Object> def = relationshipRule == null ? null : (Map<String, Object>) relationshipRule.get(relationName);
		if (def == null || !sourceClassName.equals(def.get("fromclass")) || !targetClassName.equals(def.get("toclass"))) {
			throw new Exception("Object class [" + sourceClassName + "] and object class [" + targetClassName
					+ "] have no relationship definition [" + relationName + "]");
		}
		return new RelationshipDef(relationName, sourceClassName, targetClassName);
	}

	/** The primary-key property of the plain class named {@code className}. */
	private String primaryKeyOf(String className) {
		@SuppressWarnings("unchecked")
		List<Map<String, Object>> classDefs = jsonRule == null ? null : (List<Map<String, Object>>) jsonRule.get("classDef");
		if (classDefs != null) {
			for (Map<String, Object> classDef : classDefs) {
				if (className.equals(classDef.get("className"))) {
					return DslUtil.getPrimaryKey(classDef);
				}
			}
		}
		return "id";
	}

	@Override
	public void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		RelationshipDef rel = relationshipDef(relationName, sourceClassName, targetClassName);
		String prefix = inSandbox(namespace) ? namespace : "";
		CypherQuery cypher = new CypherQuery();
		String sourceParam = cypher.next();
		String targetParam = cypher.next();
		cypher.params.put(sourceParam, sourceObjId);
		cypher.params.put(targetParam, targetObjId);
		cypher.text = "match (s:`" + sandboxClassName(prefix, rel.fromClass()) + "`), (t:`" + sandboxClassName(prefix, rel.toClass())
				+ "`) where s." + primaryKeyOf(rel.fromClass()) + " = $" + sourceParam
				+ " and t." + primaryKeyOf(rel.toClass()) + " = $" + targetParam
				+ " merge (s)-[:`" + rel.type() + "`]->(t)";
		executeWrite(cypher);
	}

	@Override
	public void deleteEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		RelationshipDef rel = relationshipDef(relationName, sourceClassName, targetClassName);
		String prefix = inSandbox(namespace) ? namespace : "";
		CypherQuery cypher = new CypherQuery();
		String sourceParam = cypher.next();
		String targetParam = cypher.next();
		cypher.params.put(sourceParam, sourceObjId);
		cypher.params.put(targetParam, targetObjId);
		cypher.text = "match (s:`" + sandboxClassName(prefix, rel.fromClass()) + "`)-[r:`" + rel.type() + "`]->(t:`" + sandboxClassName(prefix, rel.toClass())
				+ "`) where s." + primaryKeyOf(rel.fromClass()) + " = $" + sourceParam
				+ " and t." + primaryKeyOf(rel.toClass()) + " = $" + targetParam
				+ " delete r";
		executeWrite(cypher);
	}

	private void executeWrite(CypherQuery cypher) throws Exception {
		withSession(session -> {
			log.debug(cypher.text);
			session.run(cypher.text, cypher.params).consume();
			return null;
		});
	}

	@Override
	public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception {
		String fullClassName = (String) classDef.get("className");
		String pk = DslUtil.getPrimaryKey(classDef);
		CypherQuery cypher = new CypherQuery();
		String idParam = cypher.next();
		cypher.params.put(idParam, objectId);
		cypher.text = "match (n:`" + fullClassName + "`) where n." + pk + " = $" + idParam
				+ " return n." + attrName + " as v";
		JSONArray rows = queryCypher(cypher);
		if (rows == null || rows.isEmpty()) {
			throw new IllegalArgumentException("Object " + objectId + " of class " + fullClassName + " does not exist");
		}
		return DslUtil.parseVectorAttr(rows.getJSONObject(0).get("v"));
	}

	@Override
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao,
			DataRagConfig dataRagConfig, UserDataPermission permission) throws Exception {
		boolean inSandbox = inSandbox(sandboxId);
		if (inSandbox && SqlInterfaceReadCompiler.referencesInterface(dsl, jsonRule)) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"class",
					"Interface reads are not supported in a sandbox");
		}

		JSONArray dsls = new JSONArray();
		dsls.add(dsl);
		List<Map<String, Object>> classDefs = OntologyInterfaceRegistry.readTypes(jsonRule);
		String dslStr = DslUtil.normalizeClassNames(JSONArray.toJSONString(dsls, Feature.WriteMapNullValue), classDefs);
		dslStr = DslUtil.setConditionTimeColumnToCorrectFormat(dslStr, dataRagConfig.getDslMightTimeFormats(), classDefs, timeConditionsAsEpochMillis(), timeConditionZone());

		JSONObject dataMap = new JSONObject();
		DslExecutionResult result;
		JSONObject data;
		if (inSandbox) {
			classDefs = sandboxClasses(classDefs);
			var sandboxPermission = sandboxRows(sandboxId, classDefs, permission);
			jsonRule.put("classDef", classDefs);
			for (Map<String, Object> classDef : classDefs) {
				String className = sandboxClassName(sandboxId, (String) classDef.get("className"));
				classDef.put("className", className);
			}
			String sandboxDslStr = rewriteSandboxDsl(dslStr, sandboxId);
			result = HttpRequestUtil.executeDsl(dataRagConfig, this, sandboxDslStr, null, true, jsonRule, vectorResourceDao,
					sandboxPermission, DslExecutionMode.OPTIMIZED, domainId)[1];
			data = result.data();
		} else {
			result = HttpRequestUtil.executeDsl(dataRagConfig, this, dslStr, null, true, jsonRule, vectorResourceDao,
					permission, DslExecutionMode.OPTIMIZED, domainId)[1];
			data = result.data();
		}

		dataMap.putAll(data);
		if (result.failed()) {
			dataMap.put("error", ErrorText.queryError(result.failure().cause()));
		}
		return dataMap;
	}



}
