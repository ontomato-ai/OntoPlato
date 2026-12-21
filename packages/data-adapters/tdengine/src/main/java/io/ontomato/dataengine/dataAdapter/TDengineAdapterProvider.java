package io.ontomato.dataengine.dataAdapter;

import java.util.List;
import java.util.Map;

import io.ontomato.dataengine.config.DataRagConfig;

public class TDengineAdapterProvider implements DataAdapterProvider {

	@Override
	public String type() {
		return "tdengine";
	}

	@Override
	public String label() {
		return "TDengine";
	}

	@Override
	public boolean requiresJoinFields() {
		return true;
	}

	@Override
	public boolean supportsInterfaceReads() {
		return true;
	}

	@Override
	public List<String> connectionFields() {
		return List.of("url", "user", "password");
	}

	@Override
	public Map<String, String> connectionExamples() {
		return Map.of(
				"url", "jdbc:TAOS-WS://host:6041/db",
				"user", "root");
	}

	@Override
	public DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig,
			Map<String, Object> jsonRule) {
		return new TDengineAdapter(connection, jsonRule);
	}
}
