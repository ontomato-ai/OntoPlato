package io.ontomato.dataengine.dataAdapter;

import java.util.List;
import java.util.Locale;

/**
 * Explicit physical-schema changes paired one-for-one with an ontology-model migration.
 *
 * <p>Unlike materialization, these operations can change existing names or types and are never
 * inferred from a model diff. The caller names the exact technical rename or type change, and
 * the database remains the final authority on whether stored values can convert.</p>
 */
public final class SchemaMigration {

	private SchemaMigration() {
	}

	public enum Kind {
		RENAME_TABLE,
		RENAME_COLUMN,
		CHANGE_COLUMN_TYPE;

		public static Kind parse(String value) {
			if (value == null || value.isBlank()) {
				throw new IllegalArgumentException("Migration kind is required");
			}
			return switch (value.trim().toLowerCase(Locale.ROOT)) {
				case "rename_table" -> RENAME_TABLE;
				case "rename_column" -> RENAME_COLUMN;
				case "change_column_type", "change_type" -> CHANGE_COLUMN_TYPE;
				default -> throw new IllegalArgumentException(
						"Unsupported schema migration kind: " + value
								+ ". Expected rename_table, rename_column, or change_column_type");
			};
		}
	}

	/**
	 * One explicitly requested migration.
	 *
	 * @param kind          operation kind
	 * @param className     current technical class name
	 * @param attributeName current technical attribute name for column migrations
	 * @param newName       new class/attribute name for rename operations
	 * @param newType       new ontology attribute type for {@link Kind#CHANGE_COLUMN_TYPE}
	 */
	public record Operation(Kind kind, String className, String attributeName, String newName, String newType) {
		public Operation {
			if (kind == null) {
				throw new IllegalArgumentException("Migration kind is required");
			}
			className = trim(className);
			attributeName = trim(attributeName);
			newName = trim(newName);
			newType = trim(newType);
			switch (kind) {
				case RENAME_TABLE -> {
					require(className, "className");
					require(newName, "newName");
				}
				case RENAME_COLUMN -> {
					require(className, "className");
					require(attributeName, "attributeName");
					require(newName, "newName");
				}
				case CHANGE_COLUMN_TYPE -> {
					require(className, "className");
					require(attributeName, "attributeName");
					require(newType, "newType");
				}
			}
		}

		public static Operation renameTable(String className, String newName) {
			return new Operation(Kind.RENAME_TABLE, className, null, newName, null);
		}

		public static Operation renameColumn(String className, String attributeName, String newName) {
			return new Operation(Kind.RENAME_COLUMN, className, attributeName, newName, null);
		}

		public static Operation changeType(String className, String attributeName, String newType) {
			return new Operation(Kind.CHANGE_COLUMN_TYPE, className, attributeName, null, newType);
		}

		private static String trim(String value) {
			return value == null ? null : value.trim();
		}

		private static void require(String value, String field) {
			if (value == null || value.isEmpty()) {
				throw new IllegalArgumentException(field + " is required");
			}
		}
	}

	public record Applied(Operation operation, String physicalTarget, String detail) {
	}

	public record Result(String adapterType, List<Applied> applied) {
		public Result {
			applied = applied == null ? List.of() : List.copyOf(applied);
		}
	}
}
