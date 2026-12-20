package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * Real TDengine integration test backed by a disposable database.
 *
 * <p>Set {@code ONTOMATO_TEST_TDENGINE_URL} to a server URL without a database, for example
 * {@code jdbc:TAOS-WS://127.0.0.1:16041}. Credentials default to {@code root}/{@code taosdata}
 * and can be overridden with {@code ONTOMATO_TEST_TDENGINE_USER} and
 * {@code ONTOMATO_TEST_TDENGINE_PASSWORD}.</p>
 */
class TDengineAdapterTest {

	private static final String SERVER_URL = System.getenv("ONTOMATO_TEST_TDENGINE_URL");
	private static final String USER = env("ONTOMATO_TEST_TDENGINE_USER", "root");
	private static final String PASSWORD = env("ONTOMATO_TEST_TDENGINE_PASSWORD", "taosdata");

	private static String databaseUrl;
	private static String databaseName;
	private static final DateTimeFormatter TIMESTAMP_FORMAT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

	private static String env(String name, String fallback) {
		String value = System.getenv(name);
		return value == null || value.isBlank() ? fallback : value;
	}

	@BeforeAll
	static void startDatabase() throws Exception {
		assumeTrue(SERVER_URL != null && !SERVER_URL.isBlank(),
				"ONTOMATO_TEST_TDENGINE_URL is not set; skipping TDengine integration tests");
		Class.forName("com.taosdata.jdbc.ws.WebSocketDriver");
		Class.forName("com.taosdata.jdbc.TSDBDriver");

		databaseName = "ontomato_td_" + Long.toString(System.nanoTime(), 36).toLowerCase();
		try (Connection connection = DriverManager.getConnection(SERVER_URL, USER, PASSWORD);
				Statement statement = connection.createStatement()) {
			statement.execute("create database " + identifier(databaseName));
		}
		databaseUrl = withDatabase(SERVER_URL, databaseName);
		try (Connection connection = DriverManager.getConnection(databaseUrl, USER, PASSWORD);
				Statement statement = connection.createStatement()) {
			statement.execute("""
					create table person (
					  ts timestamp,
					  id varchar(64),
					  name varchar(128),
					  bio varchar(512),
					  age int,
					  score bigint,
					  height double,
					  birthday timestamp,
					  created_at timestamp,
					  org_id varchar(64)
					)
					""");
			statement.execute("""
					create table org (
					  ts timestamp,
					  id varchar(64),
					  title varchar(128)
					)
					""");
			statement.execute("""
					insert into person values
					  ('2020-01-01 10:00:00','1','Alice','engineer',25,100,1.70,'1990-01-01 00:00:00','2020-01-01 10:00:00','o1')
					  ('2020-02-02 11:00:00','2','Bob','data scientist',30,200,1.80,'1991-02-02 00:00:00','2020-02-02 11:00:00','o1')
					  ('2020-03-03 12:00:00','3','Carol',NULL,35,300,1.90,'1992-03-03 00:00:00','2020-03-03 12:00:00','o2')
					  ('2020-04-04 13:00:00','4','Dave',NULL,40,400,2.00,'1993-04-04 00:00:00','2020-04-04 13:00:00','o2')
					  ('2020-05-05 14:00:00','5','50%_off','special',50,500,1.60,'1994-05-05 00:00:00','2020-05-05 14:00:00','o2')
					""");
			statement.execute("""
					insert into org values
					  ('2020-01-01 10:00:00','o1','Acme')
					  ('2020-02-02 11:00:00','o2','Beta')
					""");
		}
	}

	@AfterAll
	static void stopDatabase() throws Exception {
		if (databaseName == null) {
			return;
		}
		try (Connection connection = DriverManager.getConnection(SERVER_URL, USER, PASSWORD);
				Statement statement = connection.createStatement()) {
			statement.execute("drop database if exists " + identifier(databaseName));
		}
	}

	private static String withDatabase(String serverUrl, String database) {
		String base = serverUrl.endsWith("/") ? serverUrl.substring(0, serverUrl.length() - 1) : serverUrl;
		return base + "/" + database;
	}

	private static String identifier(String value) {
		return "`" + value + "`";
	}

	private TDengineAdapter adapter() {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", databaseUrl);
		connection.put("user", USER);
		connection.put("password", PASSWORD);
		return new TDengineAdapter(connection, jsonRule());
	}

	private static JSONObject jsonRule() {
		return JSONObject.of(
				"classDef", JSONArray.of(
						classDef("person",
								attr("id", "varchar", true),
								attr("name", "varchar", false),
								attr("bio", "text", false),
								attr("age", "int", false),
								attr("score", "long", false),
								attr("height", "double", false),
								attr("birthday", "timestamp", false),
								attr("created_at", "timestamp", false),
								attr("org_id", "varchar", false)),
						classDef("org",
								attr("id", "varchar", true),
								attr("title", "varchar", false))),
				"relationship_rule", JSONObject.of());
	}

	private static JSONObject classDef(String name, JSONObject... attrs) {
		return JSONObject.of("className", name, "attrs", JSONArray.of((Object[]) attrs));
	}

	private static JSONObject attr(String name, String type, boolean primaryKey) {
		return JSONObject.of("name", name, "type", type, "primaryKey", primaryKey, "enable", true);
	}

	private static JSONObject field(String variable, String field, String as) {
		return JSONObject.of("variable", variable, "field", field, "as", as);
	}

	private static JSONObject aggregate(String variable, String field, String function, String as) {
		return JSONObject.of("variable", variable, "field", field, "function", function, "as", as);
	}

	private static String dsl(JSONObject conditions, JSONArray fields, JSONObject groupBy, JSONObject sort,
			JSONObject limit) {
		JSONObject object = JSONObject.of("idx", 0, "variable", "p", "class", "person");
		if (conditions != null) {
			object.put("conditions", conditions);
		}
		JSONObject output = JSONObject.of("to_user", true, "fields", fields);
		if (groupBy != null) {
			output.put("group_by", groupBy);
		}
		if (sort != null) {
			output.put("sort", sort);
		}
		if (limit != null) {
			output.put("limit", limit);
		}
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
				"output", output);
		return JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)))).toJSONString();
	}

	private JSONArray query(JSONObject conditions, JSONArray fields) throws Exception {
		return query(conditions, fields, null, null, JSONObject.of("count", 20, "offset", 0));
	}

	private JSONArray query(JSONObject conditions, JSONArray fields, JSONObject groupBy, JSONObject sort,
			JSONObject limit) throws Exception {
		List<String> sqls = new ArrayList<>();
		String raw = DslAdapterExecution.execute(adapter(), dsl(conditions, fields, groupBy, sort, limit),
				"tdengine-test", DslExecutionMode.RAW, sqls);
		assertFalse(sqls.isEmpty());
		return JSON.parseArray(raw).getJSONObject(0).getJSONArray("answer");
	}

	private static Set<String> values(JSONArray rows, String field) {
		Set<String> values = new HashSet<>();
		for (int i = 0; i < rows.size(); i++) {
			values.add(rows.getJSONObject(i).getString(field));
		}
		return values;
	}

	private static String rawTimestamp(String sql) throws Exception {
		try (Connection connection = DriverManager.getConnection(databaseUrl, USER, PASSWORD);
				Statement statement = connection.createStatement();
				ResultSet rows = statement.executeQuery(sql)) {
			assertTrue(rows.next());
			Timestamp value = rows.getTimestamp(1);
			return value.toLocalDateTime().format(TIMESTAMP_FORMAT);
		}
	}

	@Test
	void connectionProbeReportsRealTdengineDatabaseAndTables() throws Exception {
		JSONObject report = adapter().testConnection();
		assertTrue(report.getString("databaseProduct").toLowerCase().contains("tdengine"),
				report.toJSONString());
		assertFalse(report.getString("databaseVersion").isBlank(), report.toJSONString());
		assertEquals(databaseName, report.getString("catalog"));
		Set<String> tables = new HashSet<>();
		for (Object item : report.getJSONArray("tables")) {
			tables.add(((JSONObject) item).getString("name"));
		}
		assertTrue(tables.contains("person"), tables.toString());
		assertTrue(tables.contains("org"), tables.toString());
	}

	@Test
	void readsAlignedFieldsNullsAndTimestamps() throws Exception {
		JSONArray rows = query(null, JSONArray.of(
				field("p", "id", "id"),
				field("p", "name", "name"),
				field("p", "bio", "bio"),
				field("p", "created_at", "created_at")));

		assertEquals(5, rows.size());
		Map<String, JSONObject> byId = new HashMap<>();
		for (int i = 0; i < rows.size(); i++) {
			JSONObject row = rows.getJSONObject(i);
			byId.put(row.getString("id"), row);
		}
		assertEquals("Alice", byId.get("1").getString("name"));
		assertEquals(rawTimestamp("select created_at from person where id = '1'"),
				byId.get("1").getString("created_at"));
		assertNull(byId.get("3").get("bio"));
	}

	@Test
	void filtersNumericallyByMembershipAndText() throws Exception {
		JSONArray older = query(JSONObject.of("properties", JSONObject.of(
				"field", "age", "operator", ">", "value", 30)),
				JSONArray.of(field("p", "name", "name")));
		assertEquals(Set.of("Carol", "Dave", "50%_off"), values(older, "name"));

		JSONArray inRange = query(JSONObject.of("properties", JSONObject.of(
				"field", "age", "operator", "between", "value", JSONArray.of(25, 40))),
				JSONArray.of(field("p", "name", "name")));
		assertEquals(4, inRange.size());

		JSONArray selected = query(JSONObject.of("properties", JSONObject.of(
				"field", "name", "operator", "in", "value", JSONArray.of("Alice", "Carol"))),
				JSONArray.of(field("p", "name", "name")));
		assertEquals(Set.of("Alice", "Carol"), values(selected, "name"));

		JSONArray like = query(JSONObject.of("properties", JSONObject.of(
				"field", "name", "operator", "like", "value", "ob")),
				JSONArray.of(field("p", "name", "name")));
		assertEquals(Set.of("Bob"), values(like, "name"));

		JSONArray escaped = query(JSONObject.of("properties", JSONObject.of(
				"field", "name", "operator", "like", "value", "50\\%_off", "escape", "\\")),
				JSONArray.of(field("p", "name", "name")));
		assertEquals(Set.of("50%_off"), values(escaped, "name"));
	}

	@Test
	void combinesNestedLogicAndRewritesTextConditions() throws Exception {
		JSONObject ageOverForty = JSONObject.of("field", "age", "operator", ">", "value", 40);
		JSONObject nameAlice = JSONObject.of("field", "name", "operator", "=", "value", "Alice");
		JSONObject removed = JSONObject.of("not", JSONArray.of(JSONObject.of(
				"or", JSONArray.of(ageOverForty, nameAlice))));

		JSONArray remaining = query(JSONObject.of("properties", removed),
				JSONArray.of(field("p", "name", "name")));
		assertEquals(Set.of("Bob", "Carol", "Dave"), values(remaining, "name"));

		JSONArray text = query(JSONObject.of("text", JSONObject.of(
				"fields", JSONArray.of("id", "name"),
				"query", "ali",
				"operator", "match",
				"boost", 1.0)),
				JSONArray.of(field("p", "name", "name")));
		assertEquals(Set.of("Alice"), values(text, "name"));
	}

	@Test
	void groupsAggregatesSortsAndPagesInTdengineSyntax() throws Exception {
		JSONArray groups = query(null,
				JSONArray.of(
						field("p", "org_id", "org_id"),
						aggregate("p", "id", "count", "cnt")),
				JSONObject.of(
						"fields", JSONArray.of(JSONObject.of("variable", "p", "field", "org_id")),
						"having", JSONArray.of(JSONObject.of(
								"variable", "p", "field", "id", "function", "count", "operator", ">", "value", 2))),
				null,
				JSONObject.of("count", 20, "offset", 0));
		assertEquals(1, groups.size());
		assertEquals("o2", groups.getJSONObject(0).getString("org_id"));
		assertEquals(3, groups.getJSONObject(0).getIntValue("cnt"));

		JSONArray page = query(null,
				JSONArray.of(field("p", "name", "name"), field("p", "age", "age")),
				null,
				JSONObject.of("fields", JSONArray.of(
						JSONObject.of("variable", "p", "field", "age", "order", "desc"))),
				JSONObject.of("count", 2, "offset", 1));
		assertEquals(2, page.size());
		assertEquals("Dave", page.getJSONObject(0).getString("name"));
		assertEquals("Carol", page.getJSONObject(1).getString("name"));
	}

	@Test
	void returnsSampleDataFromRealRows() {
		String sample = adapter().querySampleDataByClassName("person", List.of("id", "name"));
		assertNotNull(sample);
		assertFalse(sample.startsWith("Failed"), sample);
		assertTrue(sample.contains("\"id\""), sample);
		assertTrue(sample.contains("\"name\""), sample);
	}
}
