package io.ontomato.dataengine.dataAdapter.test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataBatchResult;
import io.ontomato.dataengine.dataAdapter.DataRelationEdge;
import io.ontomato.dataengine.dataAdapter.SchemaMaterializationResult;
import io.ontomato.dataengine.dataAdapter.SchemaMigration;
import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Real-database contract for the shared JDBC materialization and ingestion base.
 *
 * <p>Built-in and external JDBC adapters can call this from their integration test against an
 * isolated schema/database. It exercises explicit materialization, idempotent column addition,
 * batch upsert/delete, n:n relationship writes and every explicit migration kind.</p>
 */
public final class JdbcDataMaterializationContract {

	@FunctionalInterface
	public interface AdapterFactory {
		DataAdapter create(Map<String, Object> jsonRule);
	}

	private JdbcDataMaterializationContract() {
	}

	public static void verify(AdapterFactory factory, String prefix) throws Exception {
		String customer = prefix + "customer";
		String order = prefix + "order";
		String link = prefix + "customer_order_link";
		String renamedCustomer = prefix + "client";

		JSONObject rule = rule(customer, order, link, false);
		JSONObject customerDef = classDef(rule, customer);
		DataAdapter adapter = factory.create(rule);
		try {
			SchemaMaterializationResult first = adapter.materialize(rule, List.of(customer), List.of());
			assertTrue(containsName(first.createdTables(), customer), "materialize should create the class table");
			assertTrue(columnExists(adapter, customer, "text_num"), "created table should contain declared columns");

			rule = rule(customer, order, link, true);
			customerDef = classDef(rule, customer);
			SchemaMaterializationResult second = adapter.materialize(rule, List.of(customer, order), List.of("owns"));
			assertTrue(containsName(second.createdTables(), order), "materialize should create the second class table");
			assertTrue(containsName(second.createdRelationshipTables(), link),
					"materialize should create the n:n relationship table");
			assertTrue(second.addedColumns().stream().anyMatch(addition ->
							addition.table().equalsIgnoreCase(customer)
									&& addition.column().equalsIgnoreCase("nickname")),
					"materialize should add a missing nullable attribute column");

			SchemaMaterializationResult repeat = adapter.materialize(rule, List.of(customer, order), List.of("owns"));
			assertTrue(repeat.createdTables().isEmpty(), "repeat materialization must not recreate class tables");
			assertTrue(repeat.createdRelationshipTables().isEmpty(),
					"repeat materialization must not recreate relationship tables");
			assertTrue(repeat.addedColumns().isEmpty(), "repeat materialization must not add existing columns");

			DataBatchResult inserted = adapter.batchUpsertObjects("", customerDef, List.of(
					Map.of("id", "c1", "name", "Alice", "age", "42", "text_num", "not-a-number", "nickname", "A"),
					Map.of("id", "c2", "name", "Bob", "age", "7", "text_num", "12", "nickname", "B")));
			assertEquals(2, inserted.requested());
			assertEquals(2, rowCount(adapter, customer));

			adapter.batchUpsertObjects("", customerDef, List.of(
					Map.of("id", "c1", "name", "Alice Updated", "age", "43",
							"text_num", "not-a-number", "nickname", "A2")));
			assertEquals("Alice Updated", stringValue(adapter, customer, "name", "id", "c1"));
			assertEquals(2, rowCount(adapter, customer), "upsert must not duplicate an existing primary key");

			List<DataRelationEdge> edges = List.of(new DataRelationEdge(
					"owns", customer, "c1", order, "o1"));
			adapter.batchUpsertRelations("", rule, edges);
			adapter.batchUpsertRelations("", rule, edges);
			assertEquals(1, rowCount(adapter, link), "relationship upsert must be idempotent");
			adapter.batchDeleteRelations("", rule, edges);
			assertEquals(0, rowCount(adapter, link), "relationship delete must remove the edge");

			DataBatchResult deleted = adapter.batchDeleteObjects("", customerDef, List.of(Map.of("id", "c2")));
			assertEquals(1, deleted.requested());
			assertEquals(1, rowCount(adapter, customer));

			SchemaMigration.Result renamedColumn = adapter.migrate(rule, List.of(
					SchemaMigration.Operation.renameColumn(customer, "name", "display_name")));
			assertEquals(1, renamedColumn.applied().size());
			assertTrue(columnExists(adapter, customer, "display_name"));
			assertFalse(columnExists(adapter, customer, "name"));
			assertEquals("Alice Updated", stringValue(adapter, customer, "display_name", "id", "c1"));

			SchemaMigration.Result changedType = adapter.migrate(rule, List.of(
					SchemaMigration.Operation.changeType(customer, "age", "int")));
			assertEquals(1, changedType.applied().size());
			assertEquals("43", stringValue(adapter, customer, "age", "id", "c1"));

			JSONObject conversionRule = rule;
			RuntimeException conversionFailure = assertThrows(RuntimeException.class,
					() -> adapter.migrate(conversionRule, List.of(
							SchemaMigration.Operation.changeType(customer, "text_num", "int"))),
					"a failed value conversion must be reported");
			assertTrue(conversionFailure.getMessage() != null && !conversionFailure.getMessage().isBlank());
			assertEquals("not-a-number", stringValue(adapter, customer, "text_num", "id", "c1"),
					"failed type migration must leave existing data intact");

			SchemaMigration.Result renamedTable = adapter.migrate(rule, List.of(
					SchemaMigration.Operation.renameTable(customer, renamedCustomer)));
			assertEquals(1, renamedTable.applied().size());
			assertTrue(tableExists(adapter, renamedCustomer));
			assertFalse(tableExists(adapter, customer));
		} finally {
			dropTables(adapter, List.of(customer, renamedCustomer, order, link));
		}
	}

	private static JSONObject rule(String customer, String order, String link, boolean withNickname) {
		JSONObject customerDef = new JSONObject();
		customerDef.put("className", customer);
		JSONArray customerAttrs = new JSONArray();
		customerAttrs.add(attr("id", "varchar", true));
		customerAttrs.add(attr("name", "varchar", false));
		customerAttrs.add(attr("age", "varchar", false));
		customerAttrs.add(attr("text_num", "varchar", false));
		if (withNickname) {
			customerAttrs.add(attr("nickname", "varchar", false));
		}
		customerDef.put("attrs", customerAttrs);

		JSONObject orderDef = new JSONObject();
		orderDef.put("className", order);
		orderDef.put("attrs", JSONArray.of(
				attr("id", "varchar", true),
				attr("total", "double", false)));

		JSONObject relation = new JSONObject();
		relation.put("type", "n:n");
		relation.put("fromclass", customer);
		relation.put("toclass", order);
		relation.put("fromField", "id");
		relation.put("toField", "id");
		relation.put("linkTable", link);
		relation.put("linkTableFromField", "customer_id");
		relation.put("linkTableToField", "order_id");

		JSONObject rule = new JSONObject();
		rule.put("classDef", JSONArray.of(customerDef, orderDef));
		rule.put("relationship_rule", JSONObject.of("owns", relation));
		return rule;
	}

	private static JSONObject classDef(JSONObject rule, String className) {
		for (Object raw : rule.getJSONArray("classDef")) {
			JSONObject definition = (JSONObject) raw;
			if (className.equals(definition.getString("className"))) {
				return definition;
			}
		}
		throw new IllegalArgumentException("Missing class " + className);
	}

	private static JSONObject attr(String name, String type, boolean primaryKey) {
		return JSONObject.of("name", name, "type", type, "enable", true, "primaryKey", primaryKey);
	}

	private static boolean columnExists(DataAdapter adapter, String table, String column) throws Exception {
		try (Connection connection = adapter.openConnection()) {
			TableHandle actual = findTable(connection, table);
			return actual != null && findColumn(connection, actual, column) != null;
		}
	}

	private static boolean tableExists(DataAdapter adapter, String table) throws Exception {
		try (Connection connection = adapter.openConnection()) {
			return findTable(connection, table) != null;
		}
	}

	private static int rowCount(DataAdapter adapter, String table) throws Exception {
		try (Connection connection = adapter.openConnection()) {
			TableHandle actual = findTable(connection, table);
			assertTrue(actual != null, "table should exist: " + table);
			try (Statement statement = connection.createStatement();
					ResultSet rows = statement.executeQuery("select count(*) from " + qualified(connection, actual))) {
				assertTrue(rows.next());
				return rows.getInt(1);
			}
		}
	}

	private static String stringValue(DataAdapter adapter, String table, String column, String primaryKey,
			String primaryValue) throws Exception {
		try (Connection connection = adapter.openConnection()) {
			TableHandle actual = findTable(connection, table);
			assertTrue(actual != null, "table should exist: " + table);
			String actualColumn = findColumn(connection, actual, column);
			String actualPrimaryKey = findColumn(connection, actual, primaryKey);
			assertTrue(actualColumn != null, "column should exist: " + table + "." + column);
			assertTrue(actualPrimaryKey != null, "primary key should exist: " + table + "." + primaryKey);
			String sql = "select " + quote(connection, actualColumn) + " from " + qualified(connection, actual)
					+ " where " + quote(connection, actualPrimaryKey) + " = ?";
			try (PreparedStatement statement = connection.prepareStatement(sql)) {
				statement.setString(1, primaryValue);
				try (ResultSet rows = statement.executeQuery()) {
					if (!rows.next()) {
						return null;
					}
					Object value = rows.getObject(1);
					return value == null ? null : value.toString();
				}
			}
		}
	}

	private static boolean containsName(List<String> names, String expected) {
		return names.stream().anyMatch(value -> value.equalsIgnoreCase(expected));
	}

	private static void dropTables(DataAdapter adapter, List<String> logicalNames) {
		try (Connection connection = adapter.openConnection()) {
			List<String> reversed = new ArrayList<>(logicalNames);
			java.util.Collections.reverse(reversed);
			for (String logicalName : reversed) {
				try {
					TableHandle actual = findTable(connection, logicalName);
					if (actual == null) {
						continue;
					}
					try (Statement statement = connection.createStatement()) {
						statement.execute("drop table " + qualified(connection, actual));
					}
				} catch (SQLException ignored) {
					// Best-effort cleanup for disposable contract tables.
				}
			}
		} catch (SQLException ignored) {
			// Best-effort cleanup for disposable contract tables.
		}
	}

	private static TableHandle findTable(Connection connection, String logicalName) throws SQLException {
		DatabaseMetaData metadata = connection.getMetaData();
		String catalog = safeCatalog(connection);
		String schema = safeSchema(connection);
		TableHandle found = findTable(metadata, catalog, schema, logicalName);
		return found != null ? found : findTable(metadata, catalog, null, logicalName);
	}

	private static TableHandle findTable(DatabaseMetaData metadata, String catalog, String schema,
			String logicalName) throws SQLException {
		try (ResultSet rows = metadata.getTables(catalog, schema, "%", new String[] {"TABLE", "BASE TABLE"})) {
			while (rows.next()) {
				String name = rows.getString("TABLE_NAME");
				if (logicalName.equalsIgnoreCase(name)) {
					return new TableHandle(rows.getString("TABLE_CAT"), rows.getString("TABLE_SCHEM"), name);
				}
			}
		}
		return null;
	}

	private static String findColumn(Connection connection, TableHandle table, String logicalName) throws SQLException {
		try (ResultSet rows = connection.getMetaData().getColumns(
				table.catalog(), table.schema(), table.name(), "%")) {
			while (rows.next()) {
				String name = rows.getString("COLUMN_NAME");
				if (logicalName.equalsIgnoreCase(name)) {
					return name;
				}
			}
		}
		return null;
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

	private static String qualified(Connection connection, TableHandle table) throws SQLException {
		String name = quote(connection, table.name());
		return table.schema() == null || table.schema().isBlank()
				? name
				: quote(connection, table.schema()) + "." + name;
	}

	private static String quote(Connection connection, String name) throws SQLException {
		String opening = connection.getMetaData().getIdentifierQuoteString().trim();
		if (opening.isEmpty()) {
			return name;
		}
		String closing = "[".equals(opening) ? "]" : opening;
		return opening + name.replace(closing, closing + closing) + closing;
	}

	private record TableHandle(String catalog, String schema, String name) {
	}
}
