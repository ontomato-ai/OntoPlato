package io.ontomato.dataengine.dataAdapter;

import java.util.List;
import java.util.Map;
import java.util.TimeZone;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.config.DataRagConfig;

@Component
public class M3AdapterProvider implements DataAdapterProvider {

	/**
	 * The time zone an M3 time condition is converted in. M3 requires epoch millis, so this adapter
	 * must interpret a time zone; leave it unset to use the process default (the deployment zone).
	 */
	@Value("${ontomato.m3.timeConditionZone:}")
	private String timeConditionZone;

	@Override
	public String type() {
		return "m3";
	}

	@Override
	public String label() {
		return "M3";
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
		return Map.of("url", "m3.example.com:8080");
	}

	@Override
	public DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig, Map<String, Object> jsonRule) {
		@SuppressWarnings("unchecked")
		List<Map<String, Object>> classDefs = jsonRule == null ? null : (List<Map<String, Object>>) jsonRule.get("classDef");
		@SuppressWarnings("unchecked")
		Map<String, Object> relationshipRule = jsonRule == null ? null
				: (Map<String, Object>) jsonRule.get("relationship_rule");
		TimeZone zone = timeConditionZone == null || timeConditionZone.isBlank()
				? null : TimeZone.getTimeZone(timeConditionZone.trim());
		return new M3Adapter(connection, classDefs, zone, relationshipRule);
	}
}
