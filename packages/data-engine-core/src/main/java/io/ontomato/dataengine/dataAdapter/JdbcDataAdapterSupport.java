package io.ontomato.dataengine.dataAdapter;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.util.DslUtil;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.Date;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * JDBC-only implementation shared by built-in and external relational adapters.
 *
 * <p>The support deliberately works from ontology declarations and never accepts raw SQL
 * from callers. Materialization adds missing tables and nullable columns without dropping
 * anything; migrations execute only named rename/type operations; ingestion writes use
 * bound parameters and one transaction per request.</p>
 */
public final class JdbcDataAdapterSupport {

	private static final Pattern UNQUOTED_IDENTIFIER =
			Pattern.compile("[A-Za-z_\\x80-\\x{10FFFF}][A-Za-z_0-9$\\x80-\\x{10FFFF}]*");

	private JdbcDataAdapterSupport() {
	}

	public static SchemaMaterializationResult materialize(DataAdapter adapter, Map<String, Object> jsonRule,
			List<String> classNames, List<String> relationshipNames) {
		List<String> requestedClasses = normalizedNames(classNames);
		List<String> requestedRelationships = normalizedNames(relationshipNames);
		Map<String, Map<String, Object>> classes = classesByName(jsonRule);
		Map<String, Object> relationshipRules = relationshipRules(jsonRule);

		for (String className : requestedClasses) {
			if (!classes.containsKey(className)) {
				throw new IllegalArgumentException("Unknown ontology class: " + className);
			}
		}
		for (String relationName : requestedRelationships) {
			if (!relationshipRules.containsKey(relationName)) {
				throw new IllegalArgumentException("Unknown ontology relationship: " + relationName);
			}
		}

		return withConnection(adapter, (connection, dialect) -> {
			List<String> createdTables = new ArrayList<>();
			List<String> existingTables = new ArrayList<>();
			List<SchemaMaterializationResult.ColumnAddition> addedColumns = new ArrayList<>();
			List<String> createdRelationships = new ArrayList<>();
			List<String> existingRelationships = new ArrayList<>();

			for (String className : requestedClasses) {
				Map<String, Object> classDef = classes.get(className);
				List<ColumnDefinition> columns = columns(classDef);
				ColumnDefinition primaryKey = primaryKey(classDef, columns);
				String physicalName = dialect.physicalTableName(adapter.sandboxClassName("", className));
				TableRef table = findTable(connection, dialect, physicalName);
				if (table == null) {
					createClassTable(connection, dialect, physicalName, columns, primaryKey);
					createdTables.add(physicalName);
					continue;
				}
				existingTables.add(table.name());
				Map<String, String> actualColumns = columns(connection, table);
				for (ColumnDefinition column : columns) {
					String physicalColumn = dialect.physicalName(column.name());
					if (findColumnKey(actualColumns, physicalColumn) == null) {
						addColumn(connection, dialect, table, physicalColumn, column.type());
						addedColumns.add(new SchemaMaterializationResult.ColumnAddition(
								table.name(), physicalColumn, column.type()));
					}
				}
			}

			for (String relationName : requestedRelationships) {
				OntologyRelation relation = OntologyRelation.of(relationName,
						relationshipRules.get(relationName), "relationship_rule[" + relationName + "]");
				if (!relation.junction()) {
					if (OntologyRelation.KIND_GRAPH.equals(relation.kind())) {
						throw new IllegalArgumentException("Relationship [" + relationName
								+ "] is a graph relationship and cannot be materialized in a relational database");
					}
					continue;
				}
				String physicalName = dialect.physicalTableName(adapter.sandboxClassName("", relation.linkTable()));
				TableRef table = findTable(connection, dialect, physicalName);
				if (table == null) {
					createJunctionTable(connection, dialect, physicalName, relation, classes);
					createdRelationships.add(physicalName);
					continue;
				}
				existingRelationships.add(table.name());
				Map<String, String> actualColumns = columns(connection, table);
				List<ColumnDefinition> linkColumns = junctionColumns(relation, classes);
				for (ColumnDefinition column : linkColumns) {
					String physicalColumn = dialect.physicalName(column.name());
					if (findColumnKey(actualColumns, physicalColumn) == null) {
						addColumn(connection, dialect, table, physicalColumn, column.type());
						addedColumns.add(new SchemaMaterializationResult.ColumnAddition(
								table.name(), physicalColumn, column.type()));
					}
				}
			}

			return new SchemaMaterializationResult(dialect.id(), createdTables, existingTables, addedColumns,
					createdRelationships, existingRelationships);
		});
	}

	public static SchemaMigration.Result migrate(DataAdapter adapter, Map<String, Object> jsonRule,
			List<SchemaMigration.Operation> operations) {
		if (operations == null || operations.isEmpty()) {
			return new SchemaMigration.Result(adapter.getClass().getSimpleName(), List.of());
		}
		Map<String, Map<String, Object>> classes = classesByName(jsonRule);
		return inTransaction(adapter, (connection, dialect) -> {
			List<SchemaMigration.Applied> applied = new ArrayList<>();
			for (SchemaMigration.Operation operation : operations) {
				Map<String, Object> classDef = classes.get(operation.className());
				if (classDef == null) {
					throw new IllegalArgumentException("Unknown ontology class: " + operation.className());
				}
				String oldTableName = dialect.physicalTableName(adapter.sandboxClassName("", operation.className()));
				TableRef table = findTable(connection, dialect, oldTableName);
				if (table == null) {
					throw new IllegalArgumentException("Physical table does not exist for class ["
							+ operation.className() + "]: " + oldTableName);
				}
				switch (operation.kind()) {
					case RENAME_TABLE -> {
						String newTableName = dialect.physicalTableName(
								adapter.sandboxClassName("", operation.newName()));
						renameTable(connection, dialect, table, newTableName);
						applied.add(new SchemaMigration.Applied(operation, table.displayName(),
								"renamed table to " + newTableName));
					}
					case RENAME_COLUMN -> {
						assertAttribute(classDef, operation.attributeName());
						String oldColumn = dialect.physicalName(operation.attributeName());
						String newColumn = dialect.physicalName(operation.newName());
						renameColumn(connection, dialect, table, oldColumn, newColumn);
						applied.add(new SchemaMigration.Applied(operation, table.displayName(),
								"renamed column " + oldColumn + " to " + newColumn));
					}
					case CHANGE_COLUMN_TYPE -> {
						Map<String, Object> attribute = assertAttribute(classDef, operation.attributeName());
						String column = dialect.physicalName(operation.attributeName());
						String newType = operation.newType();
						dialect.columnType(newType);
						changeColumnType(connection, dialect, table, column, newType);
						// The model mutation is persisted by the owning service after these DDL calls.
						applied.add(new SchemaMigration.Applied(operation, table.displayName(),
								"changed column " + column + " from " + attribute.get("type") + " to " + newType));
					}
				}
			}
			return new SchemaMigration.Result(dialect.id(), applied);
		});
	}

	public static DataBatchResult batchUpsertObjects(DataAdapter adapter, String namespace,
			Map<String, Object> classDef, List<Map<String, Object>> objects) {
		List<Map<String, Object>> rows = objects == null ? List.of() : objects;
		if (rows.isEmpty()) {
			return new DataBatchResult(adapter.getClass().getSimpleName(), "upsert", 0, 0);
		}
		List<ColumnDefinition> columns = columns(classDef);
		ColumnDefinition primaryKey = primaryKey(classDef, columns);
		Map<String, ColumnDefinition> byName = columns.stream()
				.collect(java.util.stream.Collectors.toMap(ColumnDefinition::name, value -> value,
						(first, ignored) -> first, LinkedHashMap::new));

		List<RowBatch> batches = groupRows(rows, columns, primaryKey, byName);
		return inTransaction(adapter, (connection, dialect) -> {
			String tableName = dialect.physicalTableName(
					adapter.sandboxClassName(namespace, String.valueOf(classDef.get("className"))));
			TableRef table = requireTable(connection, dialect, tableName, classDef.get("className"));
			boolean uniquePrimaryKey = hasPrimaryKey(connection, table, dialect.physicalName(primaryKey.name()));
			long affected = 0;
			for (RowBatch batch : batches) {
				affected += upsertBatch(connection, dialect, table, batch, primaryKey, uniquePrimaryKey);
			}
			return new DataBatchResult(dialect.id(), "upsert", rows.size(), affected);
		});
	}

	public static DataBatchResult batchDeleteObjects(DataAdapter adapter, String namespace,
			Map<String, Object> classDef, List<Map<String, Object>> keys) {
		List<Map<String, Object>> rows = keys == null ? List.of() : keys;
		if (rows.isEmpty()) {
			return new DataBatchResult(adapter.getClass().getSimpleName(), "delete", 0, 0);
		}
		List<ColumnDefinition> columns = columns(classDef);
		ColumnDefinition primaryKey = primaryKey(classDef, columns);
		for (int i = 0; i < rows.size(); i++) {
			Map<String, Object> key = rows.get(i);
			if (key == null || !key.containsKey(primaryKey.name()) || blank(key.get(primaryKey.name()))) {
				throw new IllegalArgumentException("keys[" + i + "] must contain primary key [" + primaryKey.name() + "]");
			}
		}
		return inTransaction(adapter, (connection, dialect) -> {
			String tableName = dialect.physicalTableName(
					adapter.sandboxClassName(namespace, String.valueOf(classDef.get("className"))));
			TableRef table = requireTable(connection, dialect, tableName, classDef.get("className"));
			String pk = dialect.physicalName(primaryKey.name());
			String sql = "delete from " + qualified(connection, table) + " where " + quote(connection, pk) + " = ?";
			long affected = 0;
			try (PreparedStatement statement = connection.prepareStatement(sql)) {
				for (Map<String, Object> key : rows) {
					bind(statement, 1, primaryKey.type(), key.get(primaryKey.name()));
					statement.addBatch();
				}
				for (int count : statement.executeBatch()) {
					affected += Math.max(count, 0);
				}
			}
			return new DataBatchResult(dialect.id(), "delete", rows.size(), affected);
		});
	}

	public static DataBatchResult batchUpsertRelations(DataAdapter adapter, String namespace,
			Map<String, Object> jsonRule, List<DataRelationEdge> edges) {
		return batchRelations(adapter, namespace, jsonRule, edges, true);
	}

	public static DataBatchResult batchDeleteRelations(DataAdapter adapter, String namespace,
			Map<String, Object> jsonRule, List<DataRelationEdge> edges) {
		return batchRelations(adapter, namespace, jsonRule, edges, false);
	}

	private static DataBatchResult batchRelations(DataAdapter adapter, String namespace,
			Map<String, Object> jsonRule, List<DataRelationEdge> edges, boolean upsert) {
		List<DataRelationEdge> requested = edges == null ? List.of() : edges;
		String operation = upsert ? "upsert-relations" : "delete-relations";
		if (requested.isEmpty()) {
			return new DataBatchResult(adapter.getClass().getSimpleName(), operation, 0, 0);
		}
		Map<String, Map<String, Object>> classes = classesByName(jsonRule);
		Map<String, Object> relationshipRules = relationshipRules(jsonRule);
		List<NormalizedEdge> normalized = new ArrayList<>(requested.size());
		for (DataRelationEdge edge : requested) {
			Object rawRule = relationshipRules.get(edge.relationName());
			OntologyRelation relation = OntologyRelation.of(edge.relationName(), rawRule,
					"relationship_rule[" + edge.relationName() + "]");
			normalized.add(normalizeEdge(edge, relation, classes));
		}
		return inTransaction(adapter, (connection, dialect) -> {
			long affected = 0;
			for (NormalizedEdge edge : normalized) {
				affected += edge.relation().junction()
						? writeJunctionRelation(connection, dialect, adapter, namespace, classes, edge, upsert)
						: writeForeignKeyRelation(connection, dialect, adapter, namespace, classes, edge, upsert);
			}
			return new DataBatchResult(dialect.id(), operation, requested.size(), affected);
		});
	}

	private static long writeJunctionRelation(Connection connection, Dialect dialect, DataAdapter adapter,
			String namespace, Map<String, Map<String, Object>> classes, NormalizedEdge edge, boolean upsert)
			throws SQLException {
		OntologyRelation relation = edge.relation();
		String tableName = dialect.physicalTableName(adapter.sandboxClassName(namespace, relation.linkTable()));
		TableRef table = requireTable(connection, dialect, tableName, relation.linkTable());
		String fromColumn = dialect.physicalName(relation.linkTableFromField());
		String toColumn = dialect.physicalName(relation.linkTableToField());
		String quotedTable = qualified(connection, table);
		String fromType = attributeType(classes.get(relation.fromClass()), relation.fromField());
		String toType = attributeType(classes.get(relation.toClass()), relation.toField());
		if (!upsert) {
			String sql = "delete from " + quotedTable + " where " + quote(connection, fromColumn)
					+ " = ? and " + quote(connection, toColumn) + " = ?";
			try (PreparedStatement statement = connection.prepareStatement(sql)) {
				bind(statement, 1, fromType, edge.fromId());
				bind(statement, 2, toType, edge.toId());
				return Math.max(statement.executeUpdate(), 0);
			} catch (SQLException error) {
				throw databaseFailure("delete relationship [" + relation.name() + "]", error);
			}
		}
		String existsSql = "select 1 from " + quotedTable + " where " + quote(connection, fromColumn)
				+ " = ? and " + quote(connection, toColumn) + " = ?";
		try (PreparedStatement exists = connection.prepareStatement(existsSql)) {
			bind(exists, 1, fromType, edge.fromId());
			bind(exists, 2, toType, edge.toId());
			try (ResultSet rows = exists.executeQuery()) {
				if (rows.next()) {
					return 0;
				}
			}
		} catch (SQLException error) {
			throw databaseFailure("check relationship [" + relation.name() + "]", error);
		}
		String insertSql = "insert into " + quotedTable + " (" + quote(connection, fromColumn)
				+ ", " + quote(connection, toColumn) + ") values (?, ?)";
		try (PreparedStatement insert = connection.prepareStatement(insertSql)) {
			bind(insert, 1, fromType, edge.fromId());
			bind(insert, 2, toType, edge.toId());
			return Math.max(insert.executeUpdate(), 0);
		} catch (SQLException error) {
			throw databaseFailure("upsert relationship [" + relation.name() + "]", error);
		}
	}

	private static long writeForeignKeyRelation(Connection connection, Dialect dialect, DataAdapter adapter,
			String namespace, Map<String, Map<String, Object>> classes, NormalizedEdge edge, boolean upsert)
			throws SQLException {
		OntologyRelation relation = edge.relation();
		if (!relation.usesKeyFields()) {
			throw new IllegalArgumentException("Relationship [" + relation.name()
					+ "] is stored as graph edges and cannot be written to a relational database");
		}
		Map<String, Object> fromClass = classes.get(relation.fromClass());
		Map<String, Object> toClass = classes.get(relation.toClass());
		String fromPk = DslUtil.getPrimaryKey(fromClass);
		String toPk = DslUtil.getPrimaryKey(toClass);
		boolean sourceJoinIsKey = fromPk.equals(relation.fromField());
		boolean targetJoinIsKey = toPk.equals(relation.toField());
		if (sourceJoinIsKey && targetJoinIsKey) {
			return 0;
		}
		if (!sourceJoinIsKey && !targetJoinIsKey) {
			throw new IllegalArgumentException("Relationship [" + relation.name()
					+ "] joins two non-key fields and needs an n:n bridge table");
		}

		// A row on the owner class carries the other end's key in fkColumn.
		String ownerClass = sourceJoinIsKey ? relation.toClass() : relation.fromClass();
		String ownerPk = sourceJoinIsKey ? toPk : fromPk;
		String fkColumn = sourceJoinIsKey ? relation.toField() : relation.fromField();
		String ownerId = sourceJoinIsKey ? edge.toId() : edge.fromId();
		String referencedId = sourceJoinIsKey ? edge.fromId() : edge.toId();
		Map<String, Object> ownerDef = classes.get(ownerClass);
		String tableName = dialect.physicalTableName(adapter.sandboxClassName(namespace, ownerClass));
		TableRef table = requireTable(connection, dialect, tableName, ownerClass);
		String fkType = attributeType(ownerDef, fkColumn);

		if (upsert) {
			String sql = "update " + qualified(connection, table) + " set " + quote(connection, dialect.physicalName(fkColumn))
					+ " = ? where " + quote(connection, dialect.physicalName(ownerPk)) + " = ?";
			try (PreparedStatement statement = connection.prepareStatement(sql)) {
				bind(statement, 1, fkType, referencedId);
				bind(statement, 2, attributeType(ownerDef, ownerPk), ownerId);
				return Math.max(statement.executeUpdate(), 0);
			} catch (SQLException error) {
				throw databaseFailure("upsert relationship [" + relation.name() + "]", error);
			}
		}

		String sql = "update " + qualified(connection, table) + " set " + quote(connection, dialect.physicalName(fkColumn))
				+ " = null where " + quote(connection, dialect.physicalName(ownerPk)) + " = ?";
		try (PreparedStatement statement = connection.prepareStatement(sql)) {
			bind(statement, 1, attributeType(ownerDef, ownerPk), ownerId);
			return Math.max(statement.executeUpdate(), 0);
		} catch (SQLException error) {
			throw databaseFailure("delete relationship [" + relation.name() + "]", error);
		}
	}

	private static NestedRows upsertNative(Connection connection, Dialect dialect, TableRef table,
			RowBatch batch, ColumnDefinition primaryKey) throws SQLException {
		String pk = primaryKey.name();
		List<String> nonKey = batch.columns().stream()
				.filter(column -> !column.name().equals(pk))
				.map(ColumnDefinition::name)
				.toList();
		String sql = switch (dialect) {
			case POSTGRESQL, DUCKDB -> {
				String conflict = quote(connection, dialect.physicalName(pk));
				String updates = nonKey.isEmpty()
						? "do nothing"
						: "do update set " + nonKey.stream()
								.map(name -> quotedOrName(connection, dialect.physicalName(name)) + " = excluded."
										+ quotedOrName(connection, dialect.physicalName(name)))
								.collect(java.util.stream.Collectors.joining(", "));
				yield "insert into " + qualified(connection, table) + " ("
						+ insertColumns(connection, dialect, batch.columns()) + ") values ("
						+ placeholders(batch.columns().size()) + ") on conflict (" + conflict + ") " + updates;
			}
			case MYSQL -> {
				String updates = nonKey.isEmpty()
						? quote(connection, dialect.physicalName(pk)) + " = values(" + quote(connection, dialect.physicalName(pk)) + ")"
						: nonKey.stream()
								.map(name -> quotedOrName(connection, dialect.physicalName(name)) + " = values("
										+ quotedOrName(connection, dialect.physicalName(name)) + ")")
								.collect(java.util.stream.Collectors.joining(", "));
				yield "insert into " + qualified(connection, table) + " ("
						+ insertColumns(connection, dialect, batch.columns()) + ") values ("
						+ placeholders(batch.columns().size()) + ") on duplicate key update " + updates;
			}
			case SQL_SERVER -> {
				String sourceColumns = batch.columns().stream()
						.map(column -> quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String values = batch.columns().stream()
						.map(column -> "? as " + quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String matched = nonKey.isEmpty() ? ""
						: " when matched then update set " + nonKey.stream()
								.map(name -> "target." + quotedOrName(connection, dialect.physicalName(name)) + " = source."
										+ quotedOrName(connection, dialect.physicalName(name)))
								.collect(java.util.stream.Collectors.joining(", "));
				String insertValues = batch.columns().stream()
						.map(column -> "source." + quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				yield "merge into " + qualified(connection, table) + " as target using (select " + values
						+ ") as source (" + sourceColumns + ") on target."
						+ quote(connection, dialect.physicalName(pk)) + " = source."
						+ quote(connection, dialect.physicalName(pk)) + matched
						+ " when not matched then insert (" + sourceColumns + ") values (" + insertValues + ");";
			}
			case ORACLE, DM -> {
				String sourceColumns = batch.columns().stream()
						.map(column -> quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String values = batch.columns().stream()
						.map(column -> "? as " + quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String matched = nonKey.isEmpty() ? ""
						: " when matched then update set " + nonKey.stream()
								.map(name -> "target." + quotedOrName(connection, dialect.physicalName(name)) + " = source."
										+ quotedOrName(connection, dialect.physicalName(name)))
								.collect(java.util.stream.Collectors.joining(", "));
				String insertValues = batch.columns().stream()
						.map(column -> "source." + quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String quotedPk = quote(connection, dialect.physicalName(pk));
				yield "merge into " + qualified(connection, table) + " target using (select " + values
						+ " from dual) source on (target." + quotedPk + " = source." + quotedPk + ")" + matched
						+ " when not matched then insert (" + sourceColumns + ") values (" + insertValues + ")";
			}
			case DB2 -> {
				String sourceColumns = batch.columns().stream()
						.map(column -> quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String values = batch.columns().stream()
						.map(column -> "cast(? as " + dialect.columnType(column.type()) + ") as "
								+ quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String matched = nonKey.isEmpty() ? ""
						: " when matched then update set " + nonKey.stream()
								.map(name -> "target." + quotedOrName(connection, dialect.physicalName(name)) + " = source."
										+ quotedOrName(connection, dialect.physicalName(name)))
								.collect(java.util.stream.Collectors.joining(", "));
				String insertValues = batch.columns().stream()
						.map(column -> "source." + quotedOrName(connection, dialect.physicalName(column.name())))
						.collect(java.util.stream.Collectors.joining(", "));
				String quotedPk = quote(connection, dialect.physicalName(pk));
				yield "merge into " + qualified(connection, table) + " as target using (select " + values
						+ " from sysibm.sysdummy1) as source on target." + quotedPk + " = source." + quotedPk
						+ matched + " when not matched then insert (" + sourceColumns + ") values ("
						+ insertValues + ")";
			}
			default -> throw new IllegalArgumentException("Dialect " + dialect.id() + " has no native upsert");
		};

		long affected = 0;
		if (dialect == Dialect.SQL_SERVER) {
			// SQL Server rejects multiple MERGE statements in one JDBC batch, so execute each bound row.
			try (PreparedStatement statement = connection.prepareStatement(sql)) {
				for (Map<String, Object> row : batch.rows()) {
					bindRow(statement, batch.columns(), row);
					affected += Math.max(statement.executeUpdate(), 0);
				}
			}
			return new NestedRows(affected);
		}
		try (PreparedStatement statement = connection.prepareStatement(sql)) {
			for (Map<String, Object> row : batch.rows()) {
				bindRow(statement, batch.columns(), row);
				statement.addBatch();
			}
			for (int count : statement.executeBatch()) {
				affected += Math.max(count, 0);
			}
		}
		return new NestedRows(affected);
	}

	private static long upsertBatch(Connection connection, Dialect dialect, TableRef table,
			RowBatch batch, ColumnDefinition primaryKey, boolean uniquePrimaryKey) throws SQLException {
		if (uniquePrimaryKey && dialect.supportsNativeUpsert()) {
			return upsertNative(connection, dialect, table, batch, primaryKey).affected();
		}
		List<String> nonKey = batch.columns().stream()
				.filter(column -> !column.name().equals(primaryKey.name()))
				.map(ColumnDefinition::name)
				.toList();
		String updateSql = nonKey.isEmpty() ? null
				: "update " + qualified(connection, table) + " set " + nonKey.stream()
						.map(name -> quotedOrName(connection, dialect.physicalName(name)) + " = ?")
						.collect(java.util.stream.Collectors.joining(", "))
						+ " where " + quote(connection, dialect.physicalName(primaryKey.name())) + " = ?";
		String existsSql = "select 1 from " + qualified(connection, table) + " where "
				+ quote(connection, dialect.physicalName(primaryKey.name())) + " = ?";
		String insertSql = "insert into " + qualified(connection, table) + " ("
				+ insertColumns(connection, dialect, batch.columns()) + ") values ("
				+ placeholders(batch.columns().size()) + ")";
		long affected = 0;
		try (PreparedStatement update = updateSql == null ? null : connection.prepareStatement(updateSql);
				PreparedStatement exists = connection.prepareStatement(existsSql);
				PreparedStatement insert = connection.prepareStatement(insertSql)) {
			for (Map<String, Object> row : batch.rows()) {
				if (update != null) {
					int index = 1;
					for (String name : nonKey) {
						ColumnDefinition column = column(batch.columns(), name);
						bind(update, index++, column.type(), row.get(name));
					}
					bind(update, index, primaryKey.type(), row.get(primaryKey.name()));
					int updated = update.executeUpdate();
					if (updated > 0) {
						affected += updated;
						continue;
					}
				} else {
					bind(exists, 1, primaryKey.type(), row.get(primaryKey.name()));
					try (ResultSet found = exists.executeQuery()) {
						if (found.next()) {
							continue;
						}
					}
				}
				bindRow(insert, batch.columns(), row);
				affected += Math.max(insert.executeUpdate(), 0);
			}
		}
		return affected;
	}

	private static List<RowBatch> groupRows(List<Map<String, Object>> rows, List<ColumnDefinition> columns,
			ColumnDefinition primaryKey, Map<String, ColumnDefinition> byName) {
		Map<List<String>, List<Map<String, Object>>> grouped = new LinkedHashMap<>();
		for (int i = 0; i < rows.size(); i++) {
			Map<String, Object> row = rows.get(i);
			if (row == null || row.isEmpty()) {
				throw new IllegalArgumentException("objects[" + i + "] must be a nonempty object");
			}
			for (String key : row.keySet()) {
				if (!byName.containsKey(key)) {
					throw new IllegalArgumentException("objects[" + i + "] contains unknown or disabled attribute [" + key + "]");
				}
			}
			Object primaryValue = row.get(primaryKey.name());
			if (primaryValue == null || primaryValue.toString().isBlank()) {
				throw new IllegalArgumentException("objects[" + i + "] must contain primary key [" + primaryKey.name() + "]");
			}
			List<String> shape = columns.stream().map(ColumnDefinition::name)
					.filter(row::containsKey).toList();
			grouped.computeIfAbsent(shape, ignored -> new ArrayList<>()).add(row);
		}
		List<RowBatch> batches = new ArrayList<>();
		for (var entry : grouped.entrySet()) {
			List<ColumnDefinition> batchColumns = columns.stream()
					.filter(column -> entry.getKey().contains(column.name())).toList();
			batches.add(new RowBatch(batchColumns, entry.getValue()));
		}
		return batches;
	}

	private static void bindRow(PreparedStatement statement, List<ColumnDefinition> columns,
			Map<String, Object> row) throws SQLException {
		for (int i = 0; i < columns.size(); i++) {
			ColumnDefinition column = columns.get(i);
			bind(statement, i + 1, column.type(), row.get(column.name()));
		}
	}

	private static void bind(PreparedStatement statement, int index, String type, Object raw) throws SQLException {
		try {
			Object value = convertValue(type, raw);
			if (value == null) {
				statement.setObject(index, null);
			} else if (value instanceof Integer integer) {
				statement.setInt(index, integer);
			} else if (value instanceof Long longValue) {
				statement.setLong(index, longValue);
			} else if (value instanceof Float floatValue) {
				statement.setFloat(index, floatValue);
			} else if (value instanceof Double doubleValue) {
				statement.setDouble(index, doubleValue);
			} else if (value instanceof Boolean booleanValue) {
				statement.setBoolean(index, booleanValue);
			} else if (value instanceof Date date) {
				statement.setDate(index, date);
			} else if (value instanceof Timestamp timestamp) {
				statement.setTimestamp(index, timestamp);
			} else {
				statement.setString(index, value.toString());
			}
		} catch (IllegalArgumentException error) {
			throw new SQLException(error.getMessage(), error);
		}
	}

	private static Object convertValue(String type, Object raw) {
		if (raw == null) {
			return null;
		}
		String normalized = OntologyModelType.normalize(type);
		String text = raw.toString().trim();
		try {
			return switch (normalized) {
				case "varchar", "text" -> text;
				case "vector" -> raw instanceof String ? text : JSON.toJSONString(raw);
				case "int" -> {
					if (raw instanceof Number number) {
						BigDecimal decimal = new BigDecimal(number.toString());
						yield decimal.stripTrailingZeros().scale() <= 0
								? decimal.intValueExact() : fail("expected an integer");
					}
					yield new BigDecimal(text).intValueExact();
				}
				case "long" -> {
					if (raw instanceof Number number) {
						BigDecimal decimal = new BigDecimal(number.toString());
						yield decimal.stripTrailingZeros().scale() <= 0
								? decimal.longValueExact() : fail("expected a long integer");
					}
					yield new BigDecimal(text).longValueExact();
				}
				case "float" -> raw instanceof Number number
						? number.floatValue() : Float.parseFloat(text);
				case "double" -> raw instanceof Number number
						? number.doubleValue() : Double.parseDouble(text);
				case "boolean" -> raw instanceof Boolean bool ? bool
						: switch (text.toLowerCase(Locale.ROOT)) {
							case "true", "1", "yes", "y" -> Boolean.TRUE;
							case "false", "0", "no", "n" -> Boolean.FALSE;
							default -> fail("expected a boolean");
						};
				case "date" -> raw instanceof Date date ? date
						: raw instanceof LocalDate localDate ? Date.valueOf(localDate)
						: Date.valueOf(LocalDate.parse(text));
				case "timestamp", "datetime" -> timestamp(raw, text);
				default -> throw new IllegalArgumentException("Unsupported attribute type: " + type);
			};
		} catch (NumberFormatException | ArithmeticException | DateTimeParseException error) {
			throw new IllegalArgumentException("Value [" + raw + "] cannot be converted to ontology type [" + type + "]", error);
		}
	}

	private static Timestamp timestamp(Object raw, String text) {
		if (raw instanceof Timestamp timestamp) {
			return timestamp;
		}
		if (raw instanceof LocalDateTime localDateTime) {
			return Timestamp.valueOf(localDateTime);
		}
		String normalized = text.replace(' ', 'T');
		if (normalized.length() == 10) {
			return Timestamp.valueOf(LocalDate.parse(normalized).atStartOfDay());
		}
		return Timestamp.valueOf(LocalDateTime.parse(normalized));
	}

	private static Object fail(String message) {
		throw new IllegalArgumentException(message);
	}

	private static NormalizedEdge normalizeEdge(DataRelationEdge edge, OntologyRelation relation,
			Map<String, Map<String, Object>> classes) {
		if (!classes.containsKey(edge.sourceClassName()) || !classes.containsKey(edge.targetClassName())) {
			throw new IllegalArgumentException("Relationship [" + relation.name() + "] references unknown classes");
		}
		if (relation.fromClass().equals(edge.sourceClassName()) && relation.toClass().equals(edge.targetClassName())) {
			return new NormalizedEdge(edge, relation, edge.sourceId(), edge.targetId());
		}
		if (relation.toClass().equals(edge.sourceClassName()) && relation.fromClass().equals(edge.targetClassName())) {
			return new NormalizedEdge(edge, relation, edge.targetId(), edge.sourceId());
		}
		throw new IllegalArgumentException("Relationship [" + relation.name() + "] connects "
				+ relation.fromClass() + " -> " + relation.toClass() + ", not "
				+ edge.sourceClassName() + " -> " + edge.targetClassName());
	}

	private static void createClassTable(Connection connection, Dialect dialect, String tableName,
			List<ColumnDefinition> columns, ColumnDefinition primaryKey) throws SQLException {
		List<String> definitions = new ArrayList<>();
		for (ColumnDefinition column : columns) {
			StringBuilder definition = new StringBuilder(quote(connection, dialect.physicalName(column.name())))
					.append(' ').append(dialect.columnType(column.type()));
			if (column.name().equals(primaryKey.name())) {
				definition.append(" not null primary key");
			}
			definitions.add(definition.toString());
		}
		String sql = "create table " + quote(connection, tableName) + " ("
				+ String.join(", ", definitions) + ")";
		execute(connection, sql, "create table " + tableName);
	}

	private static void createJunctionTable(Connection connection, Dialect dialect, String tableName,
			OntologyRelation relation, Map<String, Map<String, Object>> classes) throws SQLException {
		List<ColumnDefinition> columns = junctionColumns(relation, classes);
		String fromType = dialect.columnType(columns.get(0).type());
		String toType = dialect.columnType(columns.get(1).type());
		String from = quote(connection, dialect.physicalName(columns.get(0).name()));
		String to = quote(connection, dialect.physicalName(columns.get(1).name()));
		String sql = "create table " + quote(connection, tableName) + " ("
				+ from + " " + fromType + " not null, "
				+ to + " " + toType + " not null, primary key (" + from + ", " + to + "))";
		execute(connection, sql, "create relationship table " + tableName);
	}

	private static List<ColumnDefinition> junctionColumns(OntologyRelation relation,
			Map<String, Map<String, Object>> classes) {
		return List.of(
				new ColumnDefinition(relation.linkTableFromField(),
						attributeType(classes.get(relation.fromClass()), relation.fromField()), true, false),
				new ColumnDefinition(relation.linkTableToField(),
						attributeType(classes.get(relation.toClass()), relation.toField()), true, false));
	}

	private static void addColumn(Connection connection, Dialect dialect, TableRef table,
			String column, String type) throws SQLException {
		String keyword = dialect == Dialect.SQL_SERVER || dialect == Dialect.ORACLE || dialect == Dialect.DM
				? " add " : " add column ";
		String sql = "alter table " + qualified(connection, table) + keyword
				+ quote(connection, dialect.physicalName(column)) + " " + dialect.columnType(type);
		execute(connection, sql, "add column " + table.displayName() + "." + column);
	}

	private static void renameTable(Connection connection, Dialect dialect, TableRef table,
			String newName) throws SQLException {
		String sql = switch (dialect) {
			case POSTGRESQL, DUCKDB, GAUSSDB, ORACLE, DM -> "alter table " + qualified(connection, table)
					+ " rename to " + quote(connection, newName);
			case DB2 -> "rename table " + qualified(connection, table) + " to " + quote(connection, newName);
			case MYSQL -> "rename table " + qualified(connection, table) + " to "
					+ qualified(connection, new TableRef(table.catalog(), table.schema(), newName));
			case SQL_SERVER -> "exec sp_rename " + sqlLiteral(table.displayName()) + ", "
					+ sqlLiteral(newName);
			default -> throw new IllegalArgumentException("Dialect " + dialect.id() + " does not support table rename");
		};
		execute(connection, sql, "rename table " + table.displayName());
	}

	private static void renameColumn(Connection connection, Dialect dialect, TableRef table,
			String oldName, String newName) throws SQLException {
		String oldPhysical = dialect.physicalName(oldName);
		String newPhysical = dialect.physicalName(newName);
		String sql = switch (dialect) {
			case POSTGRESQL, MYSQL, DUCKDB, GAUSSDB, ORACLE, DM, DB2 -> "alter table " + qualified(connection, table)
					+ " rename column " + quote(connection, oldPhysical) + " to " + quote(connection, newPhysical);
			case SQL_SERVER -> "exec sp_rename " + sqlLiteral(table.displayName() + "." + oldPhysical) + ", "
					+ sqlLiteral(newPhysical) + ", 'COLUMN'";
			default -> throw new IllegalArgumentException("Dialect " + dialect.id() + " does not support column rename");
		};
		execute(connection, sql, "rename column " + table.displayName() + "." + oldPhysical);
	}

	private static void changeColumnType(Connection connection, Dialect dialect, TableRef table,
			String column, String type) throws SQLException {
		String sqlType = dialect.columnType(type);
		String columnSql = quote(connection, dialect.physicalName(column));
		if (dialect == Dialect.ORACLE) {
			changeOracleColumnType(connection, table, column, sqlType);
			return;
		}
		if (dialect == Dialect.DB2) {
			changeDb2ColumnType(connection, table, column, sqlType);
			return;
		}
		String sql = switch (dialect) {
			case POSTGRESQL, GAUSSDB -> "alter table " + qualified(connection, table) + " alter column " + columnSql
					+ " type " + sqlType + " using cast(" + columnSql + " as " + sqlType + ")";
			case DUCKDB -> "alter table " + qualified(connection, table) + " alter column " + columnSql
					+ " type " + sqlType + " using cast(" + columnSql + " as " + sqlType + ")";
			case MYSQL -> "alter table " + qualified(connection, table) + " modify column " + columnSql + " " + sqlType;
			case SQL_SERVER -> "alter table " + qualified(connection, table) + " alter column " + columnSql + " " + sqlType;
			case ORACLE -> throw new IllegalStateException("Oracle type migrations use the shadow-column path");
			case DM -> "alter table " + qualified(connection, table) + " modify (" + columnSql + " " + sqlType + ")";
			case DB2 -> throw new IllegalStateException("DB2 type migrations use the ALTER + REORG path");
			default -> throw new IllegalArgumentException("Dialect " + dialect.id() + " does not support column type change");
		};
		execute(connection, sql, "change column type " + table.displayName() + "." + column);
	}

	private static void changeDb2ColumnType(Connection connection, TableRef table, String column,
			String sqlType) throws SQLException {
		String qualifiedTable = qualified(connection, table);
		String columnSql = quote(connection, column);
		String operation = "change column type " + table.displayName() + "." + column;
		execute(connection, "alter table " + qualifiedTable + " alter column " + columnSql
				+ " set data type " + sqlType, operation);
		execute(connection, "call sysproc.admin_cmd('REORG TABLE "
				+ qualifiedTable.replace("'", "''") + "')", "reorganize " + table.displayName());
	}

	private static void changeOracleColumnType(Connection connection, TableRef table, String column,
			String sqlType) throws SQLException {
		String tableSql = qualified(connection, table);
		String columnSql = quote(connection, column);
		String shadow = "otm_" + Integer.toUnsignedString(column.hashCode(), 16);
		String shadowSql = quote(connection, shadow);
		String operation = "change column type " + table.displayName() + "." + column;
		execute(connection, "alter table " + tableSql + " add (" + shadowSql + " " + sqlType + ")",
				operation);
		try {
			execute(connection, "update " + tableSql + " set " + shadowSql + " = cast(" + columnSql
					+ " as " + sqlType + ")", operation);
		} catch (SQLException conversionFailure) {
			try {
				execute(connection, "alter table " + tableSql + " drop column " + shadowSql,
						"remove failed Oracle type migration shadow column");
			} catch (SQLException cleanupFailure) {
				conversionFailure.addSuppressed(cleanupFailure);
			}
			throw conversionFailure;
		}
		execute(connection, "alter table " + tableSql + " drop column " + columnSql, operation);
		execute(connection, "alter table " + tableSql + " rename column " + shadowSql + " to " + columnSql,
				operation);
	}

	private static void execute(Connection connection, String sql, String operation) throws SQLException {
		try (Statement statement = connection.createStatement()) {
			statement.execute(sql);
		} catch (SQLException error) {
			throw new SQLException("Cannot " + operation + ": " + error.getMessage(), error.getSQLState(), error);
		}
	}

	private static TableRef requireTable(Connection connection, Dialect dialect, String physicalName,
			Object logicalName) throws SQLException {
		TableRef table = findTable(connection, dialect, physicalName);
		if (table == null) {
			throw new IllegalArgumentException("Physical table for [" + logicalName
					+ "] does not exist: " + physicalName + ". Run explicit materialization first.");
		}
		return table;
	}

	private static TableRef findTable(Connection connection, Dialect dialect, String physicalName) throws SQLException {
		DatabaseMetaData metadata = connection.getMetaData();
		String catalog = safeCatalog(connection);
		String schema = safeSchema(connection);
		for (String candidate : nameVariants(dialect, physicalName)) {
			TableRef found = firstTable(metadata, catalog, schema, candidate);
			if (found != null) {
				return found;
			}
			found = firstTable(metadata, catalog, null, candidate);
			if (found != null) {
				return found;
			}
		}
		return null;
	}

	private static TableRef firstTable(DatabaseMetaData metadata, String catalog, String schema,
			String pattern) throws SQLException {
		try (ResultSet rows = metadata.getTables(catalog, schema, pattern, new String[] {"TABLE", "BASE TABLE"})) {
			if (rows.next()) {
				return new TableRef(rows.getString("TABLE_CAT"), rows.getString("TABLE_SCHEM"),
						rows.getString("TABLE_NAME"));
			}
		}
		return null;
	}

	private static List<String> nameVariants(Dialect dialect, String name) {
		LinkedHashSet<String> variants = new LinkedHashSet<>();
		variants.add(name);
		if (dialect == Dialect.POSTGRESQL || dialect == Dialect.GAUSSDB || dialect == Dialect.SQL_SERVER
				|| dialect == Dialect.ORACLE || dialect == Dialect.DM || dialect == Dialect.DB2) {
			variants.add(name.toLowerCase(Locale.ROOT));
			variants.add(name.toUpperCase(Locale.ROOT));
		}
		return List.copyOf(variants);
	}

	private static Map<String, String> columns(Connection connection, TableRef table) throws SQLException {
		Map<String, String> result = new LinkedHashMap<>();
		DatabaseMetaData metadata = connection.getMetaData();
		try (ResultSet rows = metadata.getColumns(table.catalog(), table.schema(), table.name(), null)) {
			while (rows.next()) {
				String name = rows.getString("COLUMN_NAME");
				result.put(name, name);
			}
		}
		return result;
	}

	private static String findColumnKey(Map<String, String> actual, String expected) {
		if (actual.containsKey(expected)) {
			return expected;
		}
		for (String key : actual.keySet()) {
			if (key.equalsIgnoreCase(expected)) {
				return key;
			}
		}
		return null;
	}

	private static boolean hasPrimaryKey(Connection connection, TableRef table, String primaryKey) throws SQLException {
		DatabaseMetaData metadata = connection.getMetaData();
		try (ResultSet rows = metadata.getPrimaryKeys(table.catalog(), table.schema(), table.name())) {
			while (rows.next()) {
				if (primaryKey.equalsIgnoreCase(rows.getString("COLUMN_NAME"))) {
					return true;
				}
			}
		}
		return false;
	}

	private static String insertColumns(Connection connection, Dialect dialect,
			List<ColumnDefinition> columns) throws SQLException {
		return columns.stream()
				.map(column -> quoteUnchecked(connection, dialect.physicalName(column.name())))
				.collect(java.util.stream.Collectors.joining(", "));
	}

	private static String placeholders(int count) {
		return java.util.stream.IntStream.range(0, count).mapToObj(ignored -> "?")
				.collect(java.util.stream.Collectors.joining(", "));
	}

	private static String quotedOrName(Connection connection, String name) {
		try {
			return quote(connection, name);
		} catch (SQLException error) {
			throw databaseFailure("quote identifier " + name, error);
		}
	}

	private static String quoteUnchecked(Connection connection, String name) {
		return quotedOrName(connection, name);
	}

	private static String quote(Connection connection, String name) throws SQLException {
		String opening = connection.getMetaData().getIdentifierQuoteString().trim();
		if (opening.isEmpty()) {
			return name;
		}
		String closing = "[".equals(opening) ? "]" : opening;
		return opening + name.replace(closing, closing + closing) + closing;
	}

	private static String qualified(Connection connection, TableRef table) throws SQLException {
		StringBuilder result = new StringBuilder();
		if (table.catalog() != null && !table.catalog().isBlank()
				&& connection.getMetaData().isCatalogAtStart()
				&& connection.getMetaData().supportsCatalogsInTableDefinitions()
				&& requiresCatalogQualification(connection)) {
			result.append(quote(connection, table.catalog())).append('.');
		}
		if (table.schema() != null && !table.schema().isBlank()) {
			result.append(quote(connection, table.schema())).append('.');
		}
		result.append(quote(connection, table.name()));
		return result.toString();
	}

	private static boolean requiresCatalogQualification(Connection connection) throws SQLException {
		String product = connection.getMetaData().getDatabaseProductName().toLowerCase(Locale.ROOT);
		return product.contains("mysql") || product.contains("mariadb");
	}

	private static String sqlLiteral(String value) {
		return "N'" + value.replace("'", "''") + "'";
	}

	private static Map<String, Map<String, Object>> classesByName(Map<String, Object> jsonRule) {
		Map<String, Map<String, Object>> result = new LinkedHashMap<>();
		if (jsonRule == null || !(jsonRule.get("classDef") instanceof List<?> definitions)) {
			return result;
		}
		for (Object raw : definitions) {
			if (!(raw instanceof Map<?, ?> map)) {
				continue;
			}
			@SuppressWarnings("unchecked")
			Map<String, Object> classDef = (Map<String, Object>) map;
			Object name = classDef.get("className");
			if (name != null) {
				result.put(name.toString(), classDef);
			}
		}
		return result;
	}

	private static Map<String, Object> relationshipRules(Map<String, Object> jsonRule) {
		if (jsonRule != null && jsonRule.get("relationship_rule") instanceof Map<?, ?> rules) {
			Map<String, Object> result = new LinkedHashMap<>();
			rules.forEach((key, value) -> {
				if (key != null) {
					result.put(key.toString(), value);
				}
			});
			return result;
		}
		return Map.of();
	}

	private static List<ColumnDefinition> columns(Map<String, Object> classDef) {
		List<ColumnDefinition> result = new ArrayList<>();
		if (classDef == null || !(classDef.get("attrs") instanceof List<?> attrs)) {
			return result;
		}
		for (Object raw : attrs) {
			if (!(raw instanceof Map<?, ?> attr)) {
				continue;
			}
			Object enabled = attr.get("enable");
			if (enabled != null && !Boolean.TRUE.equals(enabled)) {
				continue;
			}
			Object rawName = attr.get("name");
			Object rawType = attr.get("type");
			if (rawName == null || rawType == null) {
				continue;
			}
			@SuppressWarnings("unchecked")
			boolean primary = DslUtil.isDeclaredPrimaryKey((Map<String, Object>) attr);
			result.add(new ColumnDefinition(rawName.toString(), rawType.toString(), true, primary));
		}
		return result;
	}

	private static ColumnDefinition primaryKey(Map<String, Object> classDef, List<ColumnDefinition> columns) {
		List<ColumnDefinition> declared = columns.stream().filter(ColumnDefinition::primaryKey).toList();
		if (declared.size() != 1) {
			throw new IllegalArgumentException("Class [" + classDef.get("className")
					+ "] must declare exactly one enabled primary key; found " + declared.size());
		}
		return declared.getFirst();
	}

	private static Map<String, Object> assertAttribute(Map<String, Object> classDef, String attributeName) {
		if (classDef.get("attrs") instanceof List<?> attrs) {
			for (Object raw : attrs) {
				if (raw instanceof Map<?, ?> attr && attributeName.equals(attr.get("name"))) {
					@SuppressWarnings("unchecked")
					Map<String, Object> result = (Map<String, Object>) attr;
					return result;
				}
			}
		}
		throw new IllegalArgumentException("Unknown attribute [" + attributeName + "] on class ["
				+ classDef.get("className") + "]");
	}

	private static String attributeType(Map<String, Object> classDef, String attributeName) {
		if (classDef != null && classDef.get("attrs") instanceof List<?> attrs) {
			for (Object raw : attrs) {
				if (raw instanceof Map<?, ?> attr && attributeName != null
						&& attributeName.equals(attr.get("name")) && attr.get("type") != null) {
					return attr.get("type").toString();
				}
			}
		}
		return "varchar";
	}

	private static ColumnDefinition column(List<ColumnDefinition> columns, String name) {
		return columns.stream().filter(column -> column.name().equals(name)).findFirst()
				.orElseThrow(() -> new IllegalArgumentException("Unknown column " + name));
	}

	private static List<String> normalizedNames(List<String> names) {
		if (names == null) {
			return List.of();
		}
		LinkedHashSet<String> unique = new LinkedHashSet<>();
		for (String name : names) {
			if (name != null && !name.isBlank()) {
				unique.add(name.trim());
			}
		}
		return List.copyOf(unique);
	}

	private static boolean blank(Object value) {
		return value == null || value.toString().isBlank();
	}

	private static String safeCatalog(Connection connection) {
		try {
			return connection.getCatalog();
		} catch (SQLException ignored) {
			return null;
		}
	}

	private static String safeSchema(Connection connection) {
		try {
			return connection.getSchema();
		} catch (SQLException | AbstractMethodError ignored) {
			return null;
		}
	}

	private static <T> T inTransaction(DataAdapter adapter, JdbcWork<T> work) {
		try (Connection connection = adapter.openConnection()) {
			Dialect dialect = Dialect.detect(connection);
			boolean autoCommit = connection.getAutoCommit();
			if (autoCommit) {
				connection.setAutoCommit(false);
			}
			try {
				T result = work.run(connection, dialect);
				connection.commit();
				return result;
			} catch (Exception failure) {
				try {
					connection.rollback();
				} catch (SQLException rollbackFailure) {
					failure.addSuppressed(rollbackFailure);
				}
				throw rethrow(adapter, failure);
			} finally {
				if (autoCommit) {
					try {
						connection.setAutoCommit(true);
					} catch (SQLException ignored) {
						// The connection is closing immediately after this block.
					}
				}
			}
		} catch (SQLException failure) {
			throw databaseFailure("open or close JDBC connection", failure);
		} catch (RuntimeException failure) {
			throw failure;
		} catch (Exception failure) {
			throw new IllegalStateException(failure.getMessage(), failure);
		}
	}

	private static <T> T withConnection(DataAdapter adapter, JdbcWork<T> work) {
		return inTransaction(adapter, work);
	}

	private static RuntimeException rethrow(DataAdapter adapter, Exception failure) {
		if (failure instanceof RuntimeException runtime) {
			return runtime;
		}
		return new IllegalStateException(adapter.getClass().getSimpleName()
				+ " JDBC operation failed: " + failure.getMessage(), failure);
	}

	private static IllegalStateException databaseFailure(String operation, SQLException failure) {
		return new IllegalStateException("Cannot " + operation + ": " + failure.getMessage(), failure);
	}

	private enum Dialect {
		POSTGRESQL("postgresql"),
		MYSQL("mysql"),
		SQL_SERVER("sqlserver"),
		DUCKDB("duckdb"),
		GAUSSDB("gaussdb"),
		ORACLE("oracle"),
		DM("dm"),
		DB2("db2");

		private final String id;

		Dialect(String id) {
			this.id = id;
		}

		String id() {
			return id;
		}

		boolean supportsNativeUpsert() {
			return this != GAUSSDB;
		}

		static Dialect detect(Connection connection) throws SQLException {
			DatabaseMetaData metadata = connection.getMetaData();
			String product = metadata.getDatabaseProductName().toLowerCase(Locale.ROOT);
			String url = metadata.getURL() == null ? "" : metadata.getURL().toLowerCase(Locale.ROOT);
			if (product.contains("opengauss") || product.contains("gaussdb") || url.startsWith("jdbc:opengauss:")) {
				return GAUSSDB;
			}
			if (product.contains("oracle") || url.startsWith("jdbc:oracle:")) {
				return ORACLE;
			}
			if (product.contains("db2") || url.startsWith("jdbc:db2:")) {
				return DB2;
			}
			if (product.contains("dm dbms") || product.equals("dm") || url.startsWith("jdbc:dm:")) {
				return DM;
			}
			if (product.contains("postgresql")) {
				return POSTGRESQL;
			}
			if (product.contains("mysql") || product.contains("mariadb")) {
				return MYSQL;
			}
			if (product.contains("microsoft sql server") || product.contains("sql server")) {
				return SQL_SERVER;
			}
			if (product.contains("duckdb")) {
				return DUCKDB;
			}
			throw new UnsupportedDataAdapterOperationException(product,
					"shared JDBC materialization and ingestion (unsupported JDBC product)");
		}

		String physicalName(String name) {
			if ((this != POSTGRESQL && this != GAUSSDB) || !UNQUOTED_IDENTIFIER.matcher(name).matches()) {
				return name;
			}
			return foldCase(name, false);
		}

		String physicalTableName(String name) {
			if ((this != ORACLE && this != DM && this != DB2) || !UNQUOTED_IDENTIFIER.matcher(name).matches()) {
				return physicalName(name);
			}
			return foldCase(name, true);
		}

		private static String foldCase(String name, boolean upper) {
			StringBuilder folded = new StringBuilder(name.length());
			for (int i = 0; i < name.length(); i++) {
				char c = name.charAt(i);
				if (upper && c >= 'a' && c <= 'z') {
					folded.append((char) (c - 'a' + 'A'));
				} else if (!upper && c >= 'A' && c <= 'Z') {
					folded.append((char) (c + 'a' - 'A'));
				} else {
					folded.append(c);
				}
			}
			return folded.toString();
		}

		String columnType(String type) {
			String normalized = OntologyModelType.normalize(type);
			return switch (this) {
				case POSTGRESQL, GAUSSDB -> switch (normalized) {
					case "varchar" -> "varchar(200)";
					case "text", "vector" -> "text";
					case "int" -> "int4";
					case "long" -> "int8";
					case "float" -> "float4";
					case "double" -> "float8";
					case "boolean" -> "boolean";
					case "date" -> "date";
					case "timestamp", "datetime" -> "timestamp";
					default -> throw unsupportedType(type);
				};
				case MYSQL -> switch (normalized) {
					case "varchar" -> "varchar(200)";
					case "text", "vector" -> "text";
					case "int" -> "int";
					case "long" -> "bigint";
					case "float" -> "float";
					case "double" -> "double";
					case "boolean" -> "boolean";
					case "date" -> "date";
					case "timestamp", "datetime" -> "datetime";
					default -> throw unsupportedType(type);
				};
				case SQL_SERVER -> switch (normalized) {
					case "varchar" -> "varchar(200)";
					case "text", "vector" -> "nvarchar(max)";
					case "int" -> "int";
					case "long" -> "bigint";
					case "float" -> "real";
					case "double" -> "float";
					case "boolean" -> "bit";
					case "date" -> "date";
					case "timestamp", "datetime" -> "datetime2";
					default -> throw unsupportedType(type);
				};
				case DUCKDB -> switch (normalized) {
					case "varchar" -> "varchar";
					case "text", "vector" -> "varchar";
					case "int" -> "integer";
					case "long" -> "bigint";
					case "float" -> "float";
					case "double" -> "double";
					case "boolean" -> "boolean";
					case "date" -> "date";
					case "timestamp", "datetime" -> "timestamp";
					default -> throw unsupportedType(type);
				};
					case ORACLE -> switch (normalized) {
						case "varchar" -> "varchar2(200)";
						case "text", "vector" -> "clob";
						case "int" -> "number(10)";
						case "long" -> "number(19)";
						case "float" -> "binary_float";
						case "double" -> "binary_double";
						case "boolean" -> "number(1)";
						case "date" -> "date";
						case "timestamp", "datetime" -> "timestamp";
						default -> throw unsupportedType(type);
					};
					case DM -> switch (normalized) {
						case "varchar" -> "varchar(200)";
						case "text", "vector" -> "clob";
						case "int" -> "int";
						case "long" -> "bigint";
						case "float" -> "float";
						case "double" -> "double";
						case "boolean" -> "bit";
						case "date" -> "date";
						case "timestamp", "datetime" -> "timestamp";
						default -> throw unsupportedType(type);
					};
					case DB2 -> switch (normalized) {
						case "varchar" -> "varchar(200)";
						case "text", "vector" -> "clob";
						case "int" -> "integer";
						case "long" -> "bigint";
						case "float" -> "real";
						case "double" -> "double";
						case "boolean" -> "smallint";
						case "date" -> "date";
						case "timestamp", "datetime" -> "timestamp";
						default -> throw unsupportedType(type);
					};
			};
		}

		private static IllegalArgumentException unsupportedType(String type) {
			return new IllegalArgumentException("Unsupported ontology attribute type: " + type);
		}
	}

	private static final class OntologyModelType {
		private OntologyModelType() {
		}

		static String normalize(String type) {
			return type == null ? "" : type.trim().toLowerCase(Locale.ROOT);
		}
	}

	private record ColumnDefinition(String name, String type, boolean enabled, boolean primaryKey) {
	}

	private record RowBatch(List<ColumnDefinition> columns, List<Map<String, Object>> rows) {
	}

	private record NestedRows(long affected) {
	}

	private record TableRef(String catalog, String schema, String name) {
		String displayName() {
			if (schema == null || schema.isBlank()) {
				return name;
			}
			return schema + "." + name;
		}
	}

	private record NormalizedEdge(DataRelationEdge original, OntologyRelation relation,
			String fromId, String toId) {
	}

	@FunctionalInterface
	private interface JdbcWork<T> {
		T run(Connection connection, Dialect dialect) throws Exception;
	}
}
