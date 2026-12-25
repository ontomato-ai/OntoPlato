package io.ontomato.dataengine.dataAdapter;

import java.util.List;
import java.util.Map;

import com.alibaba.fastjson2.JSONObject;

/** Relationship-aware extension to the stable adapter-facing DSL grammar contract. */
public final class DslJoinGrainGate {

	private DslJoinGrainGate() {
	}

	/** Validate a DSL with the ontology relationships available to the execution channel. */
	public static void validate(JSONObject dsl, List<Map<String, Object>> classDefs,
			Map<String, ?> relationshipRules) {
		DslGrammarValidator.validate(dsl, classDefs, relationshipRules);
	}
}
