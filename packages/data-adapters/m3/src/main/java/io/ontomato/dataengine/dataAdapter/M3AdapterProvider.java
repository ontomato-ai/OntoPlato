package io.ontomato.dataengine.dataAdapter;

import java.util.List;
import java.util.Map;
import java.util.TimeZone;

import io.ontomato.dataengine.config.DataRagConfig;

public class M3AdapterProvider implements DataAdapterProvider {

	@Override
	public String type() {
		return "m3";
	}

	@Override
	public String label() {
		return "M3";
	}

	/** M3 parses DSL in an external service whose query grammar cannot be extended here. */
	@Override
	public boolean supportsInterfaceReads() {
		return false;
	}

	@Override
	public boolean requiresJoinFields() {
		return false;
	}

	/** The M3 server's host:port, plus the company, user and password of its Basic credential. */
	@Override
	public List<String> connectionFields() {
		return List.of("url", "company", "user", "password");
	}

	@Override
	public Map<String, String> connectionExamples() {
		return Map.of("url", "192.0.2.72:8080");
	}

	@Override
	public DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig, Map<String, Object> jsonRule) {
		@SuppressWarnings("unchecked")
		List<Map<String, Object>> classDefs = jsonRule == null ? null : (List<Map<String, Object>>) jsonRule.get("classDef");
		@SuppressWarnings("unchecked")
		Map<String, Object> relationshipRule = jsonRule == null ? null
				: (Map<String, Object>) jsonRule.get("relationship_rule");
		String timeConditionZone = dataRagConfig == null ? null : dataRagConfig.getM3TimeConditionZone();
		TimeZone zone = timeConditionZone == null || timeConditionZone.isBlank()
				? null : TimeZone.getTimeZone(timeConditionZone.trim());
		return new M3Adapter(connection, classDefs, zone, relationshipRule);
	}
}
