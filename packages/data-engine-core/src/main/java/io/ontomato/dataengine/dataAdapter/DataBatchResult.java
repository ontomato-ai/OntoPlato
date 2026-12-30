package io.ontomato.dataengine.dataAdapter;

/** Receipt for one data-ingestion batch. */
public record DataBatchResult(String adapterType, String operation, int requested, long affected) {
	public DataBatchResult {
		if (requested < 0) {
			throw new IllegalArgumentException("requested must not be negative");
		}
	}
}
