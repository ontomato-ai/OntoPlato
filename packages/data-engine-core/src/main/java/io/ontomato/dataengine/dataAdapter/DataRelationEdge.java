package io.ontomato.dataengine.dataAdapter;

/** One relationship edge to write or remove through a data-ingestion batch. */
public record DataRelationEdge(
		String relationName,
		String sourceClassName,
		String sourceId,
		String targetClassName,
		String targetId) {

	public DataRelationEdge {
		relationName = required(relationName, "relationName");
		sourceClassName = required(sourceClassName, "sourceClassName");
		sourceId = required(sourceId, "sourceId");
		targetClassName = required(targetClassName, "targetClassName");
		targetId = required(targetId, "targetId");
	}

	private static String required(String value, String field) {
		if (value == null || value.isBlank()) {
			throw new IllegalArgumentException(field + " is required");
		}
		return value.trim();
	}
}
