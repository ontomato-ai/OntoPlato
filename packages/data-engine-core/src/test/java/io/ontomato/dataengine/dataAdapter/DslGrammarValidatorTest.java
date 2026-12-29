package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * The L1 grammar gate: a {@code timeseries} condition must name a {@code bucket} attribute. This is a
 * property of the DSL, not of any data source, so it is rejected as {@code INVALID_GRAMMAR} before an
 * adapter is asked to render it.
 */
class DslGrammarValidatorTest {

	private static final List<Map<String, Object>> CLASS_DEFS = List.of(Map.of("className", "/Sensor", "attrs",
			List.of(Map.of("name", "id", "type", "varchar"), Map.of("name", "name", "type", "varchar"),
					Map.of("name", "reading", "type", "bucket"))));
	private static final List<Map<String, Object>> GRAIN_CLASS_DEFS = List.of(
			Map.of("className", "/Parent", "attrs", List.of(
					Map.of("name", "pid", "type", "varchar", "primaryKey", true),
					Map.of("name", "amount", "type", "decimal"))),
			Map.of("className", "/Child", "attrs", List.of(
					Map.of("name", "id", "type", "varchar", "primaryKey", true),
					Map.of("name", "parent_id", "type", "varchar"),
					Map.of("name", "value", "type", "decimal"))));
	private static final Map<String, Object> GRAIN_RELATIONSHIPS = Map.of("parent_has_child", Map.of(
			"type", "fk", "fromclass", "/Parent", "toclass", "/Child", "fromField", "pid", "toField", "parent_id"));

	private static JSONObject joinedAggregate(String sourceField, String function, boolean distinct) {
		JSONObject aggregate = JSONObject.of("variable", "joined", "field", sourceField, "function", function, "as", "result");
		if (distinct) aggregate.put("distinct", true);
		return JSON.parseObject("""
				{"answer":{"steps":[
				  {"graph":{"patterns":[{"objects":[
				    {"idx":0,"variable":"parent","class":"/Parent"},
				    {"idx":1,"variable":"child","class":"/Child"}],
				    "relationship":[{"from":0,"to":1,"type":["parent_has_child"],"min_hops":1,"max_hops":1}]}]},
			   "output":{"to_user":false,"save_table":"joined","fields":[
				     {"variable":"parent","field":"pid","as":"parent_id"},
				     {"variable":"parent","field":"amount","as":"parent_amount"},
				     {"variable":"child","field":"value","as":"child_value"}]}},
			  {"graph":{"patterns":[{"objects":[{"idx":0,"variable":"joined","class":"joined"}]}]},
			   "output":{"to_user":true,"fields":[%s]}}]}}""".formatted(aggregate));
	}

	@Test
	void aParentMeasureCannotBeAggregatedAfterAProvenOneToManyJoin() {
		for (String function : List.of("sum", "avg", "count")) {
			var failure = assertThrows(DslContractViolationException.class,
					() -> DslGrammarValidator.validate(joinedAggregate("parent_amount", function, false),
							GRAIN_CLASS_DEFS, GRAIN_RELATIONSHIPS));
			assertEquals("steps[1].output.fields[0].function", failure.getViolations().getFirst().getDslPath());
			assertTrue(failure.getMessage().contains("/Parent"), failure.getMessage());
		}
	}

	@Test
	void childMeasureAndDistinctParentKeyCountRemainValidAfterAOneToManyJoin() {
		assertDoesNotThrow(() -> DslGrammarValidator.validate(joinedAggregate("child_value", "sum", false),
				GRAIN_CLASS_DEFS, GRAIN_RELATIONSHIPS));
		assertDoesNotThrow(() -> DslGrammarValidator.validate(joinedAggregate("parent_id", "count", true),
				GRAIN_CLASS_DEFS, GRAIN_RELATIONSHIPS));
	}

	@Test
	void aReversedForeignKeyDeclarationStillFindsTheUniqueParentEndpoint() {
		var reversed = Map.of("parent_has_child", Map.of("type", "fk", "fromclass", "/Child", "toclass", "/Parent",
				"fromField", "parent_id", "toField", "pid"));
		assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(joinedAggregate("parent_amount", "sum", false),
						GRAIN_CLASS_DEFS, reversed));
	}

	@Test
	void groupingByTheUniqueEndKeyRestoresItsGrainBeforeAggregation() {
		JSONObject query = joinedAggregate("parent_amount", "sum", false);
		JSONObject output = query.getJSONObject("answer").getJSONArray("steps").getJSONObject(1).getJSONObject("output");
		output.getJSONArray("fields").add(0, JSONObject.of("variable", "joined", "field", "parent_id", "as", "parent_id"));
		output.put("save_table", "grouped");
		output.put("group_by", JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", "joined", "field", "parent_id"))));

		assertDoesNotThrow(() -> DslGrammarValidator.validate(query, GRAIN_CLASS_DEFS, GRAIN_RELATIONSHIPS));
	}

	@Test
	void arithmeticOfAGroupedParentFieldKeepsTheRestoredGrain() {
		JSONObject query = joinedAggregate("parent_amount", "sum", false);
		JSONArray steps = query.getJSONObject("answer").getJSONArray("steps");
		JSONObject grouped = steps.getJSONObject(1);
		grouped.getJSONObject("output").put("to_user", false);
		grouped.getJSONObject("output").put("save_table", "grouped");
		grouped.getJSONObject("output").put("fields", JSONArray.of(
				JSONObject.of("variable", "joined", "field", "parent_id", "as", "parent_id"),
				JSONObject.of("variable", "joined", "field", "parent_amount", "as", "parent_amount"),
				JSONObject.of("expr", "joined.parent_amount * 2", "as", "double_amount")));
		grouped.getJSONObject("output").put("group_by", JSONObject.of("fields", JSONArray.of(
				JSONObject.of("variable", "joined", "field", "parent_id"),
				JSONObject.of("variable", "joined", "field", "parent_amount"))));
		steps.add(JSON.parseObject("""
				{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"grouped","class":"grouped"}]}]},
				 "output":{"to_user":true,"fields":[{"variable":"grouped","field":"double_amount","function":"sum","as":"result"}]}}"""));

		assertDoesNotThrow(() -> DslGrammarValidator.validate(query, GRAIN_CLASS_DEFS, GRAIN_RELATIONSHIPS));
	}

	@Test
	void arithmeticProjectionCarriesJoinGrainRiskAcrossTemporaryTables() {
		JSONObject query = joinedAggregate("parent_amount", "sum", false);
		JSONArray steps = query.getJSONObject("answer").getJSONArray("steps");
		JSONObject calculation = steps.getJSONObject(1);
		calculation.getJSONObject("output").put("to_user", false);
		calculation.getJSONObject("output").put("save_table", "calculated");
		calculation.getJSONObject("output").put("fields", JSONArray.of(
				JSONObject.of("expr", "joined.parent_amount * 2", "as", "doubled")));
		steps.add(JSON.parseObject("""
				{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"calculated","class":"calculated"}]}]},
				 "output":{"to_user":true,"fields":[{"variable":"calculated","field":"doubled","function":"sum","as":"result"}]}}"""));

		var failure = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(query, GRAIN_CLASS_DEFS, GRAIN_RELATIONSHIPS));
		assertEquals("steps[2].output.fields[0].function", failure.getViolations().getFirst().getDslPath());
	}

	@Test
	void grainGuardDoesNotAssumeUnknownOrOneToOneRelationshipsMultiplyRows() {
		JSONObject query = joinedAggregate("parent_amount", "sum", false);
		assertDoesNotThrow(() -> DslGrammarValidator.validate(query, GRAIN_CLASS_DEFS,
				Map.of("parent_has_child", Map.of("type", "graph", "fromclass", "/Parent", "toclass", "/Child"))));
		assertDoesNotThrow(() -> DslGrammarValidator.validate(query, GRAIN_CLASS_DEFS,
				Map.of("parent_has_child", Map.of("type", "fk", "fromclass", "/Parent", "toclass", "/Child",
						"fromField", "id", "toField", "id"))));
	}

	private static JSONObject timeseriesDsl(String className, String field) {
		return JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"variable":"s","class":"%s",
				  "conditions":{"timeseries":{"properties":{"and":[{"field":"%s",
				    "conditions":[{"metric":"name","value":"load"}]}]}}}}]}]},
				  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}""".formatted(className, field));
	}

	@Test
	void duplicateObjectIndexIsRejectedAtTheRepeatedObject() {
		JSONObject dsl = JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[
				  {"idx":0,"variable":"s","class":"/Sensor"},
				  {"idx":0,"variable":"t","class":"/Sensor"}
				]}]},"output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}
				""");
		DslContractViolationException failure = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(dsl, CLASS_DEFS));
		var violation = failure.getViolations().get(0);
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, violation.getCode());
		assertEquals("steps[0].patterns[0].objects[1].idx", violation.getDslPath());
	}

	@Test
	void aBucketFieldPassesTheGate() {
		assertDoesNotThrow(() -> DslGrammarValidator.validate(timeseriesDsl("/Sensor", "reading"), CLASS_DEFS));
	}

	@Test
	void aNonBucketFieldIsRejectedAsInvalidGrammar() {
		DslContractViolationException e = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(timeseriesDsl("/Sensor", "name"), CLASS_DEFS));
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, e.getViolations().get(0).getCode());
		assertTrue(e.getViolations().get(0).getDslPath().contains("conditions.timeseries"), e.getMessage());
	}

	@Test
	void anUndefinedAttributeIsRejected() {
		DslContractViolationException e = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(timeseriesDsl("/Sensor", "nope"), CLASS_DEFS));
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, e.getViolations().get(0).getCode());
		assertTrue(e.getMessage().contains("not defined"), e.getMessage());
	}

	@Test
	void aDslWithoutTimeseriesPassesTheGate() {
		JSONObject dsl = JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"variable":"s","class":"/Sensor"}]}]},
				  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}""");
		assertDoesNotThrow(() -> DslGrammarValidator.validate(dsl, CLASS_DEFS));
	}

	/** An unknown class is a different failure; the gate must not disguise it as a grammar error. */
	@Test
	void anUnknownClassIsLeftToTheOtherChecks() {
		assertDoesNotThrow(() -> DslGrammarValidator.validate(timeseriesDsl("/Missing", "name"), CLASS_DEFS));
	}

	@Test
	void aSqlExpressionInAnOutputFieldIsRejectedWithItsFieldPath() {
		JSONObject dsl = JSON.parseObject("""
				{"answer":{"steps":[
				 {"graph":{"patterns":[{"objects":[{"idx":0,"variable":"p","class":"/person"}]}],"pattern_logic":"and"},
				  "output":{"fields":[{"as":"person_id","variable":"p","field":"id"},{"as":"person_status","variable":"p","field":"status"}],"to_user":false,"save_table":"/person_all"}},
				 {"graph":{"patterns":[{"objects":[{"class":"/person_all","variable":"t"}]}],"pattern_logic":"and"},
				  "output":{"fields":[{"as":"all_person_count","variable":"t","field":"person_id","function":"count","distinct":true},
				   {"as":"active_person_count","expr":"SUM(CASE WHEN t.person_status = 'active' THEN 1 ELSE 0 END)"}],"to_user":true}}]}}""");

		DslContractViolationException e = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(dsl, CLASS_DEFS));

		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, e.getViolations().get(0).getCode());
		assertEquals("steps[1].output.fields[1].expr", e.getViolations().get(0).getDslPath());
	}

	@Test
	void anOutputFieldWithoutVariableFieldOrExprIsRejected() {
		JSONObject dsl = JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"variable":"s","class":"/Sensor"}]}]},
				  "output":{"fields":[{"as":"count"}]}}]}}""");

		DslContractViolationException e = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(dsl, CLASS_DEFS));

		assertEquals("steps[0].output.fields[0]", e.getViolations().get(0).getDslPath());
	}

	@Test
	void arithmeticExprAfterATemporaryTablePassesTheGate() {
		JSONObject dsl = JSON.parseObject("""
				{"answer":{"steps":[
				 {"graph":{"patterns":[{"objects":[{"variable":"s","class":"/Sensor"}]}]},
				  "output":{"fields":[{"variable":"s","field":"id","as":"id"}],"save_table":"/sensor_tmp"}},
				 {"graph":{"patterns":[{"objects":[{"variable":"t","class":"/sensor_tmp"}]}]},
				  "output":{"fields":[{"expr":"t.id / 2 + 1","as":"half"}]}}]}}""");

		assertDoesNotThrow(() -> DslGrammarValidator.validate(dsl, CLASS_DEFS));
	}

	@Test
	void conditionsOutsidePropertiesAreRejectedInsteadOfIgnored() {
		var dsl = com.alibaba.fastjson2.JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"p","class":"/person",
				  "conditions":{"operator":"logic","and":[{"field":"status","operator":"=","value":"x"}]}}]}]},
				  "output":{"to_user":true,"fields":[{"as":"n","variable":"p","field":"id","function":"count"}]}}]}}
				""");
		var error = org.junit.jupiter.api.Assertions.assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(dsl, java.util.List.of()));
		org.junit.jupiter.api.Assertions.assertTrue(error.getMessage().contains("conditions.properties"), error.getMessage());
	}

	/** The 2026-11-28 regression's question 5: a party filter written on the temporary table was silently dropped. */
	private static JSONObject twoStepDsl(String secondStepConditions) {
		return JSON.parseObject("""
				{"answer":{"steps":[
				  {"graph":{"patterns":[{"objects":[{"variable":"p","class":"/Person",
				    "conditions":{"properties":{"field":"status","operator":"=","value":"active"}}}]}]},
				   "output":{"to_user":false,"save_table":"/t1","fields":[{"variable":"p","field":"id","as":"id"},
				     {"variable":"p","field":"polity","as":"polity"}]}},
				  {"graph":{"patterns":[{"objects":[{"variable":"t","class":"/t1"%s}]}]},
				   "output":{"to_user":true,"fields":[{"variable":"t","field":"id","as":"headcount","function":"count"}]}}]}}"""
				.formatted(secondStepConditions));
	}

	@Test
	void aConditionOnATemporaryTableIsRejectedAtItsStep() {
		DslContractViolationException e = assertThrows(DslContractViolationException.class, () -> DslGrammarValidator
				.validate(twoStepDsl(",\"conditions\":{\"properties\":{\"field\":\"polity\",\"operator\":\"=\",\"value\":\"party member\"}}"),
						List.of()));
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, e.getViolations().get(0).getCode());
		assertEquals("steps[1].patterns[0].objects[0].conditions", e.getViolations().get(0).getDslPath());
		assertTrue(e.getMessage().contains("Filter the objects in steps[0]"), e.getMessage());
	}

	@Test
	void aTemporaryTableWithoutConditionsPassesTheGate() {
		assertDoesNotThrow(() -> DslGrammarValidator.validate(twoStepDsl(""), List.of()));
		assertDoesNotThrow(() -> DslGrammarValidator.validate(twoStepDsl(",\"conditions\":{\"properties\":{}}"), List.of()));
	}

	@ParameterizedTest
	@CsvSource({"function, .fields[0].function", "distinct, .fields[0].distinct", "group_by, .group_by"})
	void calculationIsRejectedInAnyStepWithMultipleObjects(String calculation, String path) {
		var object = JSONObject.of("class", "/Person", "variable", "p", "idx", 0);
		var pattern = JSONObject.of("objects", JSONArray.of(object));
		var graph = JSONObject.of("patterns", JSONArray.of(pattern));
		var field = JSONObject.of("as", "result", "variable", "p", "field", "id");
		var output = JSONObject.of("fields", JSONArray.of(field));
		switch (calculation) {
			case "function" -> field.put("function", "count");
			case "distinct" -> field.put("distinct", true);
			case "group_by" -> output.put("group_by", JSONObject.of("fields",
					JSONArray.of(JSONObject.of("variable", "p", "field", "id"))));
		}
		var query = JSONObject.of("answer", JSONObject.of("steps",
				JSONArray.of(JSONObject.of("graph", graph, "output", output))));
		assertDoesNotThrow(() -> DslGrammarValidator.validate(query, List.of()));

		pattern.getJSONArray("objects").add(JSONObject.of("class", "/Department", "variable", "d", "idx", 1));
		var failure = assertThrows(DslContractViolationException.class, () -> DslGrammarValidator.validate(query, List.of()));
		var violation = failure.getViolations().getFirst();
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, violation.getCode());
		assertEquals("steps[0].output" + path, violation.getDslPath());
		assertTrue(failure.getMessage().contains("temporary table"), failure.getMessage());

		query.getJSONObject("answer").getJSONArray("steps")
				.add(twoStepDsl("").getJSONObject("answer").getJSONArray("steps").getJSONObject(1));
		var twoStepFailure = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(query, List.of()));
		assertEquals(violation.getDslPath(), twoStepFailure.getViolations().getFirst().getDslPath());
	}

	@Test
	void arrayConditionsPropertiesIsRejectedInsteadOfSilentlyIgnored() {
		// conditions.properties written as an array used to be returned as null by fastjson
		// getJSONObject("properties") and silently dropped as an unconditional query.
		JSONObject dsl = JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"p","class":"/Sensor",
				  "conditions":{"properties":[
				    {"field":"status","operator":"=","value":"active"},
				    {"field":"age","operator":"is not"}
				  ]}}]}]},
				  "output":{"to_user":true,"fields":[{"as":"n","variable":"p","field":"id","function":"count"}]}}]}}
				""");
		DslContractViolationException failure = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(dsl, CLASS_DEFS));
		var violation = failure.getViolations().getFirst();
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, violation.getCode());
		assertEquals("steps[0].patterns[0].objects[0].conditions.properties", violation.getDslPath());
		assertTrue(failure.getMessage().contains("not an array"), failure.getMessage());
		assertTrue(failure.getMessage().contains("\"operator\":\"logic\""), failure.getMessage());
	}

	@Test
	void nonObjectConditionsAndPropertiesShapesAreRejected() throws Exception {
		List<String> invalidSnippets = List.of(
				"\"conditions\":[{\"field\":\"name\",\"operator\":\"=\",\"value\":\"a\"}]",
				"\"conditions\":\"name = a\"",
				"\"conditions\":{\"properties\":[]}",
				"\"conditions\":{\"properties\":\"status=active\"}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\"}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"and\":[]}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"and\":{\"field\":\"name\",\"operator\":\"=\",\"value\":\"a\"}}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"and\":[{\"field\":\"name\",\"operator\":\"=\",\"value\":\"a\"}],\"or\":[{\"field\":\"id\",\"operator\":\"=\",\"value\":\"1\"}]}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"and\":[{\"field\":\"name\",\"operator\":\"=\",\"value\":\"a\"}],\"field\":\"extra\"}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"and\":[[]]}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"and\":[{}]}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"not\":[{\"field\":\"name\",\"operator\":\"=\",\"value\":\"a\"},{\"field\":\"id\",\"operator\":\"=\",\"value\":\"1\"}]}}",
				"\"conditions\":{\"properties\":{\"name\":\"a\"}}",
				"\"conditions\":{\"properties\":{\"field\":\"name\"}}",
				"\"conditions\":{\"vector\":[{\"field\":\"v\",\"query\":\"q\"}]}",
				"\"conditions\":{\"vector\":{\"field\":\"v\",\"query\":\"q\"}}",
				"\"conditions\":{\"vector\":{\"properties\":[{\"field\":\"v\",\"query\":\"q\"}]}}",
				"\"conditions\":{\"vector\":{\"properties\":{\"field\":\"v\",\"query\":\"q\"}}}",
				"\"conditions\":{\"vector\":{\"properties\":{\"not\":[{\"field\":\"v\",\"query\":\"q\"}]}}}",
				"\"conditions\":{\"timeseries\":[{\"field\":\"reading\"}]}",
				"\"conditions\":{\"timeseries\":{\"properties\":[{\"field\":\"reading\"}]}}",
				"\"conditions\":{\"text\":[\"hello\"]}",
				"\"conditions\":{\"text\":{\"fields\":[\"name\"]}}",
				"\"conditions\":{\"text\":{\"query\":\"hello\",\"slop\":1}}",
				"\"conditions\":{\"text\":{\"query\":\"hello\",\"fields\":\"name\"}}",
				"\"conditions\":{\"text\":{\"query\":\"hello\",\"fields\":[\"\"]}}",
				"\"conditions\":{\"text\":{\"query\":\"hello\",\"operator\":\"regex\"}}",
				"\"conditions\":{\"text\":{\"query\":\"hello\",\"boost\":\"high\"}}");
		for (String snippet : invalidSnippets) {
			JSONObject dsl = JSON.parseObject("""
					{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor",%s}]}]},
					  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}""".formatted(snippet));
			DslContractViolationException failure = assertThrows(DslContractViolationException.class,
					() -> DslGrammarValidator.validate(dsl, CLASS_DEFS), "Expected rejection for: " + snippet);
			assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR,
					failure.getViolations().getFirst().getCode(), snippet);
		}

		// Also verify Jackson-bound Map/List input (non-fastjson containers) is rejected.
		JSONObject jacksonBound = new com.fasterxml.jackson.databind.ObjectMapper().readValue("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor",
				  "conditions":{"properties":[{"field":"name","operator":"=","value":"a"}]}}]}]},
				  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}""", JSONObject.class);
		assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(jacksonBound, CLASS_DEFS));
	}

	@Test
	void validObjectConditionShapesPassTheGate() {
		List<String> validSnippets = List.of(
				"\"conditions\":{}",
				"\"conditions\":{\"properties\":{}}",
				"\"conditions\":{\"properties\":{\"field\":\"name\",\"operator\":\"=\",\"value\":\"a\"}}",
				"\"conditions\":{\"properties\":{\"field\":\"name\",\"operator\":\"is not\"}}",
				"\"conditions\":{\"properties\":{\"field\":\"name\",\"operator\":\"like\",\"value\":\"%a%\",\"escape\":\"!\"}}",
				"\"conditions\":{\"properties\":{\"operator\":\"logic\",\"and\":[{\"field\":\"name\",\"operator\":\"=\",\"value\":\"a\"},{\"operator\":\"logic\",\"or\":[{\"field\":\"id\",\"operator\":\"=\",\"value\":\"1\"},{\"operator\":\"logic\",\"not\":[{\"field\":\"id\",\"operator\":\"=\",\"value\":\"2\"}]}]}]}}",
				"\"conditions\":{\"vector\":{\"properties\":{\"operator\":\"logic\",\"and\":[{\"field\":\"vec\",\"query\":\"hello\",\"topK\":5}]}}}",
				"\"conditions\":{\"text\":{\"fields\":[\"name\"],\"query\":\"hello\",\"operator\":\"match\",\"boost\":1.0}}",
				"\"conditions\":{\"text\":{\"fields\":[],\"query\":\"hello\",\"operator\":\"phrase\",\"boost\":2.0}}",
				"\"conditions\":{\"text\":{\"query\":\"hello\",\"operator\":\"fuzzy\"}}");
		for (String snippet : validSnippets) {
			JSONObject dsl = JSON.parseObject("""
					{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor",%s}]}]},
					  "output":{"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}""".formatted(snippet));
			assertDoesNotThrow(() -> DslGrammarValidator.validate(dsl, CLASS_DEFS), "Expected valid: " + snippet);
		}
	}

	@Test
	void misplacedOrNonArrayHavingIsRejectedWhileValidGroupByHavingPasses() {
		JSONObject outputLevelHaving = JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor"}]}]},
				  "output":{"fields":[{"variable":"s","field":"name","as":"name"},{"variable":"s","field":"id","function":"count","as":"c"}],
				    "group_by":{"fields":[{"variable":"s","field":"name"}]},
				    "having":[{"variable":"s","field":"id","function":"count","operator":">","value":1}]}}]}}""");
		assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(outputLevelHaving, CLASS_DEFS));

		JSONObject objectHaving = JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor"}]}]},
				  "output":{"fields":[{"variable":"s","field":"name","as":"name"},{"variable":"s","field":"id","function":"count","as":"c"}],
				    "group_by":{"fields":[{"variable":"s","field":"name"}],
				      "having":{"variable":"s","field":"id","function":"count","operator":">","value":1}}}}]}}""");
		assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(objectHaving, CLASS_DEFS));

		JSONObject validHaving = JSON.parseObject("""
				{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"/Sensor"}]}]},
				  "output":{"fields":[{"variable":"s","field":"name","as":"name"},{"variable":"s","field":"id","function":"count","as":"c"}],
				    "group_by":{"fields":[{"variable":"s","field":"name"}],
				      "having":[{"variable":"s","field":"id","function":"count","operator":">","value":1}]}}}]}}""");
		assertDoesNotThrow(() -> DslGrammarValidator.validate(validHaving, CLASS_DEFS));
	}

}
