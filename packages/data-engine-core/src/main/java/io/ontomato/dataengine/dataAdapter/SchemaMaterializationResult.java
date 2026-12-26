package io.ontomato.dataengine.dataAdapter;

import java.util.List;

/**
 * What an explicit physical-schema materialization created or found already in place.
 *
 * <p>Materialization is additive: it never drops tables or columns and never changes existing
 * column types. Keeping the result structured makes repeated calls auditable and lets callers
 * tell a real schema change from an idempotent no-op.</p>
 */
public record SchemaMaterializationResult(
		String adapterType,
		List<String> createdTables,
		List<String> existingTables,
		List<ColumnAddition> addedColumns,
		List<String> createdRelationshipTables,
		List<String> existingRelationshipTables) {

	public SchemaMaterializationResult {
		createdTables = createdTables == null ? List.of() : List.copyOf(createdTables);
		existingTables = existingTables == null ? List.of() : List.copyOf(existingTables);
		addedColumns = addedColumns == null ? List.of() : List.copyOf(addedColumns);
		createdRelationshipTables = createdRelationshipTables == null ? List.of() : List.copyOf(createdRelationshipTables);
		existingRelationshipTables = existingRelationshipTables == null ? List.of() : List.copyOf(existingRelationshipTables);
	}

	public record ColumnAddition(String table, String column, String type) {
	}
}
