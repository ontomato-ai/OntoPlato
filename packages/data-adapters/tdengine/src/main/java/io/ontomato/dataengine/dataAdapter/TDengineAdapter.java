package io.ontomato.dataengine.dataAdapter;

import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.concurrent.TimeUnit;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.util.DslUtil;
import lombok.extern.slf4j.Slf4j;

/**
 * Read-only TDengine adapter over the official JDBC driver.
 *
 * <p>TDengine rows are timestamp-keyed time series rather than ordinary object rows. The adapter
 * therefore translates read DSL into TDengine SQL and explicitly rejects write actions instead of
 * pretending that generic object CRUD preserves TDengine's timeline and primary-key rules.</p>
 */
@Slf4j
public class TDengineAdapter implements DataAdapter {

	private static final DateTimeFormatter TIMESTAMP_FORMAT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
	private static final String DEFAULT_PRODUCT = "TDengine";

	private final DataAdapterConnection connection;
	private final Map<String, Object> jsonRule;

	public TDengineAdapter(DataAdapterConnection connection, Map<String, Object> jsonRule) {
		this.connection = connection;
		this.jsonRule = jsonRule;
	}

	@Override
	public boolean supportsInterfaceReads() {
		return true;
	}

	@Override
	public Connection openConnection() throws SQLException {
		if (connection == null) {
			throw new SQLException("TDengine connection configuration is missing");
		}
		String url = connection.get("url");
		if (url == null || url.isBlank()) {
			throw new SQLException("TDengine JDBC URL must not be empty");
		}
		loadDrivers();
		Properties properties = new Properties();
		String user = connection.get("user");
		String password = connection.get("password");
		if (user != null) {
			properties.setProperty("user", user);
		}
		if (password != null) {
			properties.setProperty("password", password);
		}
		return DriverManager.getConnection(url, properties);
	}

	private static volatile boolean driversLoaded;

	private static void loadDrivers() throws SQLException {
		if (driversLoaded) {
			return;
		}
		synchronized (TDengineAdapter.class) {
			if (driversLoaded) {
				return;
			}
			try {
				Class.forName("com.taosdata.jdbc.ws.WebSocketDriver");
				Class.forName("com.taosdata.jdbc.TSDBDriver");
				driversLoaded = true;
			} catch (ClassNotFoundException e) {
				throw new SQLException("TDengine JDBC driver is not installed", e);
			}
		}
	}

	@Override
	public JSONObject testConnection() throws Exception {
		return new DataAdapterConnectionTester().test(this::connectionReport);
	}

	private JSONObject connectionReport() throws Exception {
		long startNanos = System.nanoTime();
		try (Connection jdbc = openConnection(); Statement statement = jdbc.createStatement()) {
			String databaseVersion = scalar(statement, "select server_version() as version");
			String catalog = jdbc.getCatalog();
			if (catalog == null || catalog.isBlank()) {
				catalog = databaseFromUrl(connection.getString("url"));
			}
			if (catalog == null || catalog.isBlank()) {
				throw new SQLException("The connection is not mapped to any TDengine database");
			}

			JSONArray tables = new JSONArray();
			try (ResultSet rows = statement.executeQuery("show " + identifier(catalog) + ".tables")) {
				while (rows.next()) {
					String name = rows.getString(1);
					if (name != null && !name.isBlank()) {
						tables.add(JSONObject.of("name", name, "type", "TABLE"));
					}
				}
			}

			DatabaseMetaData meta = jdbc.getMetaData();
			JSONObject report = new JSONObject();
			report.put("kind", "catalog");
			report.put("databaseProduct", firstNonBlank(metaValue(meta::getDatabaseProductName), DEFAULT_PRODUCT));
			report.put("databaseVersion", firstNonBlank(databaseVersion, metaValue(meta::getDatabaseProductVersion)));
			report.put("driverName", firstNonBlank(metaValue(meta::getDriverName), "TDengine JDBC Driver"));
			report.put("driverVersion", firstNonBlank(metaValue(meta::getDriverVersion), ""));
			report.put("catalog", catalog);
			report.put("schema", null);
			report.put("tables", tables);
			report.put("elapsedMs", TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startNanos));
			return report;
		}
	}

	private static String scalar(Statement statement, String sql) throws SQLException {
		try (ResultSet rows = statement.executeQuery(sql)) {
			return rows.next() ? rows.getString(1) : "";
		}
	}

	private static String databaseFromUrl(String url) {
		if (url == null) {
			return null;
		}
		int scheme = url.indexOf("://");
		if (scheme < 0) {
			return null;
		}
		int pathStart = url.indexOf('/', scheme + 3);
		if (pathStart < 0 || pathStart == url.length() - 1) {
			return null;
		}
		String path = url.substring(pathStart + 1);
		int query = path.indexOf('?');
		if (query >= 0) {
			path = path.substring(0, query);
		}
		int slash = path.lastIndexOf('/');
		if (slash >= 0) {
			path = path.substring(slash + 1);
		}
		return path.isBlank() ? null : path;
	}

	private static String firstNonBlank(String first, String fallback) {
		return first != null && !first.isBlank() ? first : fallback;
	}

	private static String metaValue(MetaValue supplier) {
		try {
			return supplier.get();
		} catch (SQLException | RuntimeException ignored) {
			return "";
		}
	}

	@FunctionalInterface
	private interface MetaValue {
		String get() throws SQLException;
	}

	@Override
	public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls)
			throws Exception {
		JSONObject dsl = JSONArray.parseArray(queryJson).getJSONObject(0);
		SqlDslChecks.requireSupported(dsl, TDengineAdapter.class);
		DslRowLimit.Tracker rowLimit = new DslRowLimit.Tracker();
		String sql = toSql(dsl, jsonRule, rowLimit);
		generatedMqls.add(sql);
		JSONArray data = executeSql(sql);
		boolean truncated = rowLimit.defaulted() && data.size() > rowLimit.effectiveLimit();
		if (truncated) {
			data.remove(rowLimit.effectiveLimit());
		}
		JSONArray answers = new JSONArray();
		JSONObject answer = new JSONObject();
		answer.put("answer", data);
		answer.put("mqls", generatedMqls);
		if (truncated) {
			answer.put(DslRowLimit.TRUNCATED, true);
			answer.put(DslRowLimit.ROW_LIMIT, rowLimit.effectiveLimit());
			answer.put(DslRowLimit.TRUNCATION_HINT, DslRowLimit.truncationHint(rowLimit.effectiveLimit()));
			log.warn("[{}] TDengine DSL result truncated at the default row limit of {}",
					sessionId, rowLimit.effectiveLimit());
		}
		answers.add(answer);
		return JSON.toJSONString(answers, Feature.WriteMapNullValue);
	}

	private String toSql(JSONObject dsl, Map<String, Object> rule, DslRowLimit.Tracker rowLimit) throws Exception {
		try {
			if (rule == null) {
				throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
						"classDef", "the domain ontomap is missing");
			}
			@SuppressWarnings("unchecked")
			List<Map<String, Object>> classDefs = (List<Map<String, Object>>) rule.get("classDef");
			if (classDefs == null) {
				throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
						"classDef", "the domain ontomap has no class definitions");
			}
			Map<String, Map<String, String>> classAttrTypeMap = new HashMap<>();
			for (Map<String, Object> classDef : classDefs) {
				Map<String, String> attrTypeMap = new HashMap<>();
				@SuppressWarnings("unchecked")
				List<Map<String, Object>> attrDefs = (List<Map<String, Object>>) classDef.get("attrs");
				if (attrDefs != null) {
					for (Map<String, Object> attrDef : attrDefs) {
						attrTypeMap.put((String) attrDef.get("name"), (String) attrDef.get("type"));
					}
				}
				classAttrTypeMap.put((String) classDef.get("className"), attrTypeMap);
			}
			SqlInterfaceReadCompiler.registerLogicalTypes(rule, classAttrTypeMap);
			@SuppressWarnings("unchecked")
			Map<String, Object> relationshipRule = (Map<String, Object>) rule.get("relationship_rule");
			if (relationshipRule == null) {
				relationshipRule = Map.of();
			}

			JSONArray steps = dsl.getJSONObject("answer").getJSONArray("steps");
			JSONObject firstStep = steps.getJSONObject(0);
			JSONObject pattern = firstStep.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0);
			JSONArray objects = pattern.getJSONArray("objects");
			Map<Integer, String[]> idxMap = new HashMap<>();
			Map<Integer, JSONObject> objectByIdx = new HashMap<>();
			Map<String, String> classByVariable = new HashMap<>();
			List<String> whereParts = new ArrayList<>();
			for (int i = 0; i < objects.size(); i++) {
				JSONObject object = objects.getJSONObject(i);
				String className = object.getString("class");
				String alias = object.getString("variable");
				idxMap.put(object.getInteger("idx"), new String[] { className, alias });
				objectByIdx.put(object.getInteger("idx"), object);
				classByVariable.put(alias, className);
				Map<String, String> attrTypeMap = classAttrTypeMap.get(className);
				if (attrTypeMap == null) {
					throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
							"steps[0].graph.patterns[0].objects[" + i + "].class",
							"class '" + className + "' is not declared in classDef");
				}
				JSONObject conditions = object.getJSONObject("conditions");
				JSONObject properties = conditions == null ? null : conditions.getJSONObject("properties");
				if (properties != null && !properties.isEmpty()) {
					String where = SqlInterfaceReadCompiler.propertyConditionsSql(
							properties, attrTypeMap, alias, interfaceDialect());
					if (!where.isBlank()) {
						whereParts.add(where);
					}
				}
			}
			String subSelectWhere = String.join(" and ", whereParts);

			JSONArray relationships = pattern.getJSONArray("relationship");
			KeyFieldGraphContract.requireSupported(relationships, "relationship");
			String subSelectFrom;
			if (relationships != null && !relationships.isEmpty()
					&& SqlInterfaceReadCompiler.usesInterfaceRelationship(
							rule, objects, relationships)) {
				subSelectFrom = SqlInterfaceReadCompiler.interfaceRelationshipFrom(
						rule, objects, relationships, classAttrTypeMap, interfaceDialect());
			} else if (relationships != null && !relationships.isEmpty()) {
				subSelectFrom = buildFrom(objects, idxMap, relationships, relationshipRule);
			} else {
				JSONObject object = objects.getJSONObject(0);
				subSelectFrom = SqlInterfaceReadCompiler.objectFrom(
						rule,
						object.getString("class"),
						object.getString("variable"),
						SqlInterfaceReadCompiler.rowPermissions(object),
						classAttrTypeMap,
						interfaceDialect());
			}

			JSONArray outputFields = firstStep.getJSONObject("output").getJSONArray("fields");
			Set<String> groupedFields = new HashSet<>();
			JSONObject groupBy = firstStep.getJSONObject("output").getJSONObject("group_by");
			if (groupBy != null && groupBy.getJSONArray("fields") != null) {
				for (Object value : groupBy.getJSONArray("fields")) {
					JSONObject grouped = (JSONObject) value;
					groupedFields.add(grouped.getString("variable") + "\0" + grouped.getString("field"));
				}
			}
			boolean hadDistinct = false;
			List<String> projections = new ArrayList<>();
			for (int i = 0; i < outputFields.size(); i++) {
				JSONObject field = outputFields.getJSONObject(i);
				String variable = field.getString("variable");
				String fieldName = field.getString("field");
				String function = field.getString("function");
				boolean distinct = field.getBooleanValue("distinct");
				String columnName = fieldName;
				if ((function == null || function.isBlank())
						&& !groupedFields.contains(variable + "\0" + fieldName)
						&& !fieldName.startsWith("__ontomato_")
						&& SqlInterfaceReadCompiler.isInterfaceAttribute(
								rule, classByVariable.get(variable), fieldName)) {
					columnName = OntologyInterfaceRegistry.INTERFACE_DETAIL_PREFIX + fieldName;
				}
				String col = qualified(variable, columnName);
				if (function != null && !function.isBlank()) {
					col = function + "(" + (distinct ? "distinct " : "") + col + ")";
				} else if (distinct && !hadDistinct) {
					col = "distinct " + col;
					hadDistinct = true;
				}
				projections.add(col + " as " + identifier(field.getString("as")));
			}

			String subSelectSql = "select\n    " + String.join(",", projections)
					+ "\nfrom\n    " + subSelectFrom
					+ (subSelectWhere.isBlank() ? "" : "\nwhere\n    " + subSelectWhere);

			if (steps.size() == 1) {
				subSelectSql = appendGroupByHaving(firstStep, subSelectSql, null);
				subSelectSql = appendOrderBy(firstStep, subSelectSql);
				return appendLimit(firstStep, subSelectSql, rowLimit);
			}

			JSONObject secondStep = steps.getJSONObject(1);
			String tempAlias = secondStep.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
					.getJSONArray("objects").getJSONObject(0).getString("variable");
			JSONArray secondOutputFields = secondStep.getJSONObject("output").getJSONArray("fields");
				boolean outerHasDistinct = false;
			List<String> outerProjections = new ArrayList<>();
			for (int i = 0; i < secondOutputFields.size(); i++) {
				JSONObject field = secondOutputFields.getJSONObject(i);
				String col;
				if (field.getString("variable") != null) {
					col = qualified(tempAlias, field.getString("field"));
				} else {
					col = field.getString("field");
				}
					String function = field.getString("function");
					boolean distinct = field.getBooleanValue("distinct");
					if (function != null && !function.isBlank()) {
						col = function + "(" + (distinct ? "distinct " : "") + col + ")";
					} else if (distinct && !outerHasDistinct) {
						col = "distinct " + col;
						outerHasDistinct = true;
				}
				outerProjections.add(col + " as " + identifier(field.getString("as")));
			}
			String sql = "select\n    " + String.join(",", outerProjections)
					+ "\nfrom (\n" + subSelectSql + "\n) as " + identifier(tempAlias);
			sql = appendGroupByHaving(secondStep, sql, tempAlias);
			sql = appendOrderBy(secondStep, sql);
			return appendLimit(secondStep, sql, rowLimit);
		} catch (DslContractViolationException e) {
			log.warn(e.getMessage());
			throw e;
		} catch (UnsupportedDataAdapterOperationException e) {
			throw e;
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			throw new Exception("Failed to convert DSL to TDengine SQL", e);
		}
	}

	private String buildFrom(JSONArray objects, Map<Integer, String[]> idxMap, JSONArray relationships,
			Map<String, Object> relationshipRule) {
		if (objects == null || objects.isEmpty()) {
			throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
					"steps[0].graph.patterns[0].objects", "a query pattern must contain at least one object");
		}
		if (relationships == null || relationships.isEmpty()) {
			JSONObject object = objects.getJSONObject(0);
			return identifier(object.getString("class")) + " as " + identifier(object.getString("variable"));
		}

		Set<Integer> joinedIndexes = new HashSet<>();
		Set<Integer> usedRelationships = new HashSet<>();
		List<String> joins = new ArrayList<>();
		List<Set<Integer>> joinGroups = new ArrayList<>();
		while (usedRelationships.size() < relationships.size()) {
			int before = usedRelationships.size();
			for (int i = 0; i < relationships.size(); i++) {
				if (usedRelationships.contains(i)) {
					continue;
				}
				JSONObject relationship = relationships.getJSONObject(i);
				int fromIdx = relationship.getInteger("from");
				int toIdx = relationship.getInteger("to");
				String[] from = idxMap.get(fromIdx);
				String[] to = idxMap.get(toIdx);
				String name = relationship.getJSONArray("type").getString(0).trim();
				Object rawDefinition = relationshipRule.get(name);
				if (!(rawDefinition instanceof Map<?, ?> definition)) {
					throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
							"relationship[" + i + "]", "relationship '" + name + "' has no relationship_rule entry");
				}
				String fromField = (String) definition.get("fromField");
				String toField = (String) definition.get("toField");
				if (fromField == null || toField == null) {
					throw new DslContractViolationException(
							DslContractViolationException.Code.UNSUPPORTED_JOIN_ARITY,
							"relationship[" + i + "]", "relationship '" + name + "' needs fromField/toField");
				}
				if (joinedIndexes.isEmpty()) {
					joins.add(identifier(from[0]) + " as " + identifier(from[1])
							+ " inner join " + identifier(to[0]) + " as " + identifier(to[1])
							+ " on " + qualified(from[1], fromField) + " = " + qualified(to[1], toField));
					joinedIndexes.add(fromIdx);
					joinedIndexes.add(toIdx);
					joinGroups.add(new HashSet<>(joinedIndexes));
					usedRelationships.add(i);
				} else if (joinedIndexes.contains(fromIdx) && !joinedIndexes.contains(toIdx)) {
					joins.add("inner join " + identifier(to[0]) + " as " + identifier(to[1])
							+ " on " + qualified(from[1], fromField) + " = " + qualified(to[1], toField));
					joinedIndexes.add(toIdx);
					joinGroups.add(new HashSet<>(joinedIndexes));
					usedRelationships.add(i);
				} else if (!joinedIndexes.contains(fromIdx) && joinedIndexes.contains(toIdx)) {
					joins.add("inner join " + identifier(from[0]) + " as " + identifier(from[1])
							+ " on " + qualified(from[1], fromField) + " = " + qualified(to[1], toField));
					joinedIndexes.add(fromIdx);
					joinGroups.add(new HashSet<>(joinedIndexes));
					usedRelationships.add(i);
				} else if (joinedIndexes.contains(fromIdx) && joinedIndexes.contains(toIdx)) {
					int group = -1;
					for (int j = 0; j < joinGroups.size(); j++) {
						if (joinGroups.get(j).contains(fromIdx) && joinGroups.get(j).contains(toIdx)) {
							group = j;
							break;
						}
					}
					if (group >= 0) {
						joins.set(group, joins.get(group) + " and "
								+ qualified(from[1], fromField) + " = " + qualified(to[1], toField));
					}
					usedRelationships.add(i);
				}
			}
			if (usedRelationships.size() == before) {
				break;
			}
		}
		if (usedRelationships.size() < relationships.size()) {
			throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
					"relationship", "the relationship graph is disconnected");
		}
		return String.join("\n", joins);
	}

	private static String likeLiteral(JSONObject condition) {
		if (LikePattern.escaped(condition)) {
			String pattern = LikePattern.of(condition, true).render("%", "_", c -> {
				if (c == '\\' || c == '%' || c == '_') {
					return "\\" + c;
				}
				return String.valueOf(c);
			});
			return "'" + pattern.replace("'", "\\'") + "'";
		}
		String value = condition.getString("value").trim();
		if (!value.startsWith("%") && !value.endsWith("%")) {
			value = "%" + value + "%";
		}
		return "'" + value.replace("'", "\\'") + "'";
	}

	private static String stringLiteral(String value) {
		return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'";
	}

	private String appendGroupByHaving(JSONObject step, String sql, String tempAlias) {
		JSONObject groupBy = step.getJSONObject("output").getJSONObject("group_by");
		if (groupBy == null) {
			return sql;
		}
		JSONArray fields = groupBy.getJSONArray("fields");
		if (fields == null || fields.isEmpty()) {
			return sql;
		}
		List<String> grouped = new ArrayList<>();
		for (int i = 0; i < fields.size(); i++) {
			JSONObject field = fields.getJSONObject(i);
			grouped.add(tempAlias != null
					? qualified(tempAlias, field.getString("field"))
					: qualified(field.getString("variable"), field.getString("field")));
		}
		sql += "\ngroup by\n    " + String.join(",", grouped);
		JSONArray having = groupBy.getJSONArray("having");
		if (having != null && !having.isEmpty()) {
			List<String> conditions = new ArrayList<>();
			for (int i = 0; i < having.size(); i++) {
				JSONObject condition = having.getJSONObject(i);
				String ref = tempAlias != null
						? qualified(tempAlias, condition.getString("field"))
						: qualified(condition.getString("variable"), condition.getString("field"));
				String argument = (condition.getBooleanValue("distinct") ? "distinct " : "") + ref;
				conditions.add(condition.getString("function") + "(" + argument + ") "
						+ condition.getString("operator") + " " + genericLiteral(condition.get("value")));
			}
			sql += "\nhaving\n    " + String.join(" and ", conditions);
		}
		return sql;
	}

	private static String genericLiteral(Object value) {
		if (value instanceof String text) {
			return stringLiteral(text);
		}
		if (value instanceof Number || value instanceof Boolean) {
			return String.valueOf(value);
		}
		return stringLiteral(String.valueOf(value));
	}

	private String appendOrderBy(JSONObject step, String sql) {
		JSONObject output = step.getJSONObject("output");
		JSONObject sort = output.getJSONObject("sort");
		if (sort == null) {
			return sql;
		}
		JSONArray fields = sort.getJSONArray("fields");
		if (fields == null || fields.isEmpty()) {
			return sql;
		}
		JSONArray projections = output.getJSONArray("fields");
		List<String> orders = new ArrayList<>();
		for (int i = 0; i < fields.size(); i++) {
			JSONObject order = fields.getJSONObject(i);
			String variable = order.getString("variable");
			String field = order.getString("field");
			boolean outputAlias = false;
			if (projections != null) {
				for (int j = 0; j < projections.size(); j++) {
					if (field.equals(projections.getJSONObject(j).getString("as"))) {
						outputAlias = true;
						break;
					}
				}
			}
			String expression = outputAlias || variable == null ? identifier(field) : qualified(variable, field);
			orders.add(expression + ("desc".equals(order.getString("order")) ? " desc" : ""));
		}
		return sql + "\norder by\n    " + String.join(",", orders);
	}

	private String appendLimit(JSONObject step, String sql, DslRowLimit.Tracker rowLimit) {
		JSONObject limit = step.getJSONObject("output").getJSONObject("limit");
		if (limit == null) {
			int cap = DslRowLimit.defaultRowLimit();
			rowLimit.terminalLimit(cap, true);
			return sql + "\nlimit " + (cap + 1);
		}
		int offset = limit.getInteger("offset") == null ? 0 : limit.getInteger("offset");
		int count = limit.getInteger("count");
		rowLimit.terminalLimit(count, false);
		return sql + "\nlimit " + count + " offset " + offset;
	}

	private static String qualified(String alias, String field) {
		return identifier(alias) + "." + identifier(field);
	}

	private static String identifier(String value) {
		if (value == null || value.isBlank() || value.indexOf('`') >= 0) {
			throw new DslContractViolationException(DslContractViolationException.Code.INVALID_GRAMMAR,
					"identifier", "TDengine identifier '" + value + "' is invalid");
		}
		return "`" + value + "`";
	}

	private SqlInterfaceReadCompiler.Dialect interfaceDialect() {
		return new SqlInterfaceReadCompiler.Dialect() {
			@Override
			public String quoteIdentifier(String identifier) {
				return TDengineAdapter.identifier(identifier);
			}

			@Override
			public String physicalIdentifier(String identifier) {
				return TDengineAdapter.identifier(identifier);
			}

			@Override
			public String stringLiteral(String value) {
				return TDengineAdapter.stringLiteral(value);
			}

			@Override
			public String booleanLiteral(Object value) {
				if (value instanceof Boolean bool) {
					return bool ? "true" : "false";
				}
				return "true".equalsIgnoreCase(String.valueOf(value)) ? "true" : "false";
			}

			@Override
			public String nullLiteral(String type) {
				String typeName = switch (type == null ? "" : type) {
					case "int" -> "INT";
					case "long" -> "BIGINT";
					case "float" -> "FLOAT";
					case "double" -> "DOUBLE";
					case "boolean" -> "BOOL";
					case "date", "timestamp", "datetime" -> "TIMESTAMP";
					default -> "VARCHAR";
				};
				return "cast(null as " + typeName + ")";
			}

			@Override
			public String escapedLikeCondition(String column, JSONObject condition, String operator) {
				return column + " " + operator + " " + likeLiteral(condition);
			}
		};
	}

	private static boolean isTemporalColumn(int sqlType) {
		return sqlType == Types.DATE || sqlType == Types.TIME || sqlType == Types.TIMESTAMP
				|| sqlType == Types.TIME_WITH_TIMEZONE || sqlType == Types.TIMESTAMP_WITH_TIMEZONE;
	}

	private static Object temporalValue(ResultSet rows, int index, int sqlType) throws SQLException {
		try {
			if (sqlType == Types.DATE) {
				LocalDate value = rows.getObject(index, LocalDate.class);
				return value == null ? null : value.toString();
			}
			if (sqlType == Types.TIME) {
				LocalTime value = rows.getObject(index, LocalTime.class);
				return value == null ? null : value.toString();
			}
			if (sqlType == Types.TIMESTAMP) {
				LocalDateTime value = rows.getObject(index, LocalDateTime.class);
				return value == null ? null : value.format(TIMESTAMP_FORMAT);
			}
			OffsetDateTime value = rows.getObject(index, OffsetDateTime.class);
			return value == null ? null : value.toString();
		} catch (SQLException | RuntimeException ignored) {
			Object raw = rows.getObject(index);
			if (raw instanceof Timestamp timestamp) {
				return timestamp.toLocalDateTime().format(TIMESTAMP_FORMAT);
			}
			if (raw instanceof LocalDateTime dateTime) {
				return dateTime.format(TIMESTAMP_FORMAT);
			}
			if (raw == null) {
				return null;
			}
			return rows.getString(index);
		}
	}

	private JSONArray executeSql(String sql) throws Exception {
		try (Connection jdbc = openConnection(); Statement statement = jdbc.createStatement();
				ResultSet rows = statement.executeQuery(sql)) {
			JSONArray result = new JSONArray();
			ResultSetMetaData meta = rows.getMetaData();
			while (rows.next()) {
				JSONObject row = new JSONObject();
				for (int i = 1; i <= meta.getColumnCount(); i++) {
					String label = meta.getColumnLabel(i);
					if (isTemporalColumn(meta.getColumnType(i))) {
						row.put(label, temporalValue(rows, i, meta.getColumnType(i)));
					} else {
						Object value = rows.getObject(i);
						row.put(label, value instanceof byte[] bytes
								? new String(bytes, StandardCharsets.UTF_8) : value);
					}
				}
				result.add(row);
			}
			return result;
		}
	}

	@Override
	public String getSampleDataFileName(String sampleDataDirName, String className) {
		return "conf/" + sampleDataDirName + "/" + className + ".json";
	}

	@Override
	public String querySampleDataByClassName(String className, List<String> attrs) {
		try {
			String select = attrs.stream().map(TDengineAdapter::identifier).reduce((a, b) -> a + ", " + b)
					.orElseThrow(() -> new IllegalArgumentException("At least one attribute is required"));
			JSONArray data = executeSql("select " + select + " from " + identifier(className) + " limit 1");
			if (data.isEmpty()) {
				return className + " class has no data";
			}
			JSONObject datum = data.getJSONObject(0);
			for (String key : new ArrayList<>(datum.keySet())) {
				if (datum.get(key) instanceof String text && text.length() > 100) {
					datum.put(key, text.substring(0, 100) + "...");
				}
			}
			return datum.toString();
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			return "Failed to get sample data for class [" + className + "]";
		}
	}

	@Override
	public void validatePrimaryKeyName(String attrName) {
		// TDengine tables are read-only through this adapter; primary-key write validation is not applicable.
	}

	@Override
	public String sandboxClassName(String namespace, String className) {
		return namespace + className;
	}

	@Override
	public String sandboxObjectId(String namespace, String objectId) {
		return objectId;
	}

	@Override
	public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception {
		String className = (String) classDef.get("className");
		String primaryKey = DslUtil.getPrimaryKey(classDef);
		String sql = "select " + identifier(attrName) + " from " + identifier(className)
				+ " where " + identifier(primaryKey) + " = " + stringLiteral(objectId) + " limit 1";
		JSONArray rows = executeSql(sql);
		if (rows.isEmpty()) {
			throw new IllegalArgumentException(
					"Object " + objectId + " of class " + className + " does not exist");
		}
		return DslUtil.parseVectorAttr(rows.getJSONObject(0).get(attrName));
	}

	@Override
	public void createNamespace(String namespace) {
		throw unsupported("createNamespace");
	}

	@Override
	public void truncateNamespace(String namespace) {
		throw unsupported("truncateNamespace");
	}

	@Override
	public void dropNamespace(String namespace) {
		throw unsupported("dropNamespace");
	}

	@Override
	public void createClass(String namespace, Map<String, Object> classDef) {
		throw unsupported("createClass");
	}

	@Override
	public void createEdgeType(String namespace, String edgeName) {
		throw unsupported("createEdgeType");
	}

	@Override
	public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) {
		throw unsupported("insertObjects");
	}

	@Override
	public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where) {
		throw unsupported("updateObjects");
	}

	@Override
	public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) {
		throw unsupported("deleteObjects");
	}

	@Override
	public void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) {
		throw unsupported("createEdge");
	}

	@Override
	public void deleteEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) {
		throw unsupported("deleteEdge");
	}

	@Override
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId,
			VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig) {
		throw unsupported("query");
	}

	private UnsupportedDataAdapterOperationException unsupported(String operation) {
		return new UnsupportedDataAdapterOperationException("TDengine", operation);
	}
}
